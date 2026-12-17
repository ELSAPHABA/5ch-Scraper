from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fivech_scraper.parser import (
    ParseError,
    build_search_url,
    build_thread_url,
    parse_search_page,
    parse_thread_page,
    parse_thread_url,
)

SEARCH_HTML = """
<html><body>
<div id="maincontent" class="discovery-layout">
  <main id="threadcontent" class="discovery-index search-index">
    <h1>スレタイ検索</h1>
    <ol id="discovery-threads">
      <li>
        <span class="discovery-position">1</span>
        <div>
          <a class="discovery-title" href="https://krsw.5ch.io/test/read.cgi/gamesm/1797219921/l50">【プリコネ】プリンセスコネクト! Re:Dive Part3793</a>
          <div class="discovery-meta">
            <a href="https://krsw.5ch.io/gamesm">スマホゲーム</a>
            <span>レス 28</span>
            <span>勢い 66281</span>
          </div>
        </div>
      </li>
      <li id="search-inline-ad" class="discovery-ad board-ad">
        <div class="board-note">広告</div>
      </li>
    </ol>
    <nav class="search-pages" aria-label="検索結果のページ">
      <span>1ページ</span>
      <a rel="next" href="/test/read.cgi/search?word=%E3%83%97%E3%83%AA%E3%82%B3%E3%83%8D&amp;page=2">次へ</a>
    </nav>
  </main>
</div>
</body></html>
"""

SEARCH_ERROR_HTML = """
<html><body><main><p role="status">検索できませんでした。時間をおいて再度お試しください。</p></main></body></html>
"""

THREAD_HTML = """
<html><body>
<div id="maincontent">
  <div id="threadcontent" class="thread">
    <div id="boardname">
      <a href="/gamesm">スマホゲーム</a>
    </div>
    <h1 id="threadtitle" itemprop="headline">【プリコネ】プリンセスコネクト! Re:Dive Part3793</h1>
    <div id="thread-top-ad" class="board-ad">広告</div>
    <div id="1" data-userid="ID:UkxaUYqKp" data-id="1" class="clear post">
      <div class="post-header">
        <button type="button" class="postid">1</button>
        <span class="postusername" itemprop="author">
          <meta itemprop="name" content="名無しですよ、名無し！(SB-iPhone)">
          <b>名無しですよ、名無し！</b>
        </span>
        <span class="post-meta">
          <time class="date" itemprop="datePublished" datetime="2026-12-14T12:45:21.89+09:00">2026/12/14(月) 12:45:21.89</time>
          <button type="button" class="uid">ID:UkxaUYqKp<span class="uid-count"> [1]</span></button>
        </span>
      </div>
      <div class="post-content" itemprop="text">
        1行目<br>
        <a href="https://priconne-redive.jp/" rel="nofollow">https://priconne-redive.jp/</a>
      </div>
    </div>
    <div id="261" data-userid="ID:kDTcVXJu0" data-id="261" class="clear post">
      <div class="post-header">
        <button type="button" class="postid">261</button>
        <span class="postusername" itemprop="author">
          <meta itemprop="name" content="名無しですよ、名無し！ 警備員[Lv.4]">
          <b><a rel="nofollow" href="mailto:sage">名無しですよ、名無し！</a></b>
        </span>
        <span class="post-meta">
          <time class="date" itemprop="datePublished" datetime="2026-12-17T08:34:01.11+09:00">2026/12/17(木) 08:34:01.11</time>
          <button type="button" class="uid">ID:kDTcVXJu0<span class="uid-count"> [5]</span></button>
        </span>
      </div>
      <div class="post-content" itemprop="text">
        <a href="../test/read.cgi/gamesm/1797219921/1" class="reply_link">&gt;&gt;1</a> 起動しないな<br>
        <a href="../test/read.cgi/gamesm/1797219921/250-252" class="reply_link">&gt;&gt;250-252</a>
      </div>
    </div>
  </div>
</div>
</body></html>
"""


def test_url_helpers() -> None:
    key = parse_thread_url("https://krsw.5ch.io/test/read.cgi/gamesm/1797219921/l50")
    assert key.server == "krsw"
    assert key.board == "gamesm"
    assert key.thread_id == "1797219921"
    assert build_thread_url(key, "all") == "https://krsw.5ch.io/test/read.cgi/gamesm/1797219921/"
    assert build_thread_url(key, "l50") == "https://krsw.5ch.io/test/read.cgi/gamesm/1797219921/l50"
    assert build_thread_url(key, after_post=262) == "https://krsw.5ch.io/test/read.cgi/gamesm/1797219921/262-n"
    assert build_search_url("プリコネ", page=1) == "https://5ch.io/test/read.cgi/search?word=%E3%83%97%E3%83%AA%E3%82%B3%E3%83%8D"
    assert "page=2" in build_search_url("プリコネ", page=2)


def test_parse_search_page_filters_ads() -> None:
    cands, has_next, status_err = parse_search_page(SEARCH_HTML)
    assert status_err is None
    assert has_next is True
    assert len(cands) == 1
    assert cands[0].position == 1
    assert cands[0].res_count == 28
    assert cands[0].ikioi == 66281
    assert cands[0].board_name == "スマホゲーム"


def test_parse_search_page_detects_status_error() -> None:
    cands, has_next, status_err = parse_search_page(SEARCH_ERROR_HTML)
    assert cands == []
    assert has_next is False
    assert status_err is not None and "検索できませんでした" in status_err


def test_parse_thread_page() -> None:
    record = parse_thread_page(THREAD_HTML, "https://krsw.5ch.io/test/read.cgi/gamesm/1797219921/l50")
    assert record.board_name == "スマホゲーム"
    assert record.res_count == 261
    assert len(record.posts) == 2

    p1 = record.posts[0]
    assert p1.post_number == 1
    assert p1.user_id == "UkxaUYqKp"
    assert p1.user_post_count == 1
    assert p1.mail is None
    assert p1.external_urls == ["https://priconne-redive.jp/"]
    assert "1行目" in p1.body_text

    p261 = record.posts[1]
    assert p261.post_number == 261
    assert p261.mail == "sage"
    assert p261.user_id == "kDTcVXJu0"
    assert p261.user_post_count == 5
    assert p261.reply_to_ids == [1, 250, 251, 252]


def test_parse_thread_page_missing_container_raises() -> None:
    with pytest.raises(ParseError):
        parse_thread_page("<html><body>empty</body></html>", "https://krsw.5ch.io/test/read.cgi/gamesm/1797219921/")
