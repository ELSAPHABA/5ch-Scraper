# 5ch Scraper — Function Specification

> 규범 문서 · Version 1.0 · 2026-12-17  
> 대상: 일본 5ch (`5ch.io` 및 `{server}.5ch.io`) 스레드 검색·목록·레스(게시글) 수집 시스템  
> 구현 언어: Python 3.12+ · 수집 엔진: `httpx` + `BeautifulSoup` (JS/차단 시 `Scrapling` fallback) · 분석: `Polars`  
> **이 문서는 요구사항·데이터 모델·DB 저장 구조·Polars 가공·테스트의 단일 기준이다.**

---

## 0. 설계 원칙 및 범위 (`/ponytail` 준수)

- **단순성 우선 (YAGNI)**: 5ch는 서버 사이드 렌더링(SSR) HTML 사이트이므로 **기본 경로는 `httpx`(또는 `requests`) + `BeautifulSoup`**으로 구현한다. 별도 분산 큐, 다중 어댑터 계층, 불필요한 추상화 인터페이스를 만들지 않는다.
- **최소 의존성 및 필요 시만 브라우저 전환**: 일반 요청이 Cloudflare JS 챌린지나 `403`/`520` 등으로 차단된 경우에만 **`Scrapling` (`StealthyFetcher` / `AsyncStealthySession`)**으로 fallback한다.
- **5ch 실제 구조만 반영**: 5ch에는 말머리, 조회수, 추천/비추천, 별도 댓글 AJAX, 자체 동영상 플레이어가 없으므로 타 커뮤니티 스펙을 기계적으로 복사하지 않는다. **스레드(`Thread`) = 메타데이터 + 레스(`Post`) 리스트** 구조로 단일화한다.
- **범위 밖**: 로그인(UPLIFT/どんぐり), 글 작성(`bbs.cgi`), CAPTCHA 자동 해결, 삭제된 스레드/과거 로그 유료 복원, 자체 바이너리 미디어 대량 호스팅.
- **시간대 원칙**: 화면 원문(`2026/12/17(木) 08:34:01.11`)과 ISO-8601 타임스탬프(`time.date[datetime]`, `+09:00` JST)를 함께 보존한다. 시스템/체크포인트 시각은 UTC ISO-8601을 사용한다.

---

## 1. 기술 스택 및 프로젝트 구조

### 1.1. 기술 스택

| 계층 | 선택 | 역할 및 경계 |
| --- | --- | --- |
| HTTP 클라이언트 | `httpx` (기본) | 비동기/동기 HTTP GET, Keep-Alive, Proxy, 타임아웃, 지수 백오프 재시도 |
| HTML 파서 | `beautifulsoup4` (`lxml` 우선, `html.parser` fallback) | 검색 결과·스레드·레스 DOM 파싱 (순수 함수) |
| JS/차단 Fallback | `scrapling[fetchers]` (`StealthyFetcher`) | HTTP 차단(`403`/`520`/JS 챌린지 HTML) 시 동일 URL 재시도 및 쿠키 획득 |
| 데이터 모델 | `pydantic` v2 | `extra="forbid"` 스키마 검증, JSON 직렬화 |
| 데이터 가공 | `polars` | JSONL/DB 로드, 레스 평탄화, 시계열·유저·인용(`>>N`) 집계, Parquet/CSV 출력 |
| 저장소 | 로컬 UTF-8 JSONL + `PostgreSQL` (`psycopg` v3) | 원시 백업(JSONL), 구조화 저장 및 증분 체크포인트(PostgreSQL) |
| CLI / 설정 | `argparse`, `python-dotenv` | 단일 진입점 CLI, `.env` 기반 DB/Proxy 설정 |

### 1.2. 디렉터리 레이아웃

