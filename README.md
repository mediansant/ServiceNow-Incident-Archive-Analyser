# sn_archive_analyser

A read-only tool that identifies ServiceNow incidents that are candidates for archiving — based on configurable age, staleness, state, and priority criteria.

Available as both a **command-line tool** and a **web UI**.  
**This tool never writes to ServiceNow.** Every request is a read-only `GET`.

---

## Contents

- [Requirements](#requirements)
- [Installation](#installation)
- [Credentials](#credentials)
- [Command-line usage](#command-line-usage)
- [Web UI usage](#web-ui-usage)
- [All parameters](#all-parameters)
- [How candidates are selected](#how-candidates-are-selected)
- [Output formats](#output-formats)
- [Config file](#config-file)
- [Project structure](#project-structure)

---

## Requirements

- Python 3.9 or later
- A ServiceNow account with **read** access to:
  `incident`, `task_sla`, `incident_task`, `sys_attachment`, `sys_properties`

---

## Installation

```bash
git clone <repo-url>
cd sn_archive_analyser
pip install -r requirements.txt
```

---

## Credentials

Credentials can be provided via CLI flags, environment variables, or a `.env` file.

Copy the template and fill in your values:

```bash
cp .env .env.local          # or edit .env directly — it is already in .gitignore
```

| Variable | Description |
|---|---|
| `SN_INSTANCE` | Instance base URL — `https://yourco.service-now.com` |
| `SN_USER` | Username for Basic authentication |
| `SN_PASSWORD` | Password for Basic authentication |
| `SN_TOKEN` | Bearer / OAuth token (takes precedence over user + password) |

> `.env` is listed in `.gitignore` and will not be committed.

---

## Command-line usage

The CLI is the best option for large datasets, scheduled runs, or when you need output in a file.

### Quick start

```bash
# Credentials from .env — report auto-saved to sn_archive_candidates_YYYYMMDD_HHMMSS.txt
python main.py --instance https://yourco.service-now.com

# CSV report saved automatically
python main.py --instance https://yourco.service-now.com --output csv

# Specify an explicit output path
python main.py --instance https://yourco.service-now.com --output csv --out-file report.csv

# Print to stdout (pipe-friendly)
python main.py --instance https://yourco.service-now.com --out-file -

# Load defaults from a YAML config file
python main.py --config config.yaml

# Full help
python main.py --help
```

### Example run

```
[DRY RUN] Read-only mode — no data will be modified.
Connecting to https://yourco.service-now.com …
Connection OK.
Encoded query : stateIN6,7^priorityNOT IN1,2
Evaluating up to 10,000 incidents …
Fetched 8,432 incidents from the instance.
After local filters: 1,847 candidates (6,585 excluded by age/staleness — mode=all).
Checking SLA breaches …
  → 23 with SLA breaches.
Checking open child tasks …
  → 4 with open child tasks.
Checking attachments …
  → 311 with attachments (will be excluded from candidates).
Final candidate count after attachment filter: 1,536.

NUMBER        STATE    PRIORITY      RESOLVED_AT  LAST_UPDATED  ASSIGNMENT_GROUP    FLAGS
------------  -------  ------------  -----------  ------------  ------------------  -----------
INC0085929    Closed   3 - Moderate  2019-06-25   2021-08-25    IT Client Systems
INC0025659    Closed   3 - Moderate  2025-01-22   2026-03-28    Powerkart Support   SLA breach
...

Summary: 1,536 candidates from 8,432 evaluated. 23 flagged with warnings.
Report written to: sn_archive_candidates_20260604_143022.txt
```

---

## Web UI usage

The web UI is the best option for ad-hoc analysis, sharing results with colleagues, or when you want a visual overview.

### Start the server

```bash
python app.py
```

Then open **http://localhost:8080** in your browser.

```bash
# Custom port
PORT=9001 python app.py
```

> macOS Monterey and later reserves port 5000 for AirPlay Receiver.  
> The default port is **8080** to avoid this conflict.

### Features

- **All parameters** available as form fields — no command line needed
- **Live progress** — the overlay updates as each analysis step completes (connecting → fetching → filtering → SLA check → done)
- **Interactive results table** — searchable, sortable, paginated via DataTables
- **Incident links** — each incident number links directly to the record in your ServiceNow instance
- **Colour-coded flags** — SLA breach (red), open child tasks (orange), has attachments (blue)
- **One-click download** — export to CSV or JSON without any server round-trip
- **Instance URL pre-filled** from `SN_INSTANCE` in `.env`

### Screenshot walkthrough

```
┌─────────────────────────────────────────────────────────────┐
│  ServiceNow Archive Analyser               [READ-ONLY]      │
├─────────────────────────────────────────────────────────────┤
│  ▸ Connection & Authentication                              │
│  ▸ Filter Criteria                                          │
│  ▸ Scope                                                    │
│                          [ Analyse ]                        │
├─────────────────────────────────────────────────────────────┤
│  8,432    1,536     23        23       4        311         │
│  Eval'd  Candidts  Flagged  SLA Br.  Child    Attachmts     │
├─────────────────────────────────────────────────────────────┤
│  NUMBER        STATE   PRIORITY    RESOLVED  FLAGS          │
│  INC0085929    Closed  3-Moderate  2019-06   —              │
│  INC0025659    Closed  3-Moderate  2025-01   SLA breach     │
│  ...                                                        │
│                        [Download CSV]  [Download JSON]      │
└─────────────────────────────────────────────────────────────┘
```

---

## All parameters

| Parameter | CLI flag | Default | Description |
|---|---|---|---|
| Instance URL | `--instance` | *required* | Base URL. Also: `SN_INSTANCE` in `.env` |
| Username | `--user` | — | Basic auth. Also: `SN_USER` |
| Password | `--password` | — | Basic auth. Also: `SN_PASSWORD` |
| Token | `--token` | — | Bearer token — overrides user/password. Also: `SN_TOKEN` |
| Resolved age | `--resolved-days` | `365` | Candidates resolved/closed more than N days ago |
| Staleness | `--updated-days` | `180` | Candidates with no activity for N days |
| States | `--states` | `6,7` | Comma-separated state codes to include |
| Exclude priority | `--exclude-priority` | `1,2` | Priority codes to skip (P1/P2 by default). Pass `""` to include all |
| Categories | `--categories` | all | Comma-separated category values |
| Groups | `--groups` | all | Comma-separated assignment group names |
| Attachments | `--include-attachments` | off | Include incidents with attachments (excluded by default) |
| Gate mode | `--mode` | `all` | `all` = must meet both age AND staleness; `any` = either |
| Limit | `--limit` | `10,000` | Max incidents to evaluate (UI cap: 50,000) |
| Output format | `--output` | `table` | `table` / `csv` / `json` |
| Output file | `--out-file` | auto | Auto-generated filename. Pass `-` for stdout |
| Config file | `--config` | — | YAML file of default values |

**State codes:** 1 = New, 2 = In Progress, 3 = On Hold, 6 = Resolved, 7 = Closed, 8 = Cancelled  
**Priority codes:** 1 = Critical, 2 = High, 3 = Moderate, 4 = Low, 5 = Planning

---

## How candidates are selected

Selection happens in three stages:

### Stage 1 — Server-side filtering (sent to ServiceNow API)

Applied via `sysparm_query`. Limits the records fetched from the instance:

- State is in `--states`
- Priority is **not** in `--exclude-priority`
- Category is in `--categories` (when specified)
- Assignment group name is in `--groups` (when specified)

### Stage 2 — Local filtering (in Python)

Applied after fetching:

- **Age gate:** `resolved_at` or `closed_at` is older than `--resolved-days`
- **Staleness gate:** `sys_updated_on` is older than `--updated-days`
- With `--mode all` (default): both gates must pass
- With `--mode any`: either gate is sufficient

### Stage 3 — Enrichment flags (separate batch queries)

Each flag is a warning, not an automatic exclusion — except attachments:

| Flag | Source table | Meaning |
|---|---|---|
| `SLA breach` | `task_sla` | At least one SLA record is breached |
| `open child tasks` | `incident_task` | Has active child tasks |
| `has attachments` | `sys_attachment` | Has file attachments — **excluded by default**, included with `--include-attachments` |

---

## Output formats

### table

Console-friendly aligned table. Default for both CLI and file output.

```
NUMBER       STATE   PRIORITY      RESOLVED_AT  LAST_UPDATED  ASSIGNMENT_GROUP    FLAGS
-----------  ------  ------------  -----------  ------------  ------------------  ----------
INC0085929   Closed  3 - Moderate  2019-06-25   2021-08-25    IT Client Systems
INC0025659   Closed  3 - Moderate  2025-01-22   2026-03-28    Powerkart Support   SLA breach

Summary: 1,536 candidates from 8,432 evaluated. 23 flagged with warnings.
```

### csv

Full record including `sys_id`, `short_description`, `assigned_to`, `category`.  
Suitable for Excel, Power BI, or a ServiceNow Performance Analytics import.

### json

Array of objects with the same fields as CSV.  
Suitable for scripting or feeding into a ServiceNow import set.

---

## Config file

All CLI flags can be stored in a YAML file and loaded with `--config`:

```bash
cp config.yaml.example config.yaml
# Edit config.yaml, then:
python main.py --config config.yaml
# CLI flags still override config file values
python main.py --config config.yaml --resolved-days 730
```

See `config.yaml.example` for the full key list with comments.

---

## Project structure

```
sn_archive_analyser/
│
├── main.py              # CLI entry point
├── app.py               # Web UI entry point (Flask)
│
├── config.py            # Argument parsing, .env + YAML loading, validation
├── client.py            # ServiceNow Table API client
│                        #   — pagination, Basic/Bearer auth, retry on 429/503
│                        #   — batch enrichment queries (chunked to avoid 414)
├── filters.py           # Query builder, local age/staleness filter, flag logic
├── reporter.py          # table / csv / json output + summary line
│
├── templates/
│   └── index.html       # Single-page web UI (Bootstrap 5 + DataTables)
│
├── requirements.txt
├── .env                 # Your credentials — NOT committed (see .gitignore)
├── .env.example         # Credential template
├── .gitignore
└── config.yaml.example  # Full parameter reference with comments
```

### API calls per run

| # | Table | Purpose |
|---|---|---|
| 1 | `sys_properties` | Lightweight connection test |
| 1 – N | `incident` | Paginated fetch (1,000 records / page) |
| 0 – M | `task_sla` | SLA breach check — batched 75 sys_ids / request |
| 0 – M | `incident_task` | Open child task check — batched |
| 0 – M | `sys_attachment` | Attachment check — batched |

All requests are `GET` only. No data is created, modified, or deleted.
