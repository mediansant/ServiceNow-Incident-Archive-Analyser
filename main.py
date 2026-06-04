#!/usr/bin/env python3
"""
main.py — sn_archive_analyser entry point.

Usage:
    python main.py --help
    python main.py --instance https://myco.service-now.com   # credentials from .env
    python main.py --config config.yaml --output csv         # auto-named output file
    python main.py --out-file -                              # force output to stdout

This tool is READ-ONLY.  It never creates, updates, or deletes any ServiceNow record.
"""
import sys
from datetime import datetime

from config import load_config
from client import ServiceNowClient, ServiceNowError
from filters import (
    FIELDS,
    build_server_query,
    apply_local_filters,
    add_flags,
    get_sys_id,
)
from reporter import generate_report


def main() -> None:
    config = load_config()

    # Always remind operators this tool is read-only
    print("[DRY RUN] Read-only mode — no data will be modified.", file=sys.stderr)

    # ------------------------------------------------------------------
    # 1. Connect
    # ------------------------------------------------------------------
    client = ServiceNowClient(
        instance=config["instance"],
        user=config.get("user"),
        password=config.get("password"),
        token=config.get("token"),
    )

    print(f"Connecting to {config['instance']} …", file=sys.stderr)
    try:
        client.test_connection()
    except ServiceNowError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
    print("Connection OK.", file=sys.stderr)

    # ------------------------------------------------------------------
    # 2. Fetch incidents (server-side filtered)
    # ------------------------------------------------------------------
    query = build_server_query(config)
    print(
        f"Encoded query : {query or '(no server filters)'}",
        file=sys.stderr,
    )
    print(
        f"Evaluating up to {config['limit']:,} incidents …",
        file=sys.stderr,
    )

    try:
        incidents = client.get_incidents(query, FIELDS, config["limit"])
    except ServiceNowError as exc:
        print(f"Error fetching incidents: {exc}", file=sys.stderr)
        sys.exit(1)

    print(f"Fetched {len(incidents):,} incidents from the instance.", file=sys.stderr)

    # ------------------------------------------------------------------
    # 3. Local filters: age gate + staleness gate
    # ------------------------------------------------------------------
    candidates, excluded = apply_local_filters(incidents, config)
    print(
        f"After local filters: {len(candidates):,} candidates "
        f"({excluded:,} excluded by age/staleness — mode={config['mode']}).",
        file=sys.stderr,
    )

    # ------------------------------------------------------------------
    # 4. Enrich with flags (SLA, child tasks, attachments)
    # ------------------------------------------------------------------
    sla_breaches: set[str] = set()
    child_tasks: set[str] = set()
    attachments: set[str] = set()

    if candidates:
        sys_ids = [get_sys_id(inc) for inc in candidates]
        sys_ids = [s for s in sys_ids if s]

        try:
            print("Checking SLA breaches …", file=sys.stderr)
            sla_breaches = client.get_sla_breaches(sys_ids)
            print(f"  → {len(sla_breaches):,} with SLA breaches.", file=sys.stderr)

            print("Checking open child tasks …", file=sys.stderr)
            child_tasks = client.get_open_child_tasks(sys_ids)
            print(
                f"  → {len(child_tasks):,} with open child tasks.",
                file=sys.stderr,
            )

            print("Checking attachments …", file=sys.stderr)
            attachments = client.get_attachments(sys_ids)
            disposition = (
                "flagged (--include-attachments is set)"
                if config.get("include_attachments")
                else "will be excluded from candidates"
            )
            print(
                f"  → {len(attachments):,} with attachments ({disposition}).",
                file=sys.stderr,
            )

        except ServiceNowError as exc:
            # Non-fatal: continue with empty enrichment sets, warn the user
            print(
                f"Warning: enrichment queries failed ({exc}). "
                "Flags will be absent from this run.",
                file=sys.stderr,
            )

        candidates = add_flags(candidates, sla_breaches, child_tasks, attachments, config)
        print(
            f"Final candidate count after attachment filter: {len(candidates):,}.",
            file=sys.stderr,
        )

    # ------------------------------------------------------------------
    # 5. Output report
    # ------------------------------------------------------------------
    out_path = config.get("out_file")

    # "-" is an explicit request for stdout; otherwise default to a file.
    if out_path == "-":
        out_path = None  # write to stdout
    elif not out_path:
        # Auto-generate a filename: sn_archive_candidates_YYYYMMDD_HHMMSS.<ext>
        ext = {"csv": "csv", "json": "json"}.get(config.get("output", "table"), "txt")
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = f"sn_archive_candidates_{timestamp}.{ext}"

    output_file = None
    if out_path:
        try:
            output_file = open(out_path, "w", newline="", encoding="utf-8")
        except OSError as exc:
            print(f"Error opening output file '{out_path}': {exc}", file=sys.stderr)
            sys.exit(1)

    try:
        generate_report(candidates, len(incidents), config, output_file)
    finally:
        if output_file:
            output_file.close()
            print(f"Report written to: {out_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
