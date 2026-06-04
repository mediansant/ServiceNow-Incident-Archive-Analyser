#!/usr/bin/env python3
"""
app.py — Flask web UI for sn_archive_analyser.

Run:
    python app.py
Then open http://localhost:8080 in your browser.

Analysis runs in a background thread so the browser never times out.
Progress is streamed back via /status/<job_id> polling.
"""
import os
import threading
import uuid
from datetime import datetime, timedelta

from flask import Flask, jsonify, redirect, render_template, request, url_for
from dotenv import load_dotenv

from client import ServiceNowClient, ServiceNowError
from filters import (
    FIELDS,
    build_server_query,
    apply_local_filters,
    add_flags,
    get_sys_id,
)
from reporter import _format_row

load_dotenv()

app = Flask(__name__)

# ---------------------------------------------------------------------------
# In-memory job store  (local tool — single process, no persistence needed)
# ---------------------------------------------------------------------------
_jobs: dict = {}
_jobs_lock = threading.Lock()

# Form / filter defaults
_DEFAULTS = {
    "instance": os.environ.get("SN_INSTANCE", ""),
    "resolved_days": 365,
    "updated_days": 180,
    "states": "6,7",
    "exclude_priority": "1,2",
    "categories": "",
    "groups": "",
    "include_attachments": False,
    "limit": 10000,
    "mode": "all",
}

_UI_MAX_LIMIT = 50_000


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/", methods=["GET"])
def index():
    return render_template(
        "index.html",
        defaults=_DEFAULTS,
        form_values=_DEFAULTS,
        results=None,
        stats=None,
        instance_url="",
        error=None,
        job_id=None,
    )


@app.route("/analyse", methods=["POST"])
def analyse():
    form = request.form
    config = _parse_form(form)
    error = _validate(config)

    if error:
        # Validation errors are cheap — return inline without a background job
        return render_template(
            "index.html",
            defaults=_DEFAULTS,
            form_values=form,
            results=None,
            stats=None,
            instance_url="",
            error=error,
            job_id=None,
        )

    # Start analysis in background thread
    job_id = str(uuid.uuid4())
    with _jobs_lock:
        _jobs[job_id] = {
            "status": "running",
            "progress": "Connecting to instance…",
            "error": None,
            "rows": None,
            "stats": None,
            "instance_url": config["instance"],
            "form_data": form.to_dict(),
            "created_at": datetime.now(),
        }

    thread = threading.Thread(
        target=_run_job, args=(job_id, config), daemon=True
    )
    thread.start()

    # Return the page immediately with the job_id — JS will poll for progress
    return render_template(
        "index.html",
        defaults=_DEFAULTS,
        form_values=form,
        results=None,
        stats=None,
        instance_url="",
        error=None,
        job_id=job_id,
    )


@app.route("/status/<job_id>")
def job_status(job_id):
    """Polled by the frontend every 2 s to get progress / completion status."""
    with _jobs_lock:
        job = _jobs.get(job_id)
    if not job:
        return jsonify({"status": "error", "error": "Job not found or expired."})
    return jsonify({
        "status": job["status"],
        "progress": job.get("progress", ""),
        "error": job.get("error"),
    })


@app.route("/result/<job_id>")
def result(job_id):
    """Render the full results page once the job is complete."""
    with _jobs_lock:
        job = _jobs.get(job_id)

    if not job:
        return redirect(url_for("index"))
    if job["status"] != "complete":
        return redirect(url_for("index"))

    return render_template(
        "index.html",
        defaults=_DEFAULTS,
        form_values=job.get("form_data", {}),
        results=job["rows"],
        stats=job["stats"],
        instance_url=job["instance_url"],
        error=None,
        job_id=None,
    )


# ---------------------------------------------------------------------------
# Background job runner
# ---------------------------------------------------------------------------

