# 5ch (5ch.io) 페이지 DOM 구조 조사

> 조사 일시: 2026-12-17
> 조사 대상: 검색 결과 페이지 (`5ch.io/test/read.cgi/search`) 및 스레드 페이지 (`krsw.5ch.io/test/read.cgi/gamesm/1797219921/l50`)

## 1. 검색 결과 페이지 (`5ch.io/test/read.cgi/search`)

### 전체 레이아웃
```text
body
├── div#maincontent.discovery-layout
│   └── main#threadcontent.discovery-index.search-index
│       ├── div#boardname                     # 상단 로고(a.site-brand), 설정(details#reader-settings)
│       ├── h1                                 # "スレタイ検索"
│       ├── form.thread-search                 # 검색 입력 폼 (input[name="word"])
│       ├── ol#discovery-threads               # 검색 결과 목록
│       └── nav.search-pages                   # 페이지네이션
├── div.reader-leaderboard
└── footer
```

### 검색 결과 목록 (`ol#discovery-threads`)
한 페이지에 최대 **30개의 스레드**가 표시되며, 목록 중간에 **광고 `<li>` 요소가 섞여 있으므로 반드시 필터링**해야 합니다. (조사 시 31개 자식 중 index 5 위치에 광고 삽입 확인)

- **권장 선택자**: `#discovery-threads > li:not(.discovery-ad)` 또는 `li:has(a.discovery-title)`
- **광고 요소 예시**: `<li id="search-inline-ad" class="discovery-ad board-ad">...</li>`

#### 개별 결과 `<li>` 구조
```html
<li>
  <span class="discovery-position">1</span>
  <div>
    <a class="discovery-title" href="https://nova.5ch.io/test/read.cgi/livegalileo/1797412715/l50">
      プリコネがずっとログインできないんだが…
    </a>
    <div class="discovery-meta">
      <a href="https://nova.5ch.io/livegalileo">なんでも実況(ガリレオ)</a>
      <span>レス 6</span>
      <span>勢い 6000</span>
    </div>
  </div>
</li>
```

| 추출 대상 | CSS 선택자 (`<li>` 내부 기준) | 비고 |
| --- | --- | --- |
| 순위 | `.discovery-position` | 1부터 시작하는 순번 텍스트 |
| 스레드 제목 | `a.discovery-title` | 텍스트 |
| 스레드 URL | `a.discovery-title[href]` | 기본적으로 `/l50`이 붙은 URL |
| 게시판 이름 | `.discovery-meta > a` | 텍스트 |
| 게시판 URL | `.discovery-meta > a[href]` | 게시판 메인 URL |
| 레스 수 | `.discovery-meta > span:nth-of-type(1)` | `"レス 6"` 형태 |
| 기세(勢い) | `.discovery-meta > span:nth-of-type(2)` | `"勢い 6000"` 형태 |

### 페이지네이션 (`nav.search-pages`)
```html
<nav class="search-pages" aria-label="検索結果のページ">
  <a rel="prev" href="/test/read.cgi/search?word=...&amp;page=1">前へ</a>
  <span>2ページ</span>
  <a rel="next" href="/test/read.cgi/search?word=...&amp;page=3">次へ</a>
</nav>
```
- 이전 페이지: `nav.search-pages a[rel="prev"]` (1페이지에서는 미출력)
- 현재 페이지: `nav.search-pages span` (`"1ページ"`, `"2ページ"`)
- 다음 페이지: `nav.search-pages a[rel="next"]`

---

## 2. 스레드 상세 페이지 (`{server}.5ch.io/test/read.cgi/{board}/{thread_id}/...`)