```text
5ch-Scraper/
  pyproject.toml
  .env.example
  README.md
  docs/
    API_Query.md
    Page_Structure.md
    5ch-Scraper_Function_Specification.md
  src/fivech_scraper/
    __init__.py
    models.py          # Pydantic v2 모델 (ThreadKey, PostItem, ThreadRecord, JobConfig, Checkpoint)
    fetcher.py         # httpx 기본 요청 + rate limit + 차단 판별 + Scrapling fallback
    parser.py          # BeautifulSoup 기반 검색/목록/스레드/레스 순수 파서
    storage.py         # UTF-8 JSONL writer + PostgreSQL UPSERT + Checkpoint 관리
    processor.py       # Polars 정규화 및 집계/내보내기 파이프라인
    cli.py             # CLI 진입점 (run, resume, export, retry)
  tests/
    fixtures/          # 라이브 요청 없이 검증 가능한 HTML 스냅샷
    test_parser.py
    test_fetcher.py
    test_storage_polars.py
```

---

## 2. 수집 기능 및 입력 모드

### 2.1. 지원 수집 모드 (`--source`)

| 모드 (`--source`) | 필수 입력 | 탐색 방식 |
| --- | --- | --- |
| `direct-thread` | `--url` (1개 이상) | 지정한 `read.cgi` 스레드 URL 직접 수집 |
| `search` | `--keyword` | `5ch.io/test/read.cgi/search` 페이지 순회 후 발견된 스레드 상세 수집 |
| `board-list` | `--server`, `--board` | 게시판 스레드 목록(`https://{server}.5ch.io/{board}`) 확인 후 상세 수집 |
| `speed` | `--scope` (`all` 또는 `b.{board}`) | 기세 순위(`https://5ch.io/?sort=speed&scope=...`) 기반 핫 스레드 수집 |
| `realtime-search` | `--keyword`, 종료 조건 | `poll_interval_seconds`마다 검색 1페이지 + 기존 스레드 신착 레스(`{last+1}-n`) 수집 |
| `realtime-thread` | `--url`, 종료 조건 | 특정 스레드의 신착 레스(`{last+1}-n`)만 주기적으로 증분 수집 |
| `retry-failures` | `--failure-path` | `failures.jsonl`의 재시도 가능 실패 항목만 재수집 |

### 2.2. 공통 수집 옵션

- **범위 지정 (`thread_range`)**:
  - `all` (기본): 전체 레스 수집 (URL 끝 `/` 또는 범위 생략)
  - `l50`: 최신 50개 + 1번 레스만 수집 (빠른 모니터링/실시간 초기 스캔용)
  - `incremental`: 체크포인트에 기록된 `last_post_number` 기준 `/{last_post_number + 1}-n` 요청
- **검색 필터 (`SearchOptions`)**:
  - `page_start` (기본 `1`), `page_end` (선택), `max_threads` (선택)
  - `min_res_count` / `min_ikioi` (선택): 검색 결과 메타(`レス N`, `勢い N`) 기준 사전 필터링
  - `boards`: 특정 게시판(`board` slug) 목록만 수집 대상으로 제한 (선택)
- **실시간 종료 조건**: `duration_seconds` 또는 `end_at`(ISO-8601) 중 정확히 하나를 지정한다.

---

## 3. 사이트 쿼리 및 DOM 파싱 계약

