from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fivech_scraper.api import run_job
from fivech_scraper.fetcher import BlockedError, FiveChFetcher, UnavailableError
from fivech_scraper.models import JobConfig


@pytest.mark.parametrize("source", ["search", "direct-thread"])
def test_network_failure_report(source, tmp_path, monkeypatch):
    delays = []
    monkeypatch.setattr("time.sleep", delays.append)
    requests = []

    def handler(request):
        requests.append(request)
        raise httpx.ConnectError("offline")

    args = {"keyword": "test"} if source == "search" else {
        "urls": ["https://krsw.5ch.io/test/read.cgi/gamesm/1797219921/"]
    }
    config = JobConfig(source=source, output_dir=str(tmp_path), **args)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        report = run_job(config, fetcher=FiveChFetcher(request_delay=0, client=client))
    assert len(requests) == 4
    assert delays == [1, 2, 4]
    assert report.status == "Network_error"
    assert report.failure_count == 1
    failure = json.loads(Path(report.failures_path).read_text(encoding="utf-8"))
    assert failure["reason"] == "Network_error"
    assert failure["url"] == str(requests[-1].url)


def test_last_network_retry_recovers(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    attempts = 0

    def handler(request):
        nonlocal attempts
        attempts += 1
        if attempts <= 3:
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(200, text="ok")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert FiveChFetcher(request_delay=0, client=client).fetch_html("https://5ch.io/") == "ok"


def test_httpx_normal_path_without_scrapling(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html><body>ok</body></html>")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    fetcher = FiveChFetcher(request_delay=0, client=client)

    called = False

    def fail_scrapling(_: str) -> str:
        nonlocal called
        called = True
        return ""

    monkeypatch.setattr(fetcher, "_fetch_with_scrapling", fail_scrapling)
    assert "ok" in fetcher.fetch_html("https://5ch.io/test/read.cgi/search?word=test")
    assert called is False


def test_scrapling_fallback_on_403(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="<html><title>Just a moment...</title></html>")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    fetcher = FiveChFetcher(request_delay=0, client=client)

    class FakeStealthy:
        @staticmethod
        def fetch(url: str, **kwargs):
            return SimpleNamespace(
                status=200,
                text="<html><div id='threadcontent'>recovered</div></html>",
                cookies={"cf_clearance": "abc123"},
            )

    import scrapling.fetchers

    monkeypatch.setattr(scrapling.fetchers, "StealthyFetcher", FakeStealthy)
    html = fetcher.fetch_html("https://krsw.5ch.io/test/read.cgi/gamesm/1797219921/")
    assert "recovered" in html
    assert client.cookies.get("cf_clearance") == "abc123"


def test_520_retries_and_recovers() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 2:
            return httpx.Response(520, text="Web server is returning an unknown error")
        return httpx.Response(200, text="<html>ok</html>")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    fetcher = FiveChFetcher(request_delay=0, max_retries=3, client=client)
    assert fetcher.fetch_html("https://nova.5ch.io/test/read.cgi/livegalileo/123/") == "<html>ok</html>"
    assert attempts == 2


def test_404_raises_unavailable() -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(404, text="not found")))
    fetcher = FiveChFetcher(request_delay=0, client=client)
    with pytest.raises(UnavailableError):
        fetcher.fetch_html("https://krsw.5ch.io/test/read.cgi/gamesm/9999999999/")


def test_403_raises_blocked_when_fallback_disabled() -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(403, text="forbidden")))
    fetcher = FiveChFetcher(request_delay=0, use_scrapling_fallback=False, client=client)
    with pytest.raises(BlockedError):
        fetcher.fetch_html("https://krsw.5ch.io/test/read.cgi/gamesm/9999999999/")
