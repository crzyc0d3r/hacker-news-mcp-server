"""Thin client for the public Hacker News API (https://github.com/HackerNews/API).

The API is unauthenticated and item-oriented: a story list endpoint returns
up to 500 item ids, and every item is a separate ``/v0/item/<id>.json``
request. The client therefore fetches items concurrently and memoises them
for a short time so that repeated tool calls do not hammer the endpoint.

``fetch_json`` is injectable so tests can serve fixtures without a network.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

DEFAULT_BASE_URL = "https://hacker-news.firebaseio.com/v0"
MAX_LIMIT = 100

JsonFetcher = Callable[[str], Any]


class HackerNewsError(Exception):
    pass


def _urllib_fetch(url: str, timeout: float = 10.0) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "hacker-news-mcp-server/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed public API host
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise HackerNewsError(f"HTTP {exc.code} for {url}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise HackerNewsError(f"network error for {url}: {exc}") from exc


def summarize_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """Project a raw item onto the fields a model actually needs."""
    item_id = item.get("id")
    posted = item.get("time")
    return {
        "id": item_id,
        "type": item.get("type"),
        "title": item.get("title"),
        "url": item.get("url"),
        "hn_url": f"https://news.ycombinator.com/item?id={item_id}" if item_id else None,
        "by": item.get("by"),
        "score": item.get("score"),
        "comments": item.get("descendants"),
        "posted_at": datetime.fromtimestamp(posted, tz=timezone.utc).isoformat() if posted else None,
        "text": item.get("text"),
        "dead": item.get("dead", False),
        "deleted": item.get("deleted", False),
    }


class HackerNewsClient:
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        fetch_json: Optional[JsonFetcher] = None,
        cache_ttl_s: float = 60.0,
        max_workers: int = 8,
    ):
        self.base_url = base_url.rstrip("/")
        self._fetch = fetch_json or _urllib_fetch
        self.cache_ttl_s = cache_ttl_s
        self.max_workers = max_workers
        self._cache: Dict[str, tuple] = {}
        self._lock = threading.Lock()

    # -- low level ----------------------------------------------------------
    def _get(self, path: str) -> Any:
        url = f"{self.base_url}/{path.lstrip('/')}"
        now = time.time()
        with self._lock:
            hit = self._cache.get(url)
            if hit and hit[0] > now:
                return hit[1]
        data = self._fetch(url)
        with self._lock:
            self._cache[url] = (now + self.cache_ttl_s, data)
        return data

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()

    # -- items --------------------------------------------------------------
    def item(self, item_id: int) -> Dict[str, Any]:
        if not isinstance(item_id, int) or item_id <= 0:
            raise ValueError("item id must be a positive integer")
        data = self._get(f"item/{item_id}.json")
        if not data:
            raise HackerNewsError(f"item {item_id} not found")
        return data

    def items(self, ids: List[int]) -> List[Dict[str, Any]]:
        """Fetch several items concurrently, preserving order; missing items are skipped."""
        if not ids:
            return []
        with ThreadPoolExecutor(max_workers=min(self.max_workers, len(ids))) as pool:
            results = list(pool.map(self._safe_item, ids))
        return [r for r in results if r]

    def _safe_item(self, item_id: int) -> Optional[Dict[str, Any]]:
        try:
            return self.item(item_id)
        except HackerNewsError:
            return None

    # -- story lists --------------------------------------------------------
    def story_ids(self, kind: str) -> List[int]:
        if kind not in ("top", "best", "new"):
            raise ValueError("kind must be 'top', 'best' or 'new'")
        ids = self._get(f"{kind}stories.json") or []
        return [int(i) for i in ids]

    def stories(self, kind: str, limit: int = 10) -> List[Dict[str, Any]]:
        limit = clamp_limit(limit)
        ids = self.story_ids(kind)[:limit]
        return [summarize_item(i) for i in self.items(ids)]


def clamp_limit(limit: Any) -> int:
    try:
        n = int(limit)
    except (TypeError, ValueError):
        raise ValueError("limit must be an integer") from None
    if n < 1:
        raise ValueError("limit must be at least 1")
    return min(n, MAX_LIMIT)
