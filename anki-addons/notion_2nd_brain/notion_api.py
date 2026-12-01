"""Minimal client for the official Notion API (no third-party dependencies)."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Iterator, List, Optional

API_URL = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
# Notion allows ~3 requests per second per integration.
MIN_INTERVAL = 0.35


class NotionError(Exception):
    """Raised when the Notion API cannot be reached or returns an error."""


class NotionAPI:
    def __init__(self, token: str, timeout: int = 30) -> None:
        if not token or token.startswith("<"):
            raise NotionError("Notion token is not set in the add-on config")
        self.token = token
        self.timeout = timeout
        self._last_call = 0.0

    # ---- low level -------------------------------------------------------
    def _request(self, method: str, path: str, body: Optional[dict] = None) -> dict:
        url = f"{API_URL}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        for attempt in range(6):
            wait = MIN_INTERVAL - (time.monotonic() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            req = urllib.request.Request(url, data=data, method=method)
            req.add_header("Authorization", f"Bearer {self.token}")
            req.add_header("Notion-Version", NOTION_VERSION)
            req.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    self._last_call = time.monotonic()
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                self._last_call = time.monotonic()
                if exc.code == 429 or exc.code >= 500:
                    retry_after = exc.headers.get("Retry-After")
                    time.sleep(float(retry_after) if retry_after else 2 ** attempt)
                    continue
                detail = exc.read().decode("utf-8", "replace")
                raise NotionError(f"Notion API {exc.code}: {detail}") from exc
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                if attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                raise NotionError(f"Cannot reach Notion: {exc}") from exc
        raise NotionError(f"Notion API kept failing for {path}")

    # ---- high level ------------------------------------------------------
    def query_database(self, database_id: str) -> Iterator[Dict[str, Any]]:
        """Yield every page (row) of a database."""
        cursor: Optional[str] = None
        while True:
            body: Dict[str, Any] = {"page_size": 100}
            if cursor:
                body["start_cursor"] = cursor
            data = self._request("POST", f"/databases/{database_id}/query", body)
            yield from data.get("results", [])
            if not data.get("has_more"):
                return
            cursor = data.get("next_cursor")

    def block_children(self, block_id: str) -> List[Dict[str, Any]]:
        """Return all direct children of a block or page."""
        out: List[Dict[str, Any]] = []
        cursor: Optional[str] = None
        while True:
            path = f"/blocks/{block_id}/children?page_size=100"
            if cursor:
                path += f"&start_cursor={cursor}"
            data = self._request("GET", path)
            out.extend(data.get("results", []))
            if not data.get("has_more"):
                return out
            cursor = data.get("next_cursor")
