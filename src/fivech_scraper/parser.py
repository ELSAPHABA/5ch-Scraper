"""BeautifulSoup HTML parsers and URL helpers for 5ch."""

from __future__ import annotations

import copy
import re
from datetime import datetime
from urllib.parse import urlencode, urljoin

from bs4 import BeautifulSoup

from .models import PostItem, SearchCandidate, ThreadKey, ThreadRecord

THREAD_URL_RE = re.compile(
    r"^https?://([a-z0-9-]+)\.5ch\.io/test/read\.cgi/([a-zA-Z0-9_-]+)/(\d+)"
)
INT_RE = re.compile(r"\d+")
REPLY_RANGE_RE = re.compile(r"(\d+)(?:-(\d+))?")

try:
    import lxml  # noqa: F401
    _BS_PARSER = "lxml"
except ImportError:
    _BS_PARSER = "html.parser"


class ParseError(Exception):
    """Raised when required 5ch DOM elements are missing."""


def _soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, _BS_PARSER)


def parse_thread_url(url: str) -> ThreadKey:
    match = THREAD_URL_RE.match(url.strip())
    if not match:
        raise ValueError(f"Invalid 5ch thread URL: {url}")
    return ThreadKey(server=match.group(1), board=match.group(2), thread_id=match.group(3))


def build_thread_url(
    key: ThreadKey,
    thread_range: str = "all",
    after_post: int | None = None,
) -> str:
    base = f"https://{key.server}.5ch.io/test/read.cgi/{key.board}/{key.thread_id}/"
    if after_post is not None and after_post >= 1:
        return f"{base}{after_post}-n"
    if thread_range == "l50":
        return f"{base}l50"
    return base


def build_search_url(keyword: str, page: int = 1) -> str:
    params: dict[str, str | int] = {"word": keyword.strip()[:200]}
    if page > 1:
        params["page"] = page
    return f"https://5ch.io/test/read.cgi/search?{urlencode(params)}"


def build_board_url(server: str, board: str) -> str:
    return f"https://{server}.5ch.io/{board}/"


def build_speed_url(scope: str = "all") -> str:
    return f"https://5ch.io/?{urlencode({'sort': 'speed', 'scope': scope})}"


def _extract_int(text: str | None) -> int | None:
    if not text:
        return None
    m = INT_RE.search(text.replace(",", ""))
    return int(m.group(0)) if m else None


