# 5ch (5ch.io) API 및 쿼리 구조 조사

> 조사 일시: 2026-12-17
> 조사 대상: `https://5ch.io/test/read.cgi/search?word=%E3%83%97%E3%83%AA%E3%82%B3%E3%83%8D` 및 연결된 스레드 페이지

## 1. 스레드 제목 검색 (`スレタイ検索`)

### 엔드포인트
- **URL**: `https://5ch.io/test/read.cgi/search`
- **Method**: `GET`
- **Charset**: `UTF-8` (`accept-charset="UTF-8"`)

### 쿼리 파라미터
| 파라미터 | 필수 여부 | 설명 | 예시 |
| --- | --- | --- | --- |
| `word` | 필수 | 검색 키워드 (UTF-8 URL 인코딩, 최대 200자 `maxlength="200"`) | `word=%E3%83%97%E3%83%AA%E3%82%B3%E3%83%8D` (`プリコネ`) |
| `page` | 선택 | 페이지 번호 (1부터 시작, 기본값 `1`, 페이지당 최대 30건) | `page=2` |

### 요청 예시
```text
# 1페이지
https://5ch.io/test/read.cgi/search?word=%E3%83%97%E3%83%AA%E3%82%B3%E3%83%8D

# 2페이지
https://5ch.io/test/read.cgi/search?word=%E3%83%97%E3%83%AA%E3%82%B3%E3%83%8D&page=2
```

### 응답 상태 참고사항
- `word` 파라미터 없이 `/test/read.cgi/search`에 접근하면 검색 폼만 렌더링되며 결과 목록(`#discovery-threads`)은 표시되지 않습니다.
- 존재하지 않는 키워드(`notfound_xyz_99999`) 등으로 검색 실패/오류 상태가 반환될 때는 `<p role="status">検索できませんでした。時間をおいて再度お試しください。</p>` 메시지가 표시됩니다.

---

## 2. 스레드 본문 조회 (`read.cgi`)

검색 결과의 각 스레드 링크(`a.discovery-title`)는 아래와 같은 `read.cgi` URL 형식을 따릅니다.

### 엔드포인트 패턴
```text
https://{server}.5ch.io/test/read.cgi/{board}/{thread_id}/{range}
```
- **예시**: `https://krsw.5ch.io/test/read.cgi/gamesm/1797219921/l50`

### 경로 파라미터 (`{range}`)
스레드 페이지 내 `.navmenu` 네비게이션 링크에서 확인된 범위 지정 옵션은 다음과 같습니다.

| 범위 값 | 의미 | 예시 URL |
| --- | --- | --- |
| (생략 또는 `/`) | 전체 레스 (`全部`) | `https://krsw.5ch.io/test/read.cgi/gamesm/1797219921/` |
| `l50` | 최신 50개 + 1번 레스 (`最新50＋先頭`, 검색 결과 기본 링크) | `https://krsw.5ch.io/test/read.cgi/gamesm/1797219921/l50` |
| `{start}-{end}` | 지정 범위 (`前100`, `次100` 등) | `.../160-260`, `.../311-410` |
| `{start}-n` | 지정 번호 이후 신착 레스 (`新着レスの表示`) | `.../311-n` |
| `#{post_id}` | 특정 레스 번호 앵커 | `.../#261` |

---

## 3. 기타 관련 URL 패턴

스레드 및 검색 결과 페이지의 링크에서 확인된 보조 엔드포인트입니다.

- **게시판 스레드 목록**: `https://{server}.5ch.io/{board}` (예: `https://krsw.5ch.io/gamesm`)
- **전체 게시판 기세(勢い) 목록**: `https://5ch.io/?sort=speed&scope=all`
- **특정 게시판 기세 목록**: `https://5ch.io/?sort=speed&scope=b.{board}` (예: `scope=b.gamesm`)
- **게시판 메뉴**: `https://5ch.io/menu` (카테고리 강조: `https://5ch.io/menu?board={board}`)
- **레스 작성 (`bbs.cgi`)**: `POST https://{server}.5ch.io/test/bbs.cgi` (`accept-charset="Shift_JIS"`)

---

## 4. 스크래핑 시 유의사항

- **도메인**: `5ch.io` 및 서브도메인(`krsw.5ch.io`, `mi.5ch.io`, `asahi.5ch.io`, `greta.5ch.io`, `nova.5ch.io` 등)을 사용합니다.
- **서버 오류 가능성**: 조사 중 `nova.5ch.io` 접근 시 Cloudflare `520: Web server is returning an unknown error`가 반환되는 사례가 확인되었으므로, 스크래퍼 구현 시 HTTP 5xx/Cloudflare 오류에 대한 재시도 또는 예외 처리가 필요합니다.
- **인코딩**: 검색(`search`) 및 스레드 조회(`read.cgi`) 페이지는 `UTF-8`을 사용하며, 글 작성 폼(`bbs.cgi`)만 `Shift_JIS`를 사용합니다.
