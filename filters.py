"""
filters.py — Archive-candidacy logic.

Steps
-----
1. build_server_query()  — construct the encoded sysparm_query pushed to the API
                           (state gate, priority exclusion, category, group)
2. apply_local_filters() — age gate + staleness gate, with --mode=all|any
3. add_flags()           — attach warning flags (SLA breach, open child tasks,
                           has attachments) and optionally drop attachment records
"""
from datetime import datetime, timezone, timedelta
from typing import Optional

# Fields requested from the Table API
FIELDS = [
    "sys_id",
    "number",
    "short_description",
    "state",
    "priority",
    "resolved_at",
    "closed_at",
    "sys_updated_on",
    "assigned_to",
    "assignment_group",
    "category",
]

PRIORITY_LABELS: dict[str, str] = {
    "1": "1 - Critical",
    "2": "2 - High",
    "3": "3 - Moderate",
    "4": "4 - Low",
    "5": "5 - Planning",
}

STATE_LABELS: dict[str, str] = {
    "1": "New",
    "2": "In Progress",
    "3": "On Hold",
    "6": "Resolved",
    "7": "Closed",
    "8": "Cancelled",
}


# ---------------------------------------------------------------------------
# Field extraction helpers (handle sysparm_display_value=all response shape)
# ---------------------------------------------------------------------------

def _val(field) -> str:
    """Raw value — the code, sys_id, or scalar stored in the DB."""
    if isinstance(field, dict):
        return (field.get("value") or "").strip()
    return (field or "").strip()


def _display(field) -> str:
    """Human-readable display value; falls back to raw value.

    If the only value available looks like a bare sys_id (32 hex chars with no
    spaces), the referenced record is likely orphaned or ACL-restricted — return
    a short bracketed indicator rather than a raw GUID.
    """
    if isinstance(field, dict):
        dv = (field.get("display_value") or "").strip()
        rv = (field.get("value") or "").strip()
        if dv:
            return dv
        # Bare sys_id — shorten it for readability
        if rv and len(rv) == 32 and rv.isalnum():
            return f"[{rv[:8]}…]"
        return rv
    raw = (field or "").strip()
    if raw and len(raw) == 32 and raw.isalnum():
        return f"[{raw[:8]}…]"
    return raw


# ---------------------------------------------------------------------------
# 1. Server-side query builder
# ---------------------------------------------------------------------------

def build_server_query(config: dict) -> str:
    """Return an encoded ServiceNow query string for initial server-side filtering.

    All clauses are AND-joined (^).  This limits the dataset before local
    filtering and enrichment calls.
    """
    parts: list[str] = []

    # State gate
    states = config.get("states", [])
    if states:
        parts.append(f"stateIN{','.join(states)}")

    # Priority exclusion
    excluded_prio = config.get("exclude_priority", [])
    if excluded_prio:
        parts.append(f"priorityNOT IN{','.join(excluded_prio)}")

    # Category whitelist
    cats = config.get("categories", [])
    if cats:
        parts.append(f"categoryIN{','.join(cats)}")

    # Assignment group whitelist (match by display name)
    groups = config.get("groups", [])
    if groups:
        # Use dot-walk to match on the group's name field
        parts.append(f"assignment_group.nameIN{','.join(groups)}")

    return "^".join(parts)


# ---------------------------------------------------------------------------
# 2. Local filter: age gate + staleness gate
# ---------------------------------------------------------------------------

def apply_local_filters(incidents: list[dict], config: dict) -> tuple[list[dict], int]:
    """Filter incidents by resolved-days and updated-days thresholds.

    Returns:
        (candidates, excluded_count)

    Mode:
        "all"  — incident must satisfy BOTH age AND staleness gates (default)
        "any"  — incident satisfies EITHER gate
    """
    now = datetime.now(timezone.utc)
    resolved_cutoff = now - timedelta(days=config["resolved_days"])
    updated_cutoff = now - timedelta(days=config["updated_days"])
    mode = config.get("mode", "all")

    candidates: list[dict] = []
    excluded = 0

    for inc in incidents:
        # Age gate: resolved_at takes priority; fall back to closed_at
        resolved_str = _val(inc.get("resolved_at")) or _val(inc.get("closed_at"))
        updated_str = _val(inc.get("sys_updated_on"))

        resolved_dt = _parse_sn_dt(resolved_str)
        updated_dt = _parse_sn_dt(updated_str)

        age_ok = resolved_dt is not None and resolved_dt <= resolved_cutoff
        stale_ok = updated_dt is not None and updated_dt <= updated_cutoff

        if mode == "any":
            passes = age_ok or stale_ok
        else:
            passes = age_ok and stale_ok

        if passes:
            candidates.append(inc)
        else:
            excluded += 1

    return candidates, excluded


def _parse_sn_dt(dt_str: str) -> Optional[datetime]:
    """Parse a ServiceNow UTC datetime string into an aware datetime."""
    if not dt_str:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(dt_str, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# 3. Flag enrichment
# ---------------------------------------------------------------------------

def add_flags(
    candidates: list[dict],
    sla_breaches: set[str],
    child_tasks: set[str],
    attachment_ids: set[str],
    config: dict,
) -> list[dict]:
    """Attach a ``_flags`` list to each candidate and apply attachment filter.

    If ``include_attachments`` is False (default), records with attachments are
    removed from the candidate list entirely.  If True, they are retained with
    a 'has attachments' flag.
    """
    include_attachments: bool = config.get("include_attachments", False)
    result: list[dict] = []

    for inc in candidates:
        sys_id = _val(inc.get("sys_id"))
        flags: list[str] = []

        if sys_id in sla_breaches:
            flags.append("SLA breach")

        if sys_id in child_tasks:
            flags.append("open child tasks")

        if sys_id in attachment_ids:
            if not include_attachments:
                continue  # Exclude — riskier to archive
            flags.append("has attachments")

        enriched = dict(inc)
        enriched["_flags"] = flags
        result.append(enriched)

    return result


# ---------------------------------------------------------------------------
# Convenience accessor used by main.py
# ---------------------------------------------------------------------------

def get_sys_id(inc: dict) -> str:
    return _val(inc.get("sys_id"))
