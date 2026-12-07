"""Connector base class: polite HTTP with an on-disk cache.

Public biomedical APIs are free but rate-limited; a reasoning run issues hundreds of
queries. Every connector therefore goes through :class:`HttpSource`, which caches
responses on disk (keyed by URL + params + body) and retries transient failures.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import httpx

from parallax.models import Document

log = logging.getLogger(__name__)

USER_AGENT = "parallax-reasoning/0.1 (+https://github.com/sonishsivarajkumar/parallax)"


def default_cache_dir() -> Path:
    return Path(os.environ.get("PARALLAX_CACHE", Path.home() / ".cache" / "parallax"))


class Source(ABC):
    """A searchable evidence source."""

    name: str = "source"
    description: str = ""

    @abstractmethod
    def search(self, query: str, limit: int = 5) -> list[Document]:
        """Return up to ``limit`` documents for a free-text query."""


class HttpSource(Source):
    base_url: str = ""
    min_interval: float = 0.34  # seconds between live requests (~3 req/s)

    def __init__(
        self,
        client: httpx.Client | None = None,
        cache_dir: Path | None = None,
        use_cache: bool = True,
    ) -> None:
        self.client = client or httpx.Client(
            timeout=30.0, headers={"User-Agent": USER_AGENT}, follow_redirects=True
        )
        self.cache_dir = (cache_dir or default_cache_dir()) / self.name
        self.use_cache = use_cache
        self._last = 0.0
        self._lock = threading.Lock()

    # -- caching -------------------------------------------------------------------
    def _key(self, method: str, url: str, params: Any, body: Any) -> Path:
        raw = json.dumps([method, url, params, body], sort_keys=True, default=str)
        return self.cache_dir / f"{hashlib.sha256(raw.encode()).hexdigest()[:32]}.json"

    def request_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        retries: int = 3,
    ) -> Any:
        return json.loads(self.request_text(url, params, json_body, retries))

    def request_text(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        retries: int = 3,
    ) -> str:
        method = "POST" if json_body is not None else "GET"
        path = self._key(method, url, params, json_body)
        if self.use_cache and path.exists():
            return path.read_text()

        last_exc: Exception | None = None
        for attempt in range(retries):
            with self._lock:  # polite per-source throttle, shared across worker threads
                wait = self.min_interval - (time.monotonic() - self._last)
                if wait > 0:
                    time.sleep(wait)
                self._last = time.monotonic()
            try:
                if json_body is not None:
                    resp = self.client.post(url, params=params, json=json_body)
                else:
                    resp = self.client.get(url, params=params)
                if resp.status_code in (429, 500, 502, 503, 504):
                    raise httpx.HTTPStatusError("retryable", request=resp.request, response=resp)
                resp.raise_for_status()
                text = resp.text
                if self.use_cache:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(text)
                return text
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                last_exc = exc
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if status is not None and status < 500 and status != 429:
                    break
                time.sleep(min(2**attempt, 8) * 0.5)
        raise RuntimeError(f"{self.name}: request failed for {url}: {last_exc}")