def _parse_iso_datetime(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        # Python 3.10 fromisoformat requires 3 or 6 fractional digits (5ch uses 2, e.g. .89+09:00)
        normalized = re.sub(r"\.(\d{1,5})(?=[+-]|Z|$)", lambda m: "." + m.group(1).ljust(6, "0"), value)
        try:
            return datetime.fromisoformat(normalized)
        except ValueError:
            return None
    if not text:
        return None
    m = INT_RE.search(text.replace(",", ""))
    return int(m.group(0)) if m else None


def is_unavailable_html(html: str) -> bool:
    lower = html[:4096].lower()
    markers = (
        "そのような板はありません",
        "スレッドが見つかりません",
        "該当スレッドは存在しません",
        "過去ログ倉庫",
    )
    return any(marker in html for marker in markers) or "<title>404" in lower


def parse_search_page(
    html: str,
    base_url: str = "https://5ch.io",
) -> tuple[list[SearchCandidate], bool, str | None]:
    """Parse 5ch search page. Returns (candidates, has_next, status_error)."""
    soup = _soup(html)
    status_el = soup.select_one('main p[role="status"]')
    if status_el:
        status_text = status_el.get_text(" ", strip=True)
        if "検索できませんでした" in status_text:
            return [], False, status_text

    candidates: list[SearchCandidate] = []
    for li in soup.select("ol#discovery-threads > li"):
        classes = li.get("class") or []
        if "discovery-ad" in classes:
            continue
        title_a = li.select_one("a.discovery-title")
        if not title_a or not title_a.get("href"):
            continue
        href = urljoin(base_url, str(title_a["href"]))
        try:
            key = parse_thread_url(href)
        except ValueError:
            continue

        pos_el = li.select_one(".discovery-position")
        meta_a = li.select_one(".discovery-meta > a")
        spans = li.select(".discovery-meta > span")

        res_count = _extract_int(spans[0].get_text(strip=True)) if len(spans) >= 1 else None
        ikioi = _extract_int(spans[1].get_text(strip=True)) if len(spans) >= 2 else None

        candidates.append(
            SearchCandidate(
                position=_extract_int(pos_el.get_text(strip=True)) if pos_el else None,
                title=title_a.get_text(" ", strip=True),
                thread_url=href,
                thread_key=key,
                board_name=meta_a.get_text(" ", strip=True) if meta_a else None,
                board_url=urljoin(base_url, str(meta_a["href"])) if meta_a and meta_a.get("href") else None,
                res_count=res_count,
                ikioi=ikioi,
            )
        )

    has_next = soup.select_one('nav.search-pages a[rel="next"]') is not None
    return candidates, has_next, None


def parse_board_or_speed_page(html: str, base_url: str) -> list[SearchCandidate]:
    """Extract thread candidates from board index or 5ch speed page."""
    soup = _soup(html)
    seen: set[str] = set()
    candidates: list[SearchCandidate] = []

    for a in soup.select('a[href*="/test/read.cgi/"]'):
        href = urljoin(base_url, str(a.get("href", "")))
        if "/search" in href:
            continue
        try:
            key = parse_thread_url(href)
        except ValueError:
            continue
        if key.key_str in seen:
            continue
        title = a.get_text(" ", strip=True)
        if not title:
            continue
        seen.add(key.key_str)
        candidates.append(
            SearchCandidate(
                position=len(candidates) + 1,
                title=title,
                thread_url=href,
                thread_key=key,
            )
        )
    return candidates


def _parse_reply_ids(content_el) -> list[int]:
    ids: list[int] = []
    seen: set[int] = set()
    for a in content_el.select("a.reply_link"):
        text = a.get_text(strip=True)
        m = REPLY_RANGE_RE.search(text)
        if not m:
            continue
        start = int(m.group(1))
        end = int(m.group(2)) if m.group(2) else start
        # Guard against malformed giant ranges like >>1-999999
        for num in range(start, min(end, start + 50) + 1):
            if num not in seen:
                seen.add(num)
                ids.append(num)
    return ids


def _parse_external_urls(content_el, base_url: str) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    for a in content_el.select("a[href]:not(.reply_link)"):
        href = str(a.get("href", "")).strip()
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue
        resolved = urljoin(base_url, href)
        if resolved not in seen:
            seen.add(resolved)
            urls.append(resolved)
    return urls


def _extract_body_text(content_el) -> str:
    clone = copy.copy(content_el)
    for br in clone.find_all("br"):
        br.replace_with("\n")
    lines = [line.strip() for line in clone.get_text().splitlines()]
    return "\n".join(line for line in lines if line)


def parse_thread_page(html: str, url: str) -> ThreadRecord:
    """Parse a 5ch read.cgi thread page into a ThreadRecord."""
    key = parse_thread_url(url)
    soup = _soup(html)
    container = soup.select_one("#threadcontent")
    if container is None:
        raise ParseError(f"Missing #threadcontent in {url}")

    title_el = container.select_one("h1#threadtitle")
    title = title_el.get_text(" ", strip=True) if title_el else ""
    if not title and soup.title and soup.title.string:
        title = soup.title.string.strip()
    if not title:
        raise ParseError(f"Missing thread title in {url}")

    board_link = container.select_one(f'#boardname a[href$="/{key.board}"]')
    board_name = board_link.get_text(" ", strip=True) if board_link else None

    posts: list[PostItem] = []
    for post_el in container.select("div.clear.post, div.post"):
        post_num = _extract_int(post_el.get("data-id"))
        if post_num is None:
            postid_btn = post_el.select_one("button.postid")
            post_num = _extract_int(postid_btn.get_text(strip=True)) if postid_btn else None
        if post_num is None:
            continue

        user_el = post_el.select_one(".postusername")
        author_raw = None
        author_name = None
        mail = None
        if user_el:
            meta_name = user_el.select_one('meta[itemprop="name"]')
            if meta_name and meta_name.get("content"):
                author_raw = str(meta_name["content"]).strip()
            else:
                author_raw = user_el.get_text(" ", strip=True) or None
            b_el = user_el.select_one("b")
            author_name = b_el.get_text(" ", strip=True) if b_el else None
            mail_el = user_el.select_one('a[href^="mailto:"]')
            if mail_el and mail_el.get("href"):
                mail = str(mail_el["href"]).removeprefix("mailto:").strip() or None

        uid_raw = post_el.get("data-userid")
        uid_btn = post_el.select_one("button.uid")
        user_post_count = None
        if uid_btn:
            cnt_el = uid_btn.select_one(".uid-count")
            if cnt_el:
                user_post_count = _extract_int(cnt_el.get_text(strip=True))
            if not uid_raw:
                # Exclude .uid-count text when reading button.uid
                btn_copy = copy.copy(uid_btn)
                for span in btn_copy.select(".uid-count"):
                    span.decompose()
                uid_raw = btn_copy.get_text(" ", strip=True)
        user_id = str(uid_raw).removeprefix("ID:").strip() if uid_raw else None
        if user_id == "":
            user_id = None

        time_el = post_el.select_one("time.date")
        created_at = None
        created_at_raw = None
        if time_el:
            created_at_raw = time_el.get_text(" ", strip=True) or None
            dt_attr = time_el.get("datetime")
            if dt_attr:
                created_at = _parse_iso_datetime(str(dt_attr))

        content_el = post_el.select_one(".post-content")
        if content_el is None:
            continue

        posts.append(
            PostItem(
                post_number=post_num,
                author_name=author_name,
                author_raw=author_raw,
                mail=mail,
                user_id=user_id,
                user_post_count=user_post_count,
                created_at=created_at,
                created_at_raw=created_at_raw,
                body_text=_extract_body_text(content_el),
                body_html=content_el.decode_contents().strip(),
                reply_to_ids=_parse_reply_ids(content_el),
                external_urls=_parse_external_urls(content_el, url),
            )
        )

    return ThreadRecord(
        server=key.server,
        board=key.board,
        board_name=board_name,
        thread_id=key.thread_id,
        title=title,
        canonical_url=build_thread_url(key, thread_range="all"),
        res_count=posts[-1].post_number if posts else None,
        posts=posts,
    )
