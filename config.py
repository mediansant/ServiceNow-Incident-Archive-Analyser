"""
config.py — Load and merge configuration from CLI args, YAML file, .env, and defaults.

Priority (highest → lowest): CLI args > YAML config > .env / env vars > built-in defaults.
"""
import argparse
import os
import sys

import yaml
from dotenv import load_dotenv

# Built-in defaults (lowest priority)
DEFAULTS = {
    "resolved_days": 365,
    "updated_days": 180,
    "states": ["6", "7"],
    "exclude_priority": ["1", "2"],
    "categories": [],
    "groups": [],
    "include_attachments": False,
    "limit": 10000,
    "output": "table",
    "out_file": None,
    "dry_run": True,
    "mode": "all",
    "config": None,
}

# Environment variable → config key mappings (credentials only)
_ENV_MAP = {
    "SN_INSTANCE": "instance",
    "SN_USER": "user",
    "SN_PASSWORD": "password",
    "SN_TOKEN": "token",
}


def load_config() -> dict:
    """Parse CLI, load .env + optional YAML, and return a merged config dict."""
    # Load .env into os.environ before parsing (so help text can show env defaults)
    load_dotenv()

    parser = _build_parser()
    args = parser.parse_args()

    # Resolve YAML path: CLI flag takes priority over SN_CONFIG env var
    yaml_path = args.config or os.environ.get("SN_CONFIG")

    yaml_cfg = _load_yaml(yaml_path) if yaml_path else {}

    # Merge in priority order: defaults → env → yaml → CLI
    config = dict(DEFAULTS)
    _apply_env(config)
    _apply_yaml(config, yaml_cfg)
    _apply_args(config, args)

    _validate(config)
    return config


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python main.py",
        description=(
            "sn_archive_analyser — identify ServiceNow incidents that are candidates\n"
            "for archiving based on configurable age, state, and priority criteria.\n\n"
            "This tool is READ-ONLY and will never modify any data in your instance.\n"
            "Credentials are read from CLI flags or a .env file (SN_INSTANCE, SN_USER,\n"
            "SN_PASSWORD, SN_TOKEN)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
examples:
  # Minimal run — credentials from .env:
  python main.py --instance https://myco.service-now.com

  # Export CSV with looser age threshold:
  python main.py --instance https://myco.service-now.com \\
      --resolved-days 730 --output csv --out-file candidates.csv

  # Bearer token, include all priorities, scope to one group:
  python main.py --instance https://myco.service-now.com \\
      --token $MY_TOKEN --exclude-priority "" --groups "Network Operations"

  # Load all defaults from a YAML config file:
  python main.py --config config.yaml

  # OR-mode: flag if EITHER age OR staleness threshold is met:
  python main.py --config config.yaml --mode any
        """,
    )

    # --- Connection ---------------------------------------------------------
    conn = parser.add_argument_group("connection")
    conn.add_argument(
        "--instance",
        metavar="URL",
        help=(
            "ServiceNow instance base URL, e.g. https://myco.service-now.com. "
            "Required. Can also be set via SN_INSTANCE in .env."
        ),
    )
    conn.add_argument(
        "--user",
        metavar="USERNAME",
        help=(
            "Username for HTTP Basic authentication. "
            "Use together with --password. Can also be set via SN_USER in .env."
        ),
    )
    conn.add_argument(
        "--password",
        metavar="PASSWORD",
        help=(
            "Password for HTTP Basic authentication. "
            "Use together with --user. Can also be set via SN_PASSWORD in .env."
        ),
    )
    conn.add_argument(
        "--token",
        metavar="TOKEN",
        help=(
            "Bearer (OAuth) token. Takes precedence over --user/--password. "
            "Can also be set via SN_TOKEN in .env."
        ),
    )

    # --- Filter criteria ----------------------------------------------------
    flt = parser.add_argument_group("filter criteria")
    flt.add_argument(
        "--resolved-days",
        type=int,
        metavar="N",
        dest="resolved_days",
        help=(
            f"Archive candidates must have been resolved/closed more than N days ago "
            f"(default: {DEFAULTS['resolved_days']}). "
            "Matches resolved_at or closed_at on the incident."
        ),
    )
    flt.add_argument(
        "--updated-days",
        type=int,
        metavar="N",
        dest="updated_days",
        help=(
            f"Archive candidates must have had no sys_updated_on activity for N days "
            f"(default: {DEFAULTS['updated_days']})."
        ),
    )
    flt.add_argument(
        "--states",
        metavar="CODES",
        help=(
            f"Comma-separated incident state codes to consider "
            f"(default: {','.join(DEFAULTS['states'])}). "
            "Standard codes: 1=New, 2=In Progress, 3=On Hold, "
            "6=Resolved, 7=Closed, 8=Cancelled."
        ),
    )
    flt.add_argument(
        "--exclude-priority",
        metavar="CODES",
        dest="exclude_priority",
        help=(
            f"Comma-separated priority codes to exclude from candidates "
            f"(default: {','.join(DEFAULTS['exclude_priority'])} — skips P1/P2). "
            "Codes: 1=Critical, 2=High, 3=Moderate, 4=Low, 5=Planning. "
            'Pass an empty string ("") to include all priorities.'
        ),
    )
    flt.add_argument(
        "--categories",
        metavar="LIST",
        help=(
            "Comma-separated category values to limit the analysis to "
            "(default: all categories). "
            "Example: --categories network,hardware,software"
        ),
    )
    flt.add_argument(
        "--groups",
        metavar="LIST",
        help=(
            "Comma-separated assignment group names to scope the analysis to "
            "(default: all groups). "
            "Example: --groups \"Network Operations,Desktop Support\""
        ),
    )
    flt.add_argument(
        "--include-attachments",
        action="store_true",
        default=None,
        dest="include_attachments",
        help=(
            "Include incidents that have attachments as archive candidates. "
            "These are riskier to archive because attachments may be needed. "
            "By default, incidents with attachments are EXCLUDED from candidates "
            "but counted in the attachment statistic."
        ),
    )
    flt.add_argument(
        "--mode",
        choices=["all", "any"],
        help=(
            "How age and staleness gates are combined. "
            '"all" (default) = incident must meet BOTH resolved-days AND updated-days. '
            '"any" = incident meets EITHER threshold.'
        ),
    )

    # --- Output -------------------------------------------------------------
    out = parser.add_argument_group("output")
    out.add_argument(
        "--limit",
        type=int,
        metavar="N",
        help=(
            f"Maximum number of incidents to evaluate (default: {DEFAULTS['limit']:,}). "
            "Fetched via paginated Table API calls."
        ),
    )
    out.add_argument(
        "--output",
        choices=["table", "csv", "json"],
        help=(
            f"Output format (default: {DEFAULTS['output']}). "
            '"table" renders a console-friendly aligned table. '
            '"csv" is suitable for Excel or a PA dashboard import. '
            '"json" is suitable for programmatic consumption or an import set.'
        ),
    )
    out.add_argument(
        "--out-file",
        metavar="PATH",
        dest="out_file",
        help=(
            "Path for the report file. "
            "Defaults to an auto-generated name: "
            "sn_archive_candidates_YYYYMMDD_HHMMSS.<ext>. "
            'Pass "-" to write to stdout instead.'
        ),
    )

    # --- Misc ---------------------------------------------------------------
    misc = parser.add_argument_group("miscellaneous")
    misc.add_argument(
        "--config",
        metavar="PATH",
        help=(
            "Path to a YAML config file that supplies default values for any flag above. "
            "CLI args override config file values. "
            "See config.yaml.example for the full key list."
        ),
    )
    misc.add_argument(
        "--dry-run",
        action="store_true",
        default=None,
        dest="dry_run",
        help=(
            "Dry-run mode (always active — this tool is read-only and never modifies "
            "ServiceNow data). Included for scripting compatibility."
        ),
    )

    return parser


# ---------------------------------------------------------------------------
# Loaders / mergers
# ---------------------------------------------------------------------------

def _load_yaml(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except FileNotFoundError:
        print(f"Error: config file not found: {path}", file=sys.stderr)
        sys.exit(1)
    except yaml.YAMLError as exc:
        print(f"Error: invalid YAML in config file ({path}): {exc}", file=sys.stderr)
        sys.exit(1)
    if not isinstance(data, dict):
        return {}
    # Normalise keys: hyphen → underscore
    return {k.replace("-", "_"): v for k, v in data.items()}


def _apply_env(config: dict) -> None:
    """Fill credential keys from environment variables (lower priority than YAML)."""
    for env_key, cfg_key in _ENV_MAP.items():
        val = os.environ.get(env_key)
        if val:
            config.setdefault(cfg_key, val)
            if config.get(cfg_key) is None:
                config[cfg_key] = val


def _apply_yaml(config: dict, yaml_cfg: dict) -> None:
    """Merge YAML values into config, normalising list-type fields."""
    list_fields = {"states", "exclude_priority", "categories", "groups"}
    for key, val in yaml_cfg.items():
        if key in list_fields:
            # Accept both a YAML list and a comma-separated string
            if isinstance(val, list):
                config[key] = [str(v).strip() for v in val]
            elif isinstance(val, str):
                config[key] = [v.strip() for v in val.split(",") if v.strip()]
            else:
                config[key] = []
        else:
            config[key] = val


def _apply_args(config: dict, args: argparse.Namespace) -> None:
    """Apply only the CLI args that were explicitly provided (not just their defaults)."""
    # Simple string / int overrides
    for cli_attr, cfg_key in [
        ("instance", "instance"),
        ("user", "user"),
        ("password", "password"),
        ("token", "token"),
        ("resolved_days", "resolved_days"),
        ("updated_days", "updated_days"),
        ("limit", "limit"),
        ("output", "output"),
        ("out_file", "out_file"),
        ("mode", "mode"),
        ("config", "config"),
    ]:
        val = getattr(args, cli_attr, None)
        if val is not None:
            config[cfg_key] = val

    # List fields (comma-separated strings from CLI)
    for cli_attr, cfg_key in [
        ("states", "states"),
        ("exclude_priority", "exclude_priority"),
        ("categories", "categories"),
        ("groups", "groups"),
    ]:
        raw = getattr(args, cli_attr, None)
        if raw is not None:
            config[cfg_key] = [v.strip() for v in raw.split(",") if v.strip()]

    # Boolean flags (None = not provided by user)
    if args.include_attachments is not None:
        config["include_attachments"] = args.include_attachments
    if args.dry_run is not None:
        config["dry_run"] = args.dry_run


def _validate(config: dict) -> None:
    errors = []

    if not config.get("instance"):
        errors.append(
            "ServiceNow instance URL is required.\n"
            "  Use --instance https://yourco.service-now.com "
            "or set SN_INSTANCE in .env"
        )

    has_basic = config.get("user") and config.get("password")
    has_bearer = bool(config.get("token"))
    if not has_basic and not has_bearer:
        errors.append(
            "Authentication credentials are required.\n"
            "  Basic auth:   --user <user> --password <pass>  (or SN_USER / SN_PASSWORD)\n"
            "  Bearer token: --token <token>                  (or SN_TOKEN)"
        )

    if config.get("limit", 1) < 1:
        errors.append("--limit must be a positive integer.")

    if errors:
        for err in errors:
            print(f"Error: {err}", file=sys.stderr)
        sys.exit(1)
