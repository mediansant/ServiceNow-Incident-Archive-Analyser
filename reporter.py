"""
reporter.py — Output formatting for archive candidates.

Supported formats: table (default, console), csv, json.
A summary line is always printed at the end of every run.
"""
import csv
import json
import sys
from typing import IO, Optional

from tabulate import tabulate

from filters import PRIORITY_LABELS, STATE_LABELS, _val, _display

# Columns included in every output format
_CSV_FIELDS = [
    "sys_id",
    "number",
    "short_description",
    "state",
    "priority",
    "resolved_at",
    "last_updated",
    "assigned_to",
    "assignment_group",
    "category",
    "flags",
]


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def generate_report(
    candidates: list[dict],
    total_evaluated: int,
    config: dict,
    output_file: Optional[IO] = None,
) -> None:
    """Write the report in the configured format, then print a summary line."""
    fmt = config.get("output", "table")
    out = output_file or sys.stdout

    if fmt == "table":
        _output_table(candidates, out)
    elif fmt == "csv":
        _output_csv(candidates, out)
    elif fmt == "json":
        _output_json(candidates, out)

    _print_summary(candidates, total_evaluated, out, output_file is not None)


# ---------------------------------------------------------------------------
# Format renderers
# ---------------------------------------------------------------------------

def _output_table(candidates: list[dict], out: IO) -> None:
    if not candidates:
        print(
            "No archive candidates found matching the specified criteria.",
            file=out,
        )
        return

    headers = [
        "NUMBER",
        "STATE",
        "PRIORITY",
        "RESOLVED_AT",
        "LAST_UPDATED",
        "ASSIGNMENT_GROUP",
        "FLAGS",
    ]
    rows = []
    for inc in candidates:
        r = _format_row(inc)
        rows.append([
            r["number"],
            r["state"],
            r["priority"],
            r["resolved_at"],
            r["last_updated"],
            r["assignment_group"],
            r["flags"],
        ])

    print(tabulate(rows, headers=headers, tablefmt="simple"), file=out)


def _output_csv(candidates: list[dict], out: IO) -> None:
    writer = csv.DictWriter(out, fieldnames=_CSV_FIELDS, extrasaction="ignore")
    writer.writeheader()
    for inc in candidates:
        writer.writerow(_format_row(inc))


def _output_json(candidates: list[dict], out: IO) -> None:
    records = [_format_row(inc) for inc in candidates]
    json.dump(records, out, indent=2, ensure_ascii=False)
    print(file=out)  # trailing newline


# ---------------------------------------------------------------------------
# Summary line
# ---------------------------------------------------------------------------

def _print_summary(
    candidates: list[dict],
    total_evaluated: int,
    out: IO,
    has_file: bool,
) -> None:
    """Print a one-line summary.

    When output is going to a file, the summary is written to *both* the file
    and stderr so it is always visible on the terminal.
    """
    flagged = sum(1 for inc in candidates if inc.get("_flags"))
    summary = (
        f"Summary: {len(candidates):,} candidates from {total_evaluated:,} evaluated. "
        f"{flagged:,} flagged with warnings."
    )
    print(f"\n{summary}", file=out)
    if has_file:
        print(f"\n{summary}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Row formatter (shared across all output formats)
# ---------------------------------------------------------------------------

def _format_row(inc: dict) -> dict:
    resolved = _val(inc.get("resolved_at")) or _val(inc.get("closed_at"))
    return {
        "sys_id": _val(inc.get("sys_id")),
        "number": _val(inc.get("number")),
        "short_description": _display(inc.get("short_description")),
        "state": STATE_LABELS.get(
            _val(inc.get("state")), _display(inc.get("state"))
        ),
        "priority": PRIORITY_LABELS.get(
            _val(inc.get("priority")), _display(inc.get("priority"))
        ),
        "resolved_at": resolved[:10] if resolved else "",
        "last_updated": _val(inc.get("sys_updated_on"))[:10],
        "assigned_to": _display(inc.get("assigned_to")),
        "assignment_group": _display(inc.get("assignment_group")),
        "category": _display(inc.get("category")),
        "flags": ", ".join(inc.get("_flags", [])),
    }
