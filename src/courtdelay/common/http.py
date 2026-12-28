"""Shared HTTP client: on-disk cache, single-threaded per-host rate limit, honest User-Agent,
append-only provenance manifest, and tier guards.

Every network request in this project goes through ``Client``. Source modules never import
httpx directly.

Cache layout: ``data/raw/<source>/<key>.<ext>`` with a sidecar ``<key>.meta.json``. The key is
sha256(method | url | body | vintage)[:24]. Only 2xx responses are served from cache; errors are
logged to the manifest but re-attempted on the next run. Passing ``vintage="2026-11"`` stores a
fresh copy alongside earlier ones for sources that change in place (StatCan tables, FJA page).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from courtdelay import __version__
from courtdelay.common import paths

log = logging.getLogger(__name__)

CONTACT_ENV = "COURTDELAY_CONTACT"

#: Default seconds between requests to the same host (court websites).
DEFAULT_DELAY = 4.0

#: Hosts whose published terms / nature permit faster polling. Seconds between requests.
FAST_HOSTS: dict[str, float] = {
    "www150.statcan.gc.ca": 2.0,  # Statistics Canada; robots.txt asks Crawl-delay: 2
    "huggingface.co": 1.0,
    "datasets-server.huggingface.co": 1.0,
    "web.archive.org": 2.0,  # Wayback: polite but it is built for this
    # Federal Court docket site: owner approved 3 s (bottom of the handoff's 3-5 s range) on
    # 2026-11-16; still single process, single-threaded
    "www.fct-cf.ca": 3.0,
}

#: Tier 3 hosts: never request, not even robots.txt (see docs/HANDOFF.md section 3).
BLOCKED_HOSTS: frozenset[str] = frozenset(
    {
        "calendly.com",
        "ontariocourtdates.ca",
        "canlii.org",
        "canlii.ca",
        "ontariocourts.on.ca",  # Ontario Courts Public Portal; distinct from ontariocourts.ca
    }
)

RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 3


class Tier3Error(RuntimeError):
    """Raised for any request to a Tier 3 host."""


class ContactRequiredError(RuntimeError):
    """Raised for Tier 2 (docket) requests while COURTDELAY_CONTACT is unset."""


class FetchError(RuntimeError):
    """Raised when a request fails after retries or returns a non-2xx status."""

    def __init__(self, url: str, status: int | None, detail: str = ""):
        self.url, self.status = url, status
        super().__init__(f"{status} {url} {detail}".strip())


def _host(url: str) -> str:
    return urlsplit(url).hostname or ""


def _host_blocked(host: str) -> bool:
    return any(host == b or host.endswith("." + b) for b in BLOCKED_HOSTS)


def user_agent() -> str:
    contact = os.environ.get(CONTACT_ENV, "").strip()
    if not contact:
        warnings.warn(
            f"{CONTACT_ENV} is unset; User-Agent will say so. Tier 2 requests are refused.",
            stacklevel=2,
        )
        contact = "contact not configured"
    return f"bench-time/{__version__} (court-delay research; {contact})"


_EXT = {
    "application/json": "json",
    "text/html": "html",
    "application/xhtml+xml": "html",
    "text/plain": "txt",
    "text/csv": "csv",
    "application/pdf": "pdf",
    "application/zip": "zip",
    "application/octet-stream": "bin",
    "application/x-parquet": "parquet",
    "application/vnd.apache.parquet": "parquet",
}


def _ext_for(content_type: str, url: str) -> str:
    ct = content_type.split(";")[0].strip().lower()
    tail = urlsplit(url).path.rsplit(".", 1)
    url_ext = (
        tail[1].lower() if len(tail) == 2 and 1 <= len(tail[1]) <= 7 and tail[1].isalnum() else None
    )
    if ct in _EXT and ct != "application/octet-stream":
        return _EXT[ct]
    if url_ext:
        return url_ext  # octet-stream or unknown type: trust the URL's extension
    return _EXT.get(ct, "bin")


@dataclass(frozen=True)
class Response:
    url: str
    final_url: str
    status: int
    content: bytes
    content_type: str
    path: Path
    fetched_at: str
    from_cache: bool

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.content)


class Client:
    """Single-threaded, caching, rate-limited HTTP client.

    ``clock``/``sleep`` are injectable so tests don't wait. ``transport`` lets tests use
    ``httpx.MockTransport``.
    """

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        default_delay: float = DEFAULT_DELAY,
        timeout: float = 60.0,
        manifest: Path | None = None,
        refresh_tier1: bool = False,
    ):
        #: re-request open-data (Tier 1) pages even when cached, replacing the cached copy;
        #: for pages that change in place. Docket sources have their own refresh.
        self.refresh_tier1 = refresh_tier1
        self._http = httpx.Client(
            transport=transport,
            headers={"User-Agent": user_agent()},
            timeout=timeout,
            follow_redirects=True,
            # re-check the host on every hop so a redirect cannot reach a Tier 3 site
            event_hooks={"request": [self._guard_request]},
        )
        self._clock, self._sleep = clock, sleep
        self._default_delay = default_delay
        self._last_request: dict[str, float] = {}
        self._manifest = manifest

    # -- public API ---------------------------------------------------------------------

    def get(
        self,
        url: str,
        *,
        source: str,
        tier: int = 1,
        params: dict | None = None,
        vintage: str = "",
        refresh: bool = False,
        accept=None,
        pinned=None,
        transient=None,
        attempts: int | None = None,
    ) -> Response:
        return self.request(
            "GET",
            url,
            source=source,
            tier=tier,
            params=params,
            vintage=vintage,
            refresh=refresh,
            accept=accept,
            pinned=pinned,
            transient=transient,
            attempts=attempts,
        )

    def post_json(
        self,
        url: str,
        body,
        *,
        source: str,
        tier: int = 1,
        vintage: str = "",
        refresh: bool = False,
        transient=None,
        attempts: int | None = None,
    ) -> Response:
        raw = json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
        return self.request(
            "POST",
            url,
            source=source,
            tier=tier,
            body=raw,
            headers={"Content-Type": "application/json"},
            vintage=vintage,
            refresh=refresh,
            transient=transient,
            attempts=attempts,
        )

    def request(
        self,
        method: str,
        url: str,
        *,
        source: str,
        tier: int = 1,
        params: dict | None = None,
        body: bytes | None = None,
        headers: dict | None = None,
        vintage: str = "",
        refresh: bool = False,
        accept=None,
        pinned=None,
        transient=None,
        attempts: int | None = None,
    ) -> Response:
        """``refresh=True`` re-requests a cached URL and replaces the stored copy. A good cached
        copy is never replaced by a worse one: a non-2xx answer, or a body that ``accept(bytes)``
        rejects (e.g. an empty result for a file known to exist), leaves the cache as it was and
        raises FetchError.

        ``transient(content, content_type)`` marks a 2xx body as a temporary failure (e.g. a
        site's "currently unavailable" page served with status 200). Such a body is never cached:
        it is logged to the manifest, retried like a 5xx up to ``attempts`` times, and then
        raises FetchError, leaving any earlier cached copy untouched.

        ``pinned(final_url)`` is for a page that never changes (an archived capture): it says
        whether the address the answer came from is the page that was asked for. A cached copy
        that passes is always served, also under ``refresh_tier1``. A cached copy that fails (the
        site had redirected to another page) is requested again, and an answer that fails never
        replaces a cached copy."""
        refresh = refresh or (self.refresh_tier1 and tier == 1)
        if params:
            url = str(httpx.URL(url, params=params))
        self._guard(url, tier)
        key = self._cache_key(method, url, body, vintage)
        raw = paths.raw_dir(source)
        meta_path = raw / f"{key}.meta.json"
        if pinned is not None and meta_path.exists():
            refresh = not pinned(json.loads(meta_path.read_text()).get("final_url", url))
        if not refresh and meta_path.exists():
            meta = json.loads(meta_path.read_text())
            data_path = raw / meta["file"]
            cached = (
                data_path.read_bytes()
                if 200 <= meta["status"] < 300 and data_path.exists()
                else None
            )
            if (
                cached is not None
                and transient is not None
                and transient(cached, meta.get("content_type", ""))
            ):
                cached = None  # an outage page cached before the check existed: fetch again
            if cached is not None:
                return Response(
                    url=url,
                    final_url=meta.get("final_url", url),
                    status=meta["status"],
                    content=cached,
                    content_type=meta.get("content_type", ""),
                    path=data_path,
                    fetched_at=meta["fetched_at"],
                    from_cache=True,
                )
        return self._fetch_and_store(
            method,
            url,
            body,
            headers,
            source,
            raw,
            key,
            meta_path,
            accept=accept,
            pinned=pinned,
            transient=transient,
            attempts=attempts,
        )

    def download(
        self,
        url: str,
        *,
        source: str,
        tier: int = 1,
        vintage: str = "",
        refresh: bool = False,
    ) -> Response:
        """Stream a large file to the cache without holding it in memory. Returns a Response
        whose ``content`` is empty; use ``.path``. Same cache/manifest/tier rules as ``get``."""
        self._guard(url, tier)
        key = self._cache_key("GET", url, None, vintage)
        raw = paths.raw_dir(source)
        meta_path = raw / f"{key}.meta.json"
        if not refresh and meta_path.exists():
            meta = json.loads(meta_path.read_text())
            data_path = raw / meta["file"]
            if 200 <= meta["status"] < 300 and data_path.exists():
                return Response(
                    url=url,
                    final_url=meta.get("final_url", url),
                    status=meta["status"],
                    content=b"",
                    content_type=meta.get("content_type", ""),
                    path=data_path,
                    fetched_at=meta["fetched_at"],
                    from_cache=True,
                )
        host = _host(url)
        self._throttle(host)
        fetched_at = datetime.now(UTC).isoformat(timespec="seconds")
        h = hashlib.sha256()
        tmp = raw / f"{key}.part"
        with self._http.stream("GET", url) as resp:
            ctype = resp.headers.get("content-type", "")
            fname = f"{key}.{_ext_for(ctype, url)}"
            n = 0
            with tmp.open("wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=1 << 20):
                    fh.write(chunk)
                    h.update(chunk)
                    n += len(chunk)
            status, final_url = resp.status_code, str(resp.url)
        data_path = raw / fname
        if tmp.exists():
            tmp.replace(data_path)
        sha = h.hexdigest()
        meta_path.write_text(
            json.dumps(
                {
                    "url": url,
                    "final_url": final_url,
                    "method": "GET",
                    "status": status,
                    "content_type": ctype,
                    "fetched_at": fetched_at,
                    "sha256": sha,
                    "bytes": n,
                    "file": fname,
                    "response_headers": {},
                },
                indent=1,
            )
        )
        self._log_manifest(url, "GET", source, fetched_at, status, sha, str(data_path), "")
        if not 200 <= status < 300:
            raise FetchError(url, status)
        log.info("downloaded %s (%.1f MB)", url, n / 1e6)
        return Response(
            url=url,
            final_url=final_url,
            status=status,
            content=b"",
            content_type=ctype,
            path=data_path,
            fetched_at=fetched_at,
            from_cache=False,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- internals ----------------------------------------------------------------------

    @staticmethod
    def _guard_request(request: httpx.Request) -> None:
        host = request.url.host or ""
        if _host_blocked(host):
            raise Tier3Error(f"redirect/request to Tier 3 host {host} refused")

    def _guard(self, url: str, tier: int) -> None:
        host = _host(url)
        if _host_blocked(host):
            raise Tier3Error(f"{host} is a Tier 3 source; no requests without explicit approval")
        if tier >= 2 and not os.environ.get(CONTACT_ENV, "").strip():
            raise ContactRequiredError(
                f"Tier {tier} request to {host} refused: {CONTACT_ENV} unset"
            )

    @staticmethod
    def _cache_key(method: str, url: str, body: bytes | None, vintage: str) -> str:
        h = hashlib.sha256()
        for part in (method.upper().encode(), url.encode(), body or b"", vintage.encode()):
            h.update(part)
            h.update(b"\x00")
        return h.hexdigest()[:24]

    def _throttle(self, host: str) -> None:
        delay = FAST_HOSTS.get(host, self._default_delay)
        last = self._last_request.get(host)
        if last is not None:
            wait = delay - (self._clock() - last)
            if wait > 0:
                self._sleep(wait)
        self._last_request[host] = self._clock()

    def _fetch_and_store(
        self,
        method: str,
        url: str,
        body: bytes | None,
        headers: dict | None,
        source: str,
        raw: Path,
        key: str,
        meta_path: Path,
        accept=None,
        pinned=None,
        transient=None,
        attempts: int | None = None,
    ) -> Response:
        attempts = attempts or MAX_ATTEMPTS  # read at call time so tests can lower it
        host = _host(url)
        had_good_copy = False
        if meta_path.exists():
            try:
                had_good_copy = 200 <= json.loads(meta_path.read_text())["status"] < 300
            except (ValueError, KeyError):
                had_good_copy = False
        last_exc: Exception | None = None
        for attempt in range(1, attempts + 1):
            self._throttle(host)
            fetched_at = datetime.now(UTC).isoformat(timespec="seconds")
            try:
                resp = self._http.request(method, url, content=body, headers=headers)
            except httpx.HTTPError as exc:
                last_exc = exc
                self._log_manifest(url, method, source, fetched_at, None, None, None, str(exc))
                log.warning("attempt %d/%d failed for %s: %s", attempt, attempts, url, exc)
                self._sleep(min(30.0, 5.0 * attempt))
                continue
            content = resp.content
            sha = hashlib.sha256(content).hexdigest()
            ctype = resp.headers.get("content-type", "")
            fname = f"{key}.{_ext_for(ctype, url)}"
            data_path = raw / fname
            ok = 200 <= resp.status_code < 300
            if ok and transient is not None and transient(content, ctype):
                # a 2xx outage page: never cache it, retry like a server error
                self._log_manifest(
                    url, method, source, fetched_at, resp.status_code, sha, None, "transient page"
                )
                if attempt < attempts:
                    wait = min(30.0 * attempt, 120.0)
                    log.warning(
                        "%s served a temporary-outage page (attempt %d/%d); retrying in %.0fs",
                        host,
                        attempt,
                        attempts,
                        wait,
                    )
                    self._sleep(wait)
                    continue
                raise FetchError(url, resp.status_code, f"outage page after {attempts} attempts")
            rejected = ok and accept is not None and not accept(content)
            if ok and pinned is not None and not pinned(str(resp.url)):
                rejected = True
            if had_good_copy and (not ok or rejected):
                # keep the earlier good copy; record the attempt and let the caller decide
                self._log_manifest(
                    url, method, source, fetched_at, resp.status_code, sha, None, "kept cached copy"
                )
                if resp.status_code in RETRY_STATUSES and attempt < attempts:
                    self._sleep(min(10.0 * attempt, 120.0))
                    continue
                raise FetchError(url, resp.status_code, "rejected; cached copy kept")
            data_path.write_bytes(content)
            meta = {
                "url": url,
                "final_url": str(resp.url),
                "method": method,
                "status": resp.status_code,
                "content_type": ctype,
                "fetched_at": fetched_at,
                "sha256": sha,
                "bytes": len(content),
                "file": fname,
                "response_headers": {
                    k: v
                    for k, v in resp.headers.items()
                    if k.lower() in {"last-modified", "etag", "content-type", "retry-after"}
                },
            }
            meta_path.write_text(json.dumps(meta, indent=1))
            self._log_manifest(
                url, method, source, fetched_at, resp.status_code, sha, str(data_path), ""
            )
            if resp.status_code in RETRY_STATUSES and attempt < attempts:
                ra = resp.headers.get("retry-after")
                wait = float(ra) if ra and ra.isdigit() else 10.0 * attempt
                log.warning("%s from %s; retrying in %.0fs", resp.status_code, host, wait)
                self._sleep(min(wait, 120.0))
                continue
            if not 200 <= resp.status_code < 300:
                raise FetchError(url, resp.status_code)
            return Response(
                url=url,
                final_url=str(resp.url),
                status=resp.status_code,
                content=content,
                content_type=ctype,
                path=data_path,
                fetched_at=fetched_at,
                from_cache=False,
            )
        raise FetchError(url, None, f"after {attempts} attempts: {last_exc}")

    def _log_manifest(
        self,
        url: str,
        method: str,
        source: str,
        fetched_at: str,
        status: int | None,
        sha256: str | None,
        path: str | None,
        error: str,
    ) -> None:
        row = {
            "url": url,
            "method": method,
            "source": source,
            "fetched_at": fetched_at,
            "status": status,
            "sha256": sha256,
            "path": path,
            "error": error or None,
        }
        mp = self._manifest or paths.manifest_path()
        with mp.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def cached_content(url: str, *, source: str, params: dict | None = None) -> bytes | None:
    """The cached body of a good (2xx) GET answer, or None. Makes no request."""
    if params:
        url = str(httpx.URL(url, params=params))
    raw = paths.raw_dir(source)
    meta_path = raw / f"{Client._cache_key('GET', url, None, '')}.meta.json"
    if not meta_path.exists():
        return None
    meta = json.loads(meta_path.read_text())
    path = raw / meta["file"]
    return path.read_bytes() if 200 <= meta["status"] < 300 and path.exists() else None


def robots_txt(client: Client, url: str, *, source: str = "robots") -> str | None:
    """Fetch and cache a host's robots.txt (None if 4xx). Goes through the tier guard."""
    parts = urlsplit(url)
    robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
    try:
        return client.get(robots_url, source=source).text
    except FetchError as exc:
        if exc.status and 400 <= exc.status < 500:
            return None
        raise


def robots_allows(robots: str | None, url: str, agent: str = "bench-time") -> bool:
    """Check a URL against robots.txt text using the stdlib parser (our UA, then *)."""
    if robots is None:
        return True
    from urllib import robotparser

    rp = robotparser.RobotFileParser()
    rp.parse(robots.splitlines())
    return rp.can_fetch(agent, url)
