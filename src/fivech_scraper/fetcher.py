"""HTTP fetcher using httpx by default with Scrapling StealthyFetcher fallback."""

from __future__ import annotations

import random
import time
from typing import Any

import httpx

from .parser import is_unavailable_html

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
}

TRANSIENT_STATUS_CODES = {500, 502, 503, 504, 520}
BLOCKED_STATUS_CODES = {403, 429}


class FetchError(Exception):
    """Base error for fetching failures."""


class NetworkError(FetchError):
    def __init__(self, url: str) -> None:
        self.url = url
        super().__init__("Network_error")


class UnavailableError(FetchError):
    """Target thread or board does not exist (404/410 or deleted)."""


class BlockedError(FetchError):
    """Blocked even after fallback."""


class CaptchaDetectedError(BlockedError):
    """Interactive CAPTCHA detected; do not attempt automated bypass."""


def is_cloudflare_challenge(html: str, status_code: int = 200) -> bool:
    head = html[:8192]
    if status_code in BLOCKED_STATUS_CODES:
        return True
    markers = (
        "Just a moment...",
        "Attention Required! | Cloudflare",
        "cf-turnstile",
        "challenge-platform",
        'id="cf-wrapper"',
    )
    return any(m in head for m in markers)


def is_captcha_gate(html: str) -> bool:
    head = html[:8192]
    return any(m in head for m in ("g-recaptcha", "h-captcha", "cf-turnstile"))


class FiveChFetcher:
    """Synchronous fetcher: httpx first, Scrapling StealthyFetcher only when blocked."""

    def __init__(
        self,
        *,
        proxy_url: str | None = None,
        request_delay: float = 1.5,
        timeout_seconds: float = 30.0,
        max_retries: int = 3,
        use_scrapling_fallback: bool = True,
        client: httpx.Client | None = None,
    ) -> None:
        self.proxy_url = proxy_url or None
        self.request_delay = request_delay
        self.max_retries = max_retries
        self.use_scrapling_fallback = use_scrapling_fallback
        self._owns_client = client is None
        self.client = client or httpx.Client(
            headers=DEFAULT_HEADERS,
            timeout=timeout_seconds,
            follow_redirects=True,
            proxy=self.proxy_url,
        )
        self._last_request_ts = 0.0

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def __enter__(self) -> FiveChFetcher:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _wait_rate_limit(self) -> None:
        if self.request_delay <= 0 or self._last_request_ts == 0.0:
            self._last_request_ts = time.monotonic()
            return
        elapsed = time.monotonic() - self._last_request_ts
        target = self.request_delay + random.uniform(0.1, 0.5)
        if elapsed < target:
            time.sleep(target - elapsed)
        self._last_request_ts = time.monotonic()

    def _decode_response(self, resp: httpx.Response) -> str:
        # 5ch search/read.cgi are UTF-8; fall back to apparent_encoding if charset differs
        if resp.encoding and resp.encoding.lower() != "iso-8859-1":
            return resp.text
        return resp.content.decode("utf-8", errors="replace")

    def _fetch_with_scrapling(self, url: str) -> str:
        from scrapling.fetchers import StealthyFetcher

        kwargs: dict[str, Any] = {
            "headless": True,
            "solve_cloudflare": True,
            "timeout": 30000,
        }
        if self.proxy_url:
            kwargs["proxy"] = self.proxy_url

        response = StealthyFetcher.fetch(url, **kwargs)
        html = response.text if hasattr(response, "text") and response.text else ""
        if not html and getattr(response, "body", None):
            html = response.body.decode("utf-8", errors="replace")

        if is_captcha_gate(html):
            raise CaptchaDetectedError(f"CAPTCHA gate encountered at {url}")
        if getattr(response, "status", 200) in BLOCKED_STATUS_CODES or is_cloudflare_challenge(
            html, getattr(response, "status", 200)
        ):
            raise BlockedError(f"Blocked after Scrapling fallback: {url}")

        # Sync Scrapling cookies back to httpx session when available
        cookies = getattr(response, "cookies", None)
        if isinstance(cookies, dict):
            for k, v in cookies.items():
                self.client.cookies.set(str(k), str(v))
        return html

    def fetch_html(self, url: str) -> str:
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self._wait_rate_limit()
            try:
                resp = self.client.get(url)
            except httpx.TransportError as exc:
                if attempt < self.max_retries:
                    time.sleep(2**attempt)
                    continue
                raise NetworkError(url) from exc

            if resp.status_code in (404, 410):
                raise UnavailableError(f"HTTP {resp.status_code} for {url}")

            html = self._decode_response(resp)
            if is_unavailable_html(html):
                raise UnavailableError(f"Unavailable page content for {url}")

            if is_captcha_gate(html):
                raise CaptchaDetectedError(f"CAPTCHA gate encountered at {url}")

            if is_cloudflare_challenge(html, resp.status_code):
                if not self.use_scrapling_fallback:
                    raise BlockedError(f"Blocked (HTTP {resp.status_code}) at {url}")
                return self._fetch_with_scrapling(url)

            if resp.status_code in TRANSIENT_STATUS_CODES:
                last_exc = FetchError(f"HTTP {resp.status_code} for {url}")
                if attempt + 1 < self.max_retries:
                    time.sleep(2**attempt)
                    continue
                raise last_exc

            if resp.status_code >= 400:
                raise FetchError(f"HTTP {resp.status_code} for {url}")

            return html

        raise FetchError(f"Failed to fetch {url}: {last_exc}")
