"""
client.py — ServiceNow Table API client.

Features:
  - Basic auth (user/password) or Bearer token
  - Paginated GET /api/now/table/incident  (page size 1 000)
  - Batch enrichment queries: SLA breaches, open child tasks, attachments
  - Retry with exponential backoff on 429 (rate-limited) and 503 (unavailable)
  - Lightweight connection test on startup
"""
import sys
import time
from typing import Optional

import requests

PAGE_SIZE = 1_000       # Records per API page
BATCH_SIZE = 75         # sys_ids per enrichment batch query
                        # 75 × 33 chars ≈ 2.5 KB per URL — safely under the
                        # 8 KB limit most servers enforce (414 at 500 ids)
MAX_RETRIES = 5
BASE_BACKOFF = 1.0      # seconds; doubles each retry


class ServiceNowError(Exception):
    """Raised for unrecoverable API errors."""


class ServiceNowClient:
    def __init__(
        self,
        instance: str,
        user: Optional[str] = None,
        password: Optional[str] = None,
        token: Optional[str] = None,
    ) -> None:
        self.base_url = instance.rstrip("/")
        self._session = requests.Session()
        self._session.headers.update(
            {
                "Accept": "application/json",
                "Content-Type": "application/json",
            }
        )
        if token:
            self._session.headers["Authorization"] = f"Bearer {token}"
        elif user and password:
            self._session.auth = (user, password)

    # -----------------------------------------------------------------------
    # Public interface
    # -----------------------------------------------------------------------

    def test_connection(self) -> None:
        """Verify connectivity and credentials with a minimal read."""
        self._get(
            "/api/now/table/sys_properties",
            params={"sysparm_limit": 1, "sysparm_fields": "sys_id"},
        )

    def get_incidents(self, query: str, fields: list[str], limit: int) -> list[dict]:
        """Return up to *limit* incidents matching *query*.

        Uses sysparm_display_value=all so every reference field carries both
        the raw ``value`` (sys_id / code) and the human ``display_value``.
        """
        all_records: list[dict] = []
        offset = 0

        while offset < limit:
            batch = min(PAGE_SIZE, limit - offset)
            params = {
                "sysparm_query": query,
                "sysparm_fields": ",".join(fields),
                "sysparm_limit": batch,
                "sysparm_offset": offset,
                "sysparm_display_value": "all",
                "sysparm_exclude_reference_link": "true",
            }
            data = self._get("/api/now/table/incident", params=params)
            records: list[dict] = data.get("result", [])
            all_records.extend(records)

            if len(records) < batch:
                break  # Reached end of result set

            offset += batch
            if offset % 5_000 == 0:
                print(f"  … {offset:,} records fetched so far", file=sys.stderr)

        return all_records

    def get_sla_breaches(self, sys_ids: list[str]) -> set[str]:
        """Return the subset of *sys_ids* that have at least one breached SLA."""
        return self._batch_query(
            table="task_sla",
            ref_field="task",
            sys_ids=sys_ids,
            extra_query="has_breached=true",
            return_field="task",
        )

    def get_open_child_tasks(self, sys_ids: list[str]) -> set[str]:
        """Return the subset of *sys_ids* that have open incident_task children."""
        return self._batch_query(
            table="incident_task",
            ref_field="parent",
            sys_ids=sys_ids,
            extra_query="active=true",
            return_field="parent",
        )

    def get_attachments(self, sys_ids: list[str]) -> set[str]:
        """Return the subset of *sys_ids* that have at least one attachment."""
        return self._batch_query(
            table="sys_attachment",
            ref_field="table_sys_id",
            sys_ids=sys_ids,
            extra_query="table_name=incident",
            return_field="table_sys_id",
        )

    # -----------------------------------------------------------------------
    # Internal helpers
    # -----------------------------------------------------------------------

    def _get(self, path: str, params: Optional[dict] = None) -> dict:
        url = f"{self.base_url}{path}"
        for attempt in range(MAX_RETRIES):
            try:
                resp = self._session.get(url, params=params, timeout=30)
            except requests.exceptions.ConnectionError as exc:
                raise ServiceNowError(f"Connection failed: {exc}") from exc
            except requests.exceptions.Timeout:
                raise ServiceNowError(f"Request timed out: {url}")

            if resp.status_code == 429:
                wait = int(resp.headers.get("Retry-After", BASE_BACKOFF * (2 ** attempt)))
                print(
                    f"  Rate limited (429). Waiting {wait}s before retry …",
                    file=sys.stderr,
                )
                time.sleep(wait)
                continue

            if resp.status_code == 503:
                wait = BASE_BACKOFF * (2 ** attempt)
                print(
                    f"  Service unavailable (503). Retrying in {wait:.1f}s …",
                    file=sys.stderr,
                )
                time.sleep(wait)
                continue

            if resp.status_code == 401:
                raise ServiceNowError(
                    "Authentication failed (401 Unauthorized). "
                    "Check --user/--password or --token."
                )
            if resp.status_code == 403:
                raise ServiceNowError(
                    "Permission denied (403 Forbidden). "
                    "The account may lack read access to the required tables."
                )
            if not resp.ok:
                snippet = resp.text[:300].replace("\n", " ")
                raise ServiceNowError(
                    f"HTTP {resp.status_code} from {url}: {snippet}"
                )

            try:
                return resp.json()
            except ValueError as exc:
                raise ServiceNowError(
                    f"Non-JSON response from {url}: {resp.text[:200]}"
                ) from exc

        raise ServiceNowError(
            f"Gave up after {MAX_RETRIES} retries for {url}"
        )

    def _batch_query(
        self,
        table: str,
        ref_field: str,
        sys_ids: list[str],
        extra_query: str,
        return_field: str,
    ) -> set[str]:
        """Query *table* in chunks, returning sys_ids that appear in results."""
        matched: set[str] = set()

        for i in range(0, len(sys_ids), BATCH_SIZE):
            chunk = sys_ids[i : i + BATCH_SIZE]
            ids_str = ",".join(chunk)
            query = f"{ref_field}IN{ids_str}"
            if extra_query:
                query += f"^{extra_query}"

            params = {
                "sysparm_query": query,
                "sysparm_fields": return_field,
                # Each incident can have many child records; allow headroom
                "sysparm_limit": len(chunk) * 20,
                "sysparm_display_value": "false",
                "sysparm_exclude_reference_link": "true",
            }
            data = self._get(f"/api/now/table/{table}", params=params)
            for record in data.get("result", []):
                val = record.get(return_field, "")
                if isinstance(val, dict):
                    val = val.get("value", "")
                if val:
                    matched.add(val)

        return matched