def _run_job(job_id: str, config: dict) -> None:
    """Run the full analysis pipeline in a background thread."""

    def progress(msg: str) -> None:
        with _jobs_lock:
            if job_id in _jobs:
                _jobs[job_id]["progress"] = msg

    try:
        progress("Connecting to instance…")
        client = ServiceNowClient(
            instance=config["instance"],
            user=config.get("user"),
            password=config.get("password"),
            token=config.get("token"),
        )
        client.test_connection()

        query = build_server_query(config)
        progress(f"Fetching up to {config['limit']:,} incidents…")
        incidents = client.get_incidents(query, FIELDS, config["limit"])

        progress(f"Fetched {len(incidents):,} incidents. Applying age & staleness filters…")
        candidates, excluded = apply_local_filters(incidents, config)

        sla_breaches: set = set()
        child_tasks: set = set()
        attachments: set = set()

        if candidates:
            sys_ids = [s for s in (get_sys_id(inc) for inc in candidates) if s]

            progress(f"Found {len(candidates):,} candidates. Checking SLA breaches…")
            sla_breaches = client.get_sla_breaches(sys_ids)

            progress(f"Checking open child tasks ({len(sla_breaches):,} SLA breaches found)…")
            child_tasks = client.get_open_child_tasks(sys_ids)

            progress(f"Checking attachments…")
            attachments = client.get_attachments(sys_ids)

        candidates = add_flags(
            candidates, sla_breaches, child_tasks, attachments, config
        )

        rows = [_format_row(inc) for inc in candidates]
        stats = {
            "total_evaluated": len(incidents),
            "candidates": len(candidates),
            "flagged": sum(1 for inc in candidates if inc.get("_flags")),
            "sla_breaches": len(sla_breaches),
            "open_child_tasks": len(child_tasks),
            "with_attachments": len(attachments),
            "excluded_by_filter": excluded,
            "query": query or "(no server-side filters)",
        }

        with _jobs_lock:
            _jobs[job_id].update({
                "status": "complete",
                "progress": "Done.",
                "rows": rows,
                "stats": stats,
            })

    except ServiceNowError as exc:
        with _jobs_lock:
            _jobs[job_id].update({"status": "error", "error": str(exc)})
    except Exception as exc:
        with _jobs_lock:
            _jobs[job_id].update({
                "status": "error",
                "error": f"Unexpected error: {exc}",
            })

    finally:
        _cleanup_old_jobs()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_form(form) -> dict:
    def csv_list(val: str) -> list:
        return [v.strip() for v in val.split(",") if v.strip()]

    return {
        "instance": form.get("instance", "").strip().rstrip("/"),
        "user": form.get("user", "").strip() or None,
        "password": form.get("password", "").strip() or None,
        "token": form.get("token", "").strip() or None,
        "resolved_days": int(form.get("resolved_days") or 365),
        "updated_days": int(form.get("updated_days") or 180),
        "states": csv_list(form.get("states", "6,7")),
        "exclude_priority": csv_list(form.get("exclude_priority", "")),
        "categories": csv_list(form.get("categories", "")),
        "groups": csv_list(form.get("groups", "")),
        "include_attachments": form.get("include_attachments") == "on",
        "limit": min(int(form.get("limit") or 10000), _UI_MAX_LIMIT),
        "mode": form.get("mode", "all"),
    }


def _validate(config: dict):
    if not config.get("instance"):
        return "Instance URL is required."
    has_basic = config.get("user") and config.get("password")
    has_bearer = bool(config.get("token"))
    if not has_basic and not has_bearer:
        return (
            "Authentication credentials are required — "
            "provide username + password, or a bearer token."
        )
    return None


def _cleanup_old_jobs() -> None:
    """Remove jobs older than 1 hour to prevent unbounded memory growth."""
    cutoff = datetime.now() - timedelta(hours=1)
    with _jobs_lock:
        stale = [
            jid for jid, j in _jobs.items()
            if j.get("created_at", datetime.now()) < cutoff
        ]
        for jid in stale:
            del _jobs[jid]


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    host = os.environ.get("HOST", "0.0.0.0")
    print(f"  sn_archive_analyser UI → http://localhost:{port}")
    print("  Press Ctrl+C to stop.\n")
    app.run(host=host, debug=False, port=port, threaded=True)
