import json

import httpx
import pytest

from courtdelay.common import http


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTDELAY_DATA_DIR", str(tmp_path))
    monkeypatch.delenv(http.CONTACT_ENV, raising=False)
    return tmp_path


class FakeClock:
    def __init__(self):
        self.t = 1000.0
        self.slept: list[float] = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def make_client(handler, clock):
    with pytest.warns(UserWarning):  # contact unset in tests
        return http.Client(
            transport=httpx.MockTransport(handler), clock=clock.now, sleep=clock.sleep
        )


def test_user_agent_uses_env(monkeypatch):
    monkeypatch.setenv(http.CONTACT_ENV, "someone@example.org")
    assert http.user_agent() == "bench-time/0.1.0 (court-delay research; someone@example.org)"
    monkeypatch.delenv(http.CONTACT_ENV)
    with pytest.warns(UserWarning):
        assert "contact not configured" in http.user_agent()


def test_cache_and_manifest(env):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, json={"ok": 1}, headers={"content-type": "application/json"})

    c = make_client(handler, FakeClock())
    r1 = c.get("https://example.gc.ca/a", source="s_test")
    r2 = c.get("https://example.gc.ca/a", source="s_test")
    assert r1.json() == {"ok": 1} and not r1.from_cache
    assert r2.from_cache and r2.content == r1.content
    assert len(calls) == 1, "second call must come from disk cache"
    assert r1.path.suffix == ".json" and r1.path.parent.name == "s_test"
    rows = [json.loads(line) for line in (env / "manifest.jsonl").read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["status"] == 200 and len(rows[0]["sha256"]) == 64
    # a new vintage stores a new file rather than overwriting
    r3 = c.get("https://example.gc.ca/a", source="s_test", vintage="2026-12")
    assert not r3.from_cache and r3.path != r1.path and len(calls) == 2


def test_post_cache_key_includes_body(env):
    def handler(request):
        return httpx.Response(200, json={"echo": json.loads(request.content)})

    c = make_client(handler, FakeClock())
    a = c.post_json("https://example.gc.ca/api", [{"productId": 1}], source="s_test")
    b = c.post_json("https://example.gc.ca/api", [{"productId": 2}], source="s_test")
    assert a.json() != b.json() and not b.from_cache


def test_errors_not_served_from_cache(env):
    status = [503, 503, 503, 200]

    def handler(request):
        return httpx.Response(status.pop(0), text="x")

    c = make_client(handler, FakeClock())
    with pytest.raises(http.FetchError):
        c.get("https://example.gc.ca/b", source="s_test")  # 3 attempts, all 503
    r = c.get("https://example.gc.ca/b", source="s_test")  # retried, not served from cache
    assert r.status == 200 and not r.from_cache
    rows = (env / "manifest.jsonl").read_text().splitlines()
    assert len(rows) == 4, "every network attempt is logged"


def test_rate_limit_per_host(env):
    def handler(request):
        return httpx.Response(200, text="ok")

    clock = FakeClock()
    c = make_client(handler, clock)
    c.get("https://court.example.ca/1", source="s_test")
    c.get("https://court.example.ca/2", source="s_test")
    assert clock.slept == [pytest.approx(4.0)], "default 4 s between requests to a court host"
    c.get("https://www150.statcan.gc.ca/x", source="s_test")  # other host: no wait
    c.get("https://www150.statcan.gc.ca/y", source="s_test")
    assert clock.slept[-1] == pytest.approx(2.0), "StatCan allowlisted at 2 s (robots Crawl-delay)"


def test_tier_guards(env, monkeypatch):
    c = make_client(lambda r: httpx.Response(200), FakeClock())
    with pytest.raises(http.Tier3Error):
        c.get("https://www.canlii.org/robots.txt", source="s_test")
    with pytest.raises(http.Tier3Error):
        c.get("https://calendly.com/toronto-region", source="s_test")
    with pytest.raises(http.ContactRequiredError):
        c.get("https://www.fct-cf.gc.ca/en/court-files", source="s10", tier=2)
    monkeypatch.setenv(http.CONTACT_ENV, "x@example.org")
    c.get("https://www.fct-cf.gc.ca/en/court-files", source="s10", tier=2)  # now allowed


def test_robots_allows():
    txt = "User-agent: *\nDisallow: /private/\n"
    assert http.robots_allows(txt, "https://x.ca/public/a")
    assert not http.robots_allows(txt, "https://x.ca/private/a")
    assert http.robots_allows(None, "https://x.ca/anything")


def test_download_streams_to_cache(env):
    payload = b"x" * (3 << 20)

    def handler(request):
        return httpx.Response(
            200, content=payload, headers={"content-type": "application/x-parquet"}
        )

    c = make_client(handler, FakeClock())
    r = c.download(
        "https://huggingface.co/datasets/x/y/resolve/main/SCC/train.parquet", source="s3"
    )
    assert (
        r.content == b"" and r.path.suffix == ".parquet" and r.path.stat().st_size == len(payload)
    )
    r2 = c.download(
        "https://huggingface.co/datasets/x/y/resolve/main/SCC/train.parquet", source="s3"
    )
    assert r2.from_cache and r2.path == r.path
    rows = [json.loads(line) for line in (env / "manifest.jsonl").read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["sha256"] == __import__("hashlib").sha256(payload).hexdigest()


def test_ext_prefers_url_extension_for_octet_stream():
    assert http._ext_for("application/octet-stream", "https://h/x/train.parquet") == "parquet"
    assert http._ext_for("application/json", "https://h/api/getFoo") == "json"
    assert http._ext_for("text/html; charset=utf-8", "https://h/page.aspx") == "html"
    assert http._ext_for("", "https://h/report.pdf") == "pdf"
    assert http._ext_for("application/octet-stream", "https://h/blob") == "bin"


def test_redirect_to_tier3_host_is_refused(env):
    def handler(request):
        if request.url.host == "ok.example.ca":
            return httpx.Response(302, headers={"location": "https://www.canlii.org/en/"})
        return httpx.Response(200, text="should never be reached")

    c = make_client(handler, FakeClock())
    with pytest.raises(http.Tier3Error):
        c.get("https://ok.example.ca/start", source="s_test")


def test_refresh_never_replaces_a_good_copy_with_a_bad_one(env):
    answers = [
        httpx.Response(200, json={"data": [1]}, headers={"content-type": "application/json"}),
        httpx.Response(503, text="busy"),
        httpx.Response(200, json={"data": []}, headers={"content-type": "application/json"}),
        httpx.Response(200, json={"data": [1, 2]}, headers={"content-type": "application/json"}),
    ]

    def handler(request):
        return answers.pop(0)

    def has_rows(content):
        return bool(json.loads(content)["data"])

    c = make_client(handler, FakeClock())
    url = "https://example.gc.ca/file"
    assert c.get(url, source="s_test").json() == {"data": [1]}
    http.MAX_ATTEMPTS, old = 1, http.MAX_ATTEMPTS
    try:
        with pytest.raises(http.FetchError):  # server error: cached copy kept
            c.get(url, source="s_test", refresh=True)
        with pytest.raises(http.FetchError):  # empty answer rejected: cached copy kept
            c.get(url, source="s_test", refresh=True, accept=has_rows)
    finally:
        http.MAX_ATTEMPTS = old
    assert c.get(url, source="s_test").json() == {"data": [1]}
    # a good new answer replaces it
    assert c.get(url, source="s_test", refresh=True, accept=has_rows).json() == {"data": [1, 2]}
    assert c.get(url, source="s_test").json() == {"data": [1, 2]}


def test_refresh_tier1_rerequests_open_data_but_keeps_a_good_copy_on_failure(env):
    answers = [httpx.Response(200, text="first"), httpx.Response(200, text="second")]

    def handler(request):  # after the two good answers the site is down (retries included)
        return answers.pop(0) if answers else httpx.Response(503, text="busy")

    c = make_client(handler, FakeClock())
    url = "https://example.gc.ca/page"
    assert c.get(url, source="s_test").text == "first"
    assert c.get(url, source="s_test").text == "first"  # served from cache, no request
    c.refresh_tier1 = True
    assert c.get(url, source="s_test").text == "second"
    try:
        c.get(url, source="s_test")
        raise AssertionError("a failed refresh must raise")
    except http.FetchError:
        pass
    c.refresh_tier1 = False
    assert c.get(url, source="s_test").text == "second" and not answers


OUTAGE = b"<!DOCTYPE html><title>We're sorry! The website is currently unavailable</title>"


def _not_zip(content, ctype):
    return not content.startswith(b"PK")


def test_transient_page_is_retried_and_never_cached(env):
    replies = [OUTAGE, OUTAGE, b"PK\x03\x04real zip"]

    def handler(request):
        return httpx.Response(200, content=replies.pop(0), headers={"content-type": "x"})

    clock = FakeClock()
    c = make_client(handler, clock)
    r = c.get("https://example.gc.ca/t.zip", source="s_test", transient=_not_zip, attempts=5)
    assert r.content.startswith(b"PK") and not r.from_cache
    assert [s for s in clock.slept if s >= 30] == [30.0, 60.0], "backs off between outage pages"
    files = sorted(p.name for p in (env / "raw" / "s_test").iterdir())
    assert not any(f.endswith(".html") for f in files)
    rows = [json.loads(line) for line in (env / "manifest.jsonl").read_text().splitlines()]
    assert [row["error"] for row in rows] == ["transient page", "transient page", None]
    assert rows[0]["path"] is None, "outage pages are logged but not stored"


def test_persistent_transient_page_raises_and_keeps_good_copy(env):
    replies = [b"PK\x03\x04good", OUTAGE, OUTAGE]

    def handler(request):
        return httpx.Response(200, content=replies.pop(0), headers={"content-type": "x"})

    c = make_client(handler, FakeClock())
    good = c.get("https://example.gc.ca/t.zip", source="s_test", transient=_not_zip)
    with pytest.raises(http.FetchError, match="outage page"):
        c.get(
            "https://example.gc.ca/t.zip",
            source="s_test",
            transient=_not_zip,
            attempts=2,
            refresh=True,
        )
    again = c.get("https://example.gc.ca/t.zip", source="s_test", transient=_not_zip)
    assert again.from_cache and again.content == good.content


def test_cached_outage_page_is_fetched_again(env):
    replies = [OUTAGE, b"PK\x03\x04good"]

    def handler(request):
        return httpx.Response(200, content=replies.pop(0), headers={"content-type": "x"})

    c = make_client(handler, FakeClock())
    first = c.get("https://example.gc.ca/t.zip", source="s_test")  # cached without a check
    assert first.content == OUTAGE
    second = c.get("https://example.gc.ca/t.zip", source="s_test", transient=_not_zip)
    assert second.content.startswith(b"PK") and not second.from_cache


def test_pinned_page_is_kept_when_the_site_redirects_to_another(env):
    base = "https://example.gc.ca/web"
    asked, redirect = [], False

    def handler(request):
        asked.append(request.url.path)
        if redirect and request.url.path == "/web/1":
            return httpx.Response(302, headers={"location": f"{base}/2"})
        return httpx.Response(200, text=f"page {request.url.path[-1]}")

    def is_page_1(final_url):
        return final_url.endswith("/1")

    c = make_client(handler, FakeClock())
    c.refresh_tier1 = True
    redirect = True
    # nothing held yet: the neighbour is stored, and asked for again next time
    assert c.get(f"{base}/1", source="s_test", pinned=is_page_1).text == "page 2"
    # still redirected: refused, the held copy stays
    with pytest.raises(http.FetchError, match="cached copy kept"):
        c.get(f"{base}/1", source="s_test", pinned=is_page_1)
    # the right page is back and replaces the neighbour
    redirect = False
    assert c.get(f"{base}/1", source="s_test", pinned=is_page_1).text == "page 1"
    # from now on it is served from the cache, also under refresh_tier1
    n, redirect = len(asked), True
    r = c.get(f"{base}/1", source="s_test", pinned=is_page_1)
    assert r.text == "page 1" and r.from_cache and len(asked) == n