상세 URL 패턴과 HTML 구조의 원본 레퍼런스는 [API_Query.md](file:///d:/HongDev/ELSAPHABA/5ch-Scraper/docs/API_Query.md) 및 [Page_Structure.md](file:///d:/HongDev/ELSAPHABA/5ch-Scraper/docs/Page_Structure.md)를 따른다.

### 3.1. 스레드 제목 검색 (`search`)

- **요청**: `GET https://5ch.io/test/read.cgi/search?word={keyword}&page={page}` (`UTF-8`, `word` 최대 200자)
- **결과 추출 (`BeautifulSoup`)**:
  - 컨테이너: `ol#discovery-threads`
  - 행 필터링: `ol#discovery-threads > li:not(.discovery-ad)` (중간에 삽입되는 `li#search-inline-ad.discovery-ad.board-ad` 제외)
  - 추출 필드:
    - `position`: `.discovery-position` (정수)
    - `title`: `a.discovery-title` 텍스트
    - `thread_url`: `a.discovery-title[href]` (기본 `/l50` 포함 → `thread_range="all"`일 경우 `/l50` 제거 후 정규화)
    - `board_name`: `.discovery-meta > a` 텍스트
    - `board_url`: `.discovery-meta > a[href]`
    - `res_count`: `.discovery-meta > span:nth-of-type(1)`에서 `"レス "` 제거 후 정수 파싱
    - `ikioi`: `.discovery-meta > span:nth-of-type(2)`에서 `"勢い "` 제거 후 정수 파싱
  - **페이지네이션**: `nav.search-pages a[rel="next"]` 존재 시 다음 페이지 진행. 없으면 마지막 페이지로 종료.
  - **오류/제한 감지**: `main p[role="status"]`에 `"検索できませんでした"` 문구가 있으면 빈 결과가 아니라 **일시적 검색 오류/제한(`retryable=True`)**으로 분류해 재시도 또는 실패 기록한다.

### 3.2. 스레드 상세 페이지 (`read.cgi`)

- **URL 정규화**: `https://{server}.5ch.io/test/read.cgi/{board}/{thread_id}/{range}`
  - URL에서 `server`, `board`, `thread_id`(10자리 Unix timestamp 문자열/정수)를 파싱해 `ThreadKey`를 생성한다.
- **메타데이터 추출**:
  - 스레드 제목: `h1#threadtitle` 텍스트 (공백 trim)
  - 게시판명: `#boardname` 내 `a[href$="/{board}"]` 텍스트
- **레스 목록 추출**:
  - 선택자: `#threadcontent div.clear.post` (또는 `#threadcontent .post`)
  - 광고(`#thread-top-ad`, `#vm-av`), 위젯(`#tadaima-widget`), 템플릿(`template#thread-ad-template`)은 선택자 단계에서 자연스럽게 배제된다.
  - 개별 레스 필드:

| 필드 | 추출 대상 (CSS 선택자 / 속성) | 파싱 규칙 |
| --- | --- | --- |
| `post_number` | `div.post[data-id]` 또는 `button.postid` | 양의 정수 (`1`번이 스레드 원글) |
| `author_raw` | `.postusername meta[itemprop="name"][content]` | 없으면 `.postusername` 전체 텍스트 정리 |
| `author_name` | `.postusername b` | 첫 번째 `<b>` 텍스트 (메일 링크 내부 포함) |
| `mail` | `.postusername a[href^="mailto:"]` | `mailto:` 접두어 제거 (예: `sage`), 없으면 `null` |
| `user_id` | `div.post[data-userid]` 또는 `button.uid` | `ID:` 접두어 제거 또는 원문 보존 (`ID:UkxaUYqKp` → `UkxaUYqKp`, `.uid-count` 텍스트 제외) |
| `user_post_count` | `button.uid .uid-count` | `[5]` → 정수 `5`, 없으면 `null` |
| `created_at` | `time.date[datetime]` | ISO-8601 datetime 파싱 (`+09:00`) |
| `created_at_raw` | `time.date` | 원문 문자열 (예: `2026/12/17(木) 08:34:01.11`) |
| `body_html` | `.post-content` (`[itemprop="text"]`) | 내부 HTML 문자열 |
| `body_text` | `.post-content` | `<br>`를 `\n`으로 변환 후 텍스트 추출·공백 정규화 |
| `reply_to_ids` | `.post-content a.reply_link` | `>>950` 또는 `>>10-15` 텍스트에서 참조 레스 번호 `list[int]` 추출 |
| `external_urls` | `.post-content a[href]:not(.reply_link)` | 외부 링크 URL 리스트 (상대/프로토콜 생략형 정규화) |

> **1번 레스 특이사항**: 스레드 1번 레스 본문 하단에는 `<hr>VIPQ2_EXTDAT: ...` 같은 시스템 설정 문자열이 포함될 수 있으며, `body_text`에는 원문을 그대로 보존하고 필요 시 Polars 가공 단계에서 분리한다.

---

## 4. HTTP 기본 수집 + Scrapling Fallback 정책

### 4.1. 요청 흐름

```text
Request URL
  │
  ▼
[1] httpx.Client / AsyncClient (기본)
  ├─ timeout=30s, follow_redirects=True
  ├─ 브라우저 유사 기본 헤더 (User-Agent, Accept, Accept-Language: ja,en;q=0.8)
  └─ 도메인별 최소 delay (기본 1.5s + 랜덤 jitter 0.2~0.8s)
  │
  ├── 200 OK & 정상 DOM (#discovery-threads / #threadcontent 존재) ──▶ BeautifulSoup 파싱
  ├── 404 / 410 또는 명확한 삭제/스레드 없음 문구 ──▶ unavailable 처리 (재시도 안 함)
  ├── 520 / 503 / 502 / 500 (일시 서버 오류, 예: nova.5ch.io 520) ──▶ 지수 백오프 재시도 (최대 3회)
  └── 403 / 429 / Cloudflare JS 챌린지 (cf-wrapper, "Just a moment", Turnstile)
        │
        ▼
[2] Scrapling StealthyFetcher Fallback
  ├─ 차단된 요청만 Scrapling으로 실행 (headless=True, solve_cloudflare=True 등)
  ├─ 성공 시 HTML 반환 → 동일한 BeautifulSoup 파서로 전달
  ├─ 획득한 쿠키(cf_clearance 등)를 httpx 세션 쿠키에 반영해 후속 요청 복구 시도
  └── Scrapling에서도 실패/차단 시 failures.jsonl에 기록 (CAPTCHA는 자동 우회 금지, 즉시 안전 중단)
```

- **인코딩 처리**: 검색(`search`) 및 `read.cgi` 스레드 페이지는 `UTF-8`을 기본으로 디코딩하되, 구형 게시판/예외 응답 대비 `Content-Type` charset 및 `apparent_encoding` fallback을 둔다.

---

## 5. 데이터 모델 (Pydantic v2) 및 JSONL 계약

모든 모델은 `ConfigDict(extra="forbid")`를 사용하며, JSONL 출력 시 `model_dump(mode="json", exclude_none=False)`로 `null` 필드를 유지해 Polars 스키마 추론 오류를 방지한다.

### 5.1. 핵심 스키마

```text
ThreadKey {
  server: str        # 예: "krsw"
  board: str         # 예: "gamesm"
  thread_id: str     # 예: "1797219921"
}

PostItem {
  post_number: int
  author_name: str | null
  author_raw: str | null
  mail: str | null
  user_id: str | null
  user_post_count: int | null
  created_at: datetime | null
  created_at_raw: str | null
  body_text: str
  body_html: str | null
  reply_to_ids: list[int]
  external_urls: list[str]
}

ThreadRecord {
  schema_version: "5ch.thread.v1"
  site_id: "5ch"
  server: str
  board: str
  board_name: str | null
  thread_id: str
  title: str
  canonical_url: str
  res_count: int | null        # 검색 목록 또는 파싱된 최대 레스 번호
  ikioi: int | null            # 검색/기세 목록의 勢い 값
  scraped_at: datetime         # UTC ISO-8601
  posts: list[PostItem]
}
```

### 5.2. JSONL 파일 구조

- 경로: `<output_dir>/<job_id>/<run_id>/threads_YYYYMMDD_HHMMSS.jsonl`
- 한 줄에 하나의 `ThreadRecord` JSON 객체를 UTF-8 LF 형식으로 append한다.
- 실패 기록은 같은 폴더의 `failures.jsonl`에 `{stage, url, thread_key, reason, retryable, occurred_at}` 형태로 기록한다.

---

## 6. DB 저장 구조 (PostgreSQL)

JSONL 저장과 별도로(또는 동시에) `PostgreSQL`에 적재하여 SQL 조회, 증분 수집 중복 제거, Polars 직접 연결(`pl.read_database_uri`)을 지원한다.

### 6.1. 테이블 DDL

```sql
CREATE SCHEMA IF NOT EXISTS fivech;

-- 1. 스레드 마스터 테이블
CREATE TABLE IF NOT EXISTS fivech.threads (
    server        VARCHAR(32)  NOT NULL,
    board         VARCHAR(64)  NOT NULL,
    thread_id     VARCHAR(32)  NOT NULL,
    board_name    VARCHAR(128) NULL,
    title         TEXT         NOT NULL,
    canonical_url TEXT         NOT NULL,
    res_count     INTEGER      NULL,
    ikioi         INTEGER      NULL,
    first_post_at TIMESTAMPTZ  NULL,
    last_post_at  TIMESTAMPTZ  NULL,
    scraped_at    TIMESTAMPTZ  NOT NULL,
    PRIMARY KEY (server, board, thread_id)
);

CREATE INDEX IF NOT EXISTS idx_fivech_threads_board_scraped
    ON fivech.threads (board, scraped_at DESC);

-- 2. 레스(게시글) 테이블 (Polars 시계열·텍스트·멘션 분석 최적화)
CREATE TABLE IF NOT EXISTS fivech.posts (
    server          VARCHAR(32)  NOT NULL,
    board           VARCHAR(64)  NOT NULL,
    thread_id       VARCHAR(32)  NOT NULL,
    post_number     INTEGER      NOT NULL,
    author_name     TEXT         NULL,
    author_raw      TEXT         NULL,
    mail            VARCHAR(128) NULL,
    user_id         VARCHAR(64)  NULL,
    user_post_count INTEGER      NULL,
    created_at      TIMESTAMPTZ  NULL,
    created_at_raw  VARCHAR(64)  NULL,
    body_text       TEXT         NOT NULL,
    body_html       TEXT         NULL,
    reply_to_ids    INTEGER[]    NOT NULL DEFAULT '{}',
    external_urls   TEXT[]       NOT NULL DEFAULT '{}',
    scraped_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (server, board, thread_id, post_number),
    FOREIGN KEY (server, board, thread_id)
        REFERENCES fivech.threads (server, board, thread_id)
        ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_fivech_posts_created_at
    ON fivech.posts (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_fivech_posts_user_id
    ON fivech.posts (user_id) WHERE user_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_fivech_posts_reply_gin
    ON fivech.posts USING GIN (reply_to_ids);

-- 3. Job 체크포인트 테이블 (재개 및 증분 수집용)
CREATE TABLE IF NOT EXISTS fivech.checkpoints (
    job_id          VARCHAR(128) PRIMARY KEY,
    source_type     VARCHAR(32)  NOT NULL,
    status          VARCHAR(16)  NOT NULL CHECK (status IN ('running', 'stopped', 'completed')),
    config_json     JSONB        NOT NULL,
    progress_json   JSONB        NOT NULL, -- {last_page, thread_cursors: {"krsw/gamesm/1797219921": 310}}
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
```

### 6.2. UPSERT 및 증분 수집 동작

- `threads` 및 `posts`는 모두 `INSERT ... ON CONFLICT (...) DO UPDATE`로 적재한다.
- 실시간/재개 수집 시 `checkpoints.progress_json.thread_cursors`에 스레드별 마지막 수집 `post_number`를 기록하고, 다음 수집 시 `/{last_post_number + 1}-n` 범위만 요청하여 중복 파싱과 네트워크 트래픽을 최소화한다.
- 로컬 단독 실행(DB 미설정) 시에는 `checkpoint.json` 파일에 동일한 `progress_json` 구조를 원자적 덮어쓰기(`temp write -> os.replace`)로 저장한다.

---

## 7. Polars 데이터 가공 파이프라인 (`processor.py`)

수집된 JSONL 또는 PostgreSQL 데이터를 `Polars`로 즉시 분석·변환할 수 있도록 표준 가공 함수를 제공한다.

### 7.1. 입력 로드 및 평탄화 (Normalization)

- **JSONL → 레스 단위 평탄 DataFrame**:
  ```python
  df_threads = pl.read_ndjson(jsonl_path)
  df_posts = (
      df_threads
      .select(["server", "board", "board_name", "thread_id", "title", "ikioi", "posts"])
      .explode("posts")
      .unnest("posts")
      .with_columns(
          pl.col("created_at").str.to_datetime(format="%+", time_zone="Asia/Tokyo", strict=False)
      )
  )
  ```
- **PostgreSQL → DataFrame**: `pl.read_database_uri("SELECT ... FROM fivech.posts JOIN fivech.threads ...", uri=database_url)`

### 7.2. 기본 제공 가공/집계 기능

1. **스레드별 요약 지표 (`summarize_threads`)**:
   - 레스 수(`post_count`), 고유 작성자 ID 수(`unique_user_ids`), 첫/마지막 작성 시각, 평균 본문 길이, 외부 링크 포함 비율
2. **인용 네트워크 추출 (`extract_reply_edges`)**:
   - `reply_to_ids` 배열을 `explode("reply_to_ids")`하여 `(thread_id, source_post=post_number, target_post=reply_to_id)` 엣지 테이블 생성 → 최다 답변(앵커) 받은 레스 TOP N 산출
3. **시계열 활동량 집계 (`aggregate_timeseries`)**:
   - `created_at.dt.truncate("1h")` 또는 `"1d"` 기준 게시판·스레드별 시간당 레스 추이
4. **내보내기 (`export`)**:
   - 분석 완료된 DataFrame을 Parquet(`*.parquet`, 기본 권장) 또는 CSV(`UTF-8-SIG`)로 저장

---

## 8. CLI · Python API · 환경변수

### 8.1. CLI 서브커맨드 (`fivech-scraper`)

```powershell
# 1. 키워드 검색 수집 (BeautifulSoup 기본 + 차단 시 Scrapling)
fivech-scraper run --source search --keyword "プリコネ" --page-end 3 --thread-range all

# 2. 특정 스레드 직접 수집 + PostgreSQL 적재
fivech-scraper run --source direct-thread --url "https://krsw.5ch.io/test/read.cgi/gamesm/1797219921/" --to-db

# 3. 실시간 스레드 신착 레스 모니터링 (1시간, 60초 간격)
fivech-scraper run --source realtime-thread --url "https://krsw.5ch.io/test/read.cgi/gamesm/1797219921/" --poll-interval 60 --duration-seconds 3600

# 4. 중단된 Job 재개
fivech-scraper resume --job-id <job_id>

# 5. JSONL을 Polars로 가공하여 Parquet 및 요약 CSV 생성
fivech-scraper export --input "./outputs/.../threads_20261217_150000.jsonl" --format parquet --out-dir "./processed"
```

### 8.2. Python Public API (`fivech_scraper`)

```python
search_threads(keyword: str, page: int = 1) -> list[SearchCandidate]
fetch_thread(url: str, thread_range: str = "all") -> ThreadRecord
run_job(config: JobConfig) -> JobReport
load_posts_df(source: Path | str) -> pl.DataFrame  # JSONL 경로 또는 PostgreSQL URI
```

### 8.3. 환경변수 (`.env`)

| 변수명 | 필수 | 설명 |
| --- | --- | --- |
| `DATABASE_URL` | 선택 (DB 사용 시 필수) | PostgreSQL 접속 DSN |
| `FIVECH_OUTPUT_DIR` | 선택 (기본 `./outputs`) | JSONL 및 로컬 체크포인트 저장 루트 |
| `FIVECH_PROXY_URL` | 선택 | HTTP/Scrapling 공통 프록시 URL (로그 노출 금지) |
| `FIVECH_REQUEST_DELAY` | 선택 (기본 `1.5`) | 요청 간 최소 대기 시간(초) |
| `FIVECH_USE_SCRAPLING_FALLBACK` | 선택 (기본 `true`) | 차단 시 Scrapling 전환 허용 여부 |

---

## 9. 테스트 및 완료 기준

모든 파서·저장·Polars 변환 로직은 **외부 네트워크 호출 없이** `tests/fixtures/`의 HTML 스냅샷만으로 검증 가능해야 한다.

| 테스트 구분 | 필수 검증 항목 |
| --- | --- |
| **파서 (`test_parser.py`)** | 검색 페이지 30건 추출 및 `.discovery-ad` 광고 제외, `nav.search-pages` 다음 페이지 유무, 오류 문구(`検索できませんでした`) 감지, 스레드 제목·레스(`#threadcontent .post`) 필드 추출, 광고/위젯 제외, `reply_to_ids`(`>>N`) 파싱, `time.date[datetime]` ISO 파싱 |
| **수집기 (`test_fetcher.py`)** | 정상 200 시 `httpx` 경로만 사용(Scrapling 미호출), `403`/Cloudflare HTML 시 `Scrapling` fallback 호출 및 쿠키 반영, `520` 재시도, `404` unavailable 분리 |
| **저장·Polars (`test_storage_polars.py`)** | JSONL UTF-8 LF 1스레드/1줄 무손실 직렬화, PostgreSQL UPSERT 멱등성 및 `thread_cursors` 증분 갱신, `pl.read_ndjson()` → `explode("posts").unnest("posts")` 스키마/타입 일치 및 인용 엣지/시계열 집계 검증 |