### 전체 레이아웃
```text
body
├── input#zxcvtypo
├── div#maincontent
│   └── div#threadcontent.thread
│       ├── div#boardname                      # 로고, 카테고리/게시판 브레드크럼, 설정
│       ├── h1#threadtitle[itemprop="headline"]# 스레드 제목
│       ├── div.navmenu                        # 상단 범위 네비게이션 (ul.menujust)
│       ├── div#reader-tools.reader-tools      # 레스 이동(#post-jump), 복사/공유 버튼
│       ├── p#id-filter.board-note
│       ├── div#vm-av.vm-placement             # 광고
│       ├── div.clear.post (id="1", ...)       # 1번 레스 (l50일 때도 선두 포함)
│       ├── div#thread-top-ad.board-ad         # 광고
│       ├── section#tadaima-widget             # 위젯
│       ├── div.clear.post (id="261", ...)     # 이후 레스들
│       ├── template#thread-ad-template        # 인라인 광고 템플릿
│       ├── div.navmenu                        # 하단 범위 네비게이션
│       ├── div.formbox                        # 레스 투고 폼 (POST bbs.cgi)
│       └── section#thread-footer              # 하단 네비게이션 및 추천 스레드
├── footer
├── div.reader-leaderboard
└── aside#reply-preview.post_hover
```
- `#threadcontent` 내부에 광고, 위젯, 템플릿 등 비-게시글 요소가 다수 존재하므로 게시글 파싱 시 **`#threadcontent .post`** (또는 `div.clear.post`) 선택자를 사용해야 합니다.

### 개별 레스 (`div.clear.post`) 구조
```html
<div id="261" data-date="NG" data-userid="ID:kDTcVXJu0" data-id="261"
     class="clear post" itemprop="comment" itemscope itemtype="https://schema.org/Comment">
  <link itemprop="url" href="https://krsw.5ch.io/test/read.cgi/gamesm/1797219921/#261">
  <div open="" class="post-header">
    <div>
      <details class="post-menu" name="post-actions">...</details>
      <button type="button" class="postid">261</button>
      <span class="postusername" itemprop="author" itemscope itemtype="https://schema.org/Person">
        <meta itemprop="name" content="名無しですよ、名無し！ 警備員[Lv.4][新芽](やわらか銀行) (ﾜｯﾁｮｲ 45b9-y/FE [2400:2410:ac22:8600:*])">
        <b><a rel="nofollow" href="mailto:sage">名無しですよ、名無し！</a></b>...
      </span>
    </div>
    <span class="post-meta">
      <time class="date" itemprop="datePublished" datetime="2026-12-17T08:34:01.11+09:00">
        2026/12/17(木) 08:34:01.11
      </time>
      <button type="button" class="uid">
        ID:kDTcVXJu0<span class="uid-count" title="このスレッド内の投稿数"> [5]</span>
      </button>
    </span>
  </div>
  <div class="post-content" itemprop="text">
    ...
  </div>
</div>
```

| 추출 대상 | CSS 선택자 / 속성 | 비고 |
| --- | --- | --- |
| 레스 번호 | `.post[data-id]` 또는 `button.postid` | `id`, `data-id` 속성에도 동일 값 존재 |
| 작성자 (전체 문자열) | `.postusername meta[itemprop="name"]` (`content`) | 닉네임, どんぐり 레벨, ワッチョイ 포함 |
| 작성자 (표시 영역) | `.postusername` | 메일(`mailto:sage`) 링크 등이 포함될 수 있음 |
| 작성 일시 (ISO) | `time.date[datetime]` | 예: `2026-12-17T08:34:01.11+09:00` |
| 작성 일시 (원문) | `time.date` | 예: `2026/12/17(木) 08:34:01.11` |
| 작성자 ID | `.post[data-userid]` 또는 `button.uid` | `button.uid` 텍스트에는 `[投稿数]`가 함께 포함됨 |
| 스레드 내 투고 수 | `.uid-count` | 예: `[5]` |
| 본문 HTML / 텍스트 | `.post-content` (`[itemprop="text"]`) | 줄바꿈은 `<br>`, 앵커(`>>950`)는 `a.reply_link` |
