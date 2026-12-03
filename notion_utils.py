# notion_utils.py
"""
Utility functions for interacting with the Notion API.

Phase 1: generic query_notion_database()
"""

import os
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


NOTION_API_BASE = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"

# (connect, read) timeout in seconds. Without a timeout, a dropped
# connection makes requests wait forever and the daily run never finishes.
REQUEST_TIMEOUT = (10, 30)


def _build_notion_session() -> requests.Session:
    """Session that retries transient network errors and 429/5xx responses.

    POST is included because Notion database queries are read-only.
    """
    # 3 attempts in all; urllib3 waits 0s then 4s between them. Worst case
    # per call is about 3 x (10s + 30s) + 4s, roughly 2 minutes. Retry-After
    # is ignored so a rate-limit reply can't make the run sleep for minutes.
    retry = Retry(
        total=2,
        backoff_factor=2,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET", "POST"}),
        respect_retry_after_header=False,
        raise_on_status=False,
    )
    session = requests.Session()
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


notion_session = _build_notion_session()


def _notion_headers() -> dict:
    """Build standard headers for Notion API calls."""
    token = os.environ.get("NOTION_SECRET")
    if not token:
        raise EnvironmentError("NOTION_SECRET environment variable not set.")
    return {
        "Authorization": f"Bearer {token}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }


def query_notion_database(database_id: str, payload: dict) -> dict:
    """
    Generic wrapper for querying any Notion database.

    Args:
        database_id: The Notion database ID.
        payload: The JSON body for the query (filters, sorts, etc.).

    Returns:
        Parsed JSON response from Notion as a dict.
    """
    url = f"{NOTION_API_BASE}/databases/{database_id}/query"
    headers = _notion_headers()

    response = notion_session.post(
        url, headers=headers, json=payload, timeout=REQUEST_TIMEOUT
    )
    response.raise_for_status()
    return response.json()
