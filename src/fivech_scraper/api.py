"""High-level public API and job runner for 5ch scraper."""

from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv

from .fetcher import CaptchaDetectedError, FetchError, FiveChFetcher, NetworkError, UnavailableError
from .models import (
    Checkpoint,
    FailureRecord,
    JobConfig,
    JobReport,
    SearchCandidate,
    ThreadKey,
    ThreadRecord,
    utc_now,
)
from .parser import (
    ParseError,
    build_board_url,
    build_search_url,
    build_speed_url,
    build_thread_url,
    parse_board_or_speed_page,
    parse_search_page,
    parse_thread_page,
    parse_thread_url,
)
from .storage import (
    PostgresStorage,
    append_jsonl,
    load_checkpoint_file,
    read_failures_jsonl,
    save_checkpoint_file,
)


def _make_fetcher(config: JobConfig | None = None) -> FiveChFetcher:
    load_dotenv()
    proxy = (config.proxy_url if config else None) or os.getenv("FIVECH_PROXY_URL") or None
    delay = config.request_delay if config else float(os.getenv("FIVECH_REQUEST_DELAY", "1.5"))
    fallback = (
        config.use_scrapling_fallback
        if config
        else os.getenv("FIVECH_USE_SCRAPLING_FALLBACK", "true").lower() in ("1", "true", "yes", "on")
    )
    return FiveChFetcher(
        proxy_url=proxy,
        request_delay=delay,
        use_scrapling_fallback=fallback,
    )


def search_threads(
    keyword: str,
    page: int = 1,
    *,
    fetcher: FiveChFetcher | None = None,
) -> tuple[list[SearchCandidate], bool]:
    """Search 5ch thread titles by keyword and page."""
    url = build_search_url(keyword, page)
    own_fetcher = fetcher is None
    client = fetcher or _make_fetcher()
    try:
        html = client.fetch_html(url)
    finally:
        if own_fetcher:
            client.close()
    candidates, has_next, status_err = parse_search_page(html, base_url="https://5ch.io")
    if status_err:
        raise FetchError(status_err)
    return candidates, has_next


def fetch_thread(
    url: str,
    thread_range: str = "all",
    after_post: int | None = None,
    *,
    fetcher: FiveChFetcher | None = None,
) -> ThreadRecord:
    """Fetch and parse a single 5ch thread."""
    key = parse_thread_url(url)
    target_url = build_thread_url(key, thread_range=thread_range, after_post=after_post)
    own_fetcher = fetcher is None
    client = fetcher or _make_fetcher()
    try:
        html = client.fetch_html(target_url)
    finally:
        if own_fetcher:
            client.close()
    return parse_thread_page(html, target_url)


def _filter_candidates(candidates: list[SearchCandidate], config: JobConfig) -> list[SearchCandidate]:
    filtered: list[SearchCandidate] = []
    allowed_boards = set(config.boards)
    for c in candidates:
        if allowed_boards and c.thread_key.board not in allowed_boards:
            continue
        if config.min_res_count is not None and (c.res_count is None or c.res_count < config.min_res_count):
            continue
        if config.min_ikioi is not None and (c.ikioi is None or c.ikioi < config.min_ikioi):
            continue
        filtered.append(c)
    return filtered


def _collect_search_candidates(
    config: JobConfig,
    fetcher: FiveChFetcher,
    checkpoint: Checkpoint,
    failures_path: Path,
) -> list[SearchCandidate]:
    assert config.keyword is not None
    all_cands: list[SearchCandidate] = []
    page = max(config.page_start, checkpoint.last_page + 1)
    while True:
        if config.page_end is not None and page > config.page_end:
            break
        if config.max_threads is not None and len(all_cands) >= config.max_threads:
            break
        url = build_search_url(config.keyword, page)
        try:
            html = fetcher.fetch_html(url)
            cands, has_next, status_err = parse_search_page(html)
            if status_err:
                append_jsonl(
                    failures_path,
                    FailureRecord(stage="search", url=url, reason=status_err, retryable=True),
                )
                break
        except NetworkError:
            raise
        except (FetchError, ParseError) as exc:
            append_jsonl(
                failures_path,
                FailureRecord(
                    stage="search",
                    url=url,
                    reason=str(exc),
                    retryable=not isinstance(exc, (UnavailableError, CaptchaDetectedError)),
                ),
            )
            if isinstance(exc, CaptchaDetectedError):
                raise
            break

        checkpoint.last_page = page
        all_cands.extend(_filter_candidates(cands, config))
        if not has_next:
            break
        page += 1
    return all_cands[: config.max_threads] if config.max_threads else all_cands


def _discover_targets(
    config: JobConfig,
    fetcher: FiveChFetcher,
    checkpoint: Checkpoint,
    failures_path: Path,
) -> list[SearchCandidate]:
    if config.source in ("direct-thread", "realtime-thread"):
        cands = []
        for url in config.urls:
            key = parse_thread_url(url)
            cands.append(
                SearchCandidate(
                    title=key.thread_id,
                    thread_url=url,
                    thread_key=key,
                )
            )
        return cands
    if config.source == "search":
        return _collect_search_candidates(config, fetcher, checkpoint, failures_path)
    if config.source == "realtime-search":
        assert config.keyword is not None
        cands, has_next, status_err = parse_search_page(
            fetcher.fetch_html(build_search_url(config.keyword, page=1))
        )
        if status_err:
            raise FetchError(status_err)
        del has_next
        filtered = _filter_candidates(cands, config)
        return filtered[: config.max_threads] if config.max_threads else filtered
    if config.source == "board-list":
        assert config.server and config.board
        url = build_board_url(config.server, config.board)
        cands = parse_board_or_speed_page(fetcher.fetch_html(url), base_url=url)
        filtered = _filter_candidates(cands, config)
        return filtered[: config.max_threads] if config.max_threads else filtered
    if config.source == "speed":
        url = build_speed_url(config.scope)
        cands = parse_board_or_speed_page(fetcher.fetch_html(url), base_url="https://5ch.io")
        filtered = _filter_candidates(cands, config)
        return filtered[: config.max_threads] if config.max_threads else filtered
    if config.source == "retry-failures":
        assert config.failure_path
        failures = read_failures_jsonl(Path(config.failure_path))
        seen: set[str] = set()
        cands = []
        for f in failures:
            if not f.retryable or f.stage != "thread":
                continue
            key = f.thread_key or parse_thread_url(f.url)
            if key.key_str in seen:
                continue
            seen.add(key.key_str)
            cands.append(SearchCandidate(title=key.thread_id, thread_url=f.url, thread_key=key))
        return cands
    raise ValueError(f"Unsupported source: {config.source}")


def _save_checkpoint(
    checkpoint: Checkpoint,
    ckpt_path: Path,
    db: PostgresStorage | None,
) -> None:
    checkpoint.updated_at = utc_now()
    save_checkpoint_file(ckpt_path, checkpoint)
    if db is not None:
        db.save_checkpoint(checkpoint)


def _run_with_checkpoint(
    config: JobConfig,
    checkpoint: Checkpoint,
    *,
    fetcher: FiveChFetcher | None = None,
) -> JobReport:
    load_dotenv()
    started_at = utc_now()
    run_id = f"{started_at.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}"
    out_root = Path(config.output_dir) / checkpoint.job_id / run_id
    jsonl_path = out_root / f"threads_{started_at.strftime('%Y%m%d_%H%M%S')}.jsonl"
    failures_path = out_root / "failures.jsonl"
    ckpt_path = Path(config.output_dir) / checkpoint.job_id / "checkpoint.json"

    db: PostgresStorage | None = None
    if config.to_db:
        dsn = config.database_url or os.getenv("DATABASE_URL")
        if not dsn:
            raise ValueError("DATABASE_URL is required when to_db=True")
        db = PostgresStorage(dsn)
        db.ensure_schema()

    report = JobReport(
        job_id=checkpoint.job_id,
        run_id=run_id,
        source_type=config.source,
        status="running",
        jsonl_path=str(jsonl_path),
        failures_path=str(failures_path),
        started_at=started_at,
    )

    own_fetcher = fetcher is None
    client = fetcher or _make_fetcher(config)

    try:
        is_realtime = config.source in ("realtime-search", "realtime-thread")
        if is_realtime and checkpoint.realtime_deadline_at is None:
            if config.end_at is not None:
                checkpoint.realtime_deadline_at = (
                    config.end_at if config.end_at.tzinfo else config.end_at.replace(tzinfo=timezone.utc)
                )
            elif config.duration_seconds is not None:
                checkpoint.realtime_deadline_at = started_at + timedelta(seconds=config.duration_seconds)

        # ponytail: sequential loop for single-process polite scraping; add async pool only if needed
        while True:
            previous_page = checkpoint.last_page
            try:
                targets = _discover_targets(config, client, checkpoint, failures_path)
            except NetworkError as exc:
                append_jsonl(failures_path, FailureRecord(stage="search", url=exc.url, reason=str(exc)))
                report.failure_count += 1
                report.status = "Network_error"
                break
            report.discovered_count += len(targets)

            for cand in targets:
                key = cand.thread_key
                cursor = checkpoint.thread_cursors.get(key.key_str)
                if config.source not in ("realtime-search", "realtime-thread") and cursor is not None and config.thread_range != "incremental":
                    continue

                after_post = (cursor + 1) if (cursor is not None and (is_realtime or config.thread_range == "incremental")) else None
                target_url = build_thread_url(key, thread_range=config.thread_range, after_post=after_post)
                report.processed_count += 1

                try:
                    record = fetch_thread(
                        target_url,
                        thread_range=config.thread_range,
                        after_post=after_post,
                        fetcher=client,
                    )
                    if cand.ikioi is not None:
                        record.ikioi = cand.ikioi
                    if cand.board_name and not record.board_name:
                        record.board_name = cand.board_name
                    if cand.res_count is not None and record.res_count is None:
                        record.res_count = cand.res_count

                    # In incremental mode, keep only posts strictly newer than cursor
                    if after_post is not None:
                        record.posts = [p for p in record.posts if p.post_number >= after_post]

                    if record.posts or not is_realtime:
                        append_jsonl(jsonl_path, record)
                        if db is not None:
                            db.upsert_thread(record)
                            report.db_saved_threads += 1
                        report.success_count += 1

                    if record.posts:
                        max_num = max(p.post_number for p in record.posts)
                        checkpoint.thread_cursors[key.key_str] = max(cursor or 0, max_num)
                    elif cursor is None:
                        checkpoint.thread_cursors[key.key_str] = 0

                    _save_checkpoint(checkpoint, ckpt_path, db)
                except UnavailableError:
                    report.unavailable_count += 1
                except CaptchaDetectedError as exc:
                    append_jsonl(
                        failures_path,
                        FailureRecord(
                            stage="thread",
                            url=target_url,
                            thread_key=key,
                            reason=str(exc),
                            retryable=False,
                        ),
                    )
                    report.failure_count += 1
                    checkpoint.status = "stopped"
                    _save_checkpoint(checkpoint, ckpt_path, db)
                    report.status = "stopped"
                    report.finished_at = utc_now()
                    return report
                except (FetchError, ParseError) as exc:
                    append_jsonl(
                        failures_path,
                        FailureRecord(
                            stage="thread",
                            url=target_url,
                            thread_key=key,
                            reason=str(exc),
                            retryable=True,
                        ),
                    )
                    report.failure_count += 1

                    if isinstance(exc, NetworkError):
                        report.status = "Network_error"

            if not is_realtime or report.status == "Network_error":
                break
            deadline = checkpoint.realtime_deadline_at
            if deadline is None or utc_now() >= deadline:
                break
            remaining = (deadline - utc_now()).total_seconds()
            time.sleep(min(config.poll_interval_seconds, max(0.0, remaining)))
            if utc_now() >= deadline:
                break

        if report.status == "Network_error":
            checkpoint.last_page = previous_page
            checkpoint.status = "stopped"
        else:
            checkpoint.status = "completed"
            report.status = "completed"
        _save_checkpoint(checkpoint, ckpt_path, db)
        report.finished_at = utc_now()
        return report
    except Exception:
        checkpoint.status = "stopped"
        _save_checkpoint(checkpoint, ckpt_path, db)
        raise
    finally:
        if own_fetcher:
            client.close()


def run_job(config: JobConfig, *, fetcher: FiveChFetcher | None = None) -> JobReport:
    """Execute a new scraping job."""
    job_id = config.job_id or f"5ch-{config.source}-{utc_now().strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}"
    checkpoint = Checkpoint(
        job_id=job_id,
        source_type=config.source,
        status="running",
        config=config.model_copy(update={"job_id": job_id}),
    )
    return _run_with_checkpoint(checkpoint.config, checkpoint, fetcher=fetcher)


def resume_job(
    job_id: str,
    *,
    output_dir: str = "./outputs",
    database_url: str | None = None,
    fetcher: FiveChFetcher | None = None,
) -> JobReport:
    """Resume a previously stopped or interrupted job from checkpoint."""
    load_dotenv()
    ckpt_path = Path(output_dir) / job_id / "checkpoint.json"
    checkpoint = load_checkpoint_file(ckpt_path)
    if checkpoint is None and database_url:
        checkpoint = PostgresStorage(database_url).load_checkpoint(job_id)
    if checkpoint is None:
        raise FileNotFoundError(f"Checkpoint not found for job_id={job_id}")
    checkpoint.status = "running"
    return _run_with_checkpoint(checkpoint.config, checkpoint, fetcher=fetcher)


def retry_failures(
    failure_path: str | Path,
    *,
    output_dir: str = "./outputs",
    to_db: bool = False,
    database_url: str | None = None,
    fetcher: FiveChFetcher | None = None,
) -> JobReport:
    """Retry retryable thread failures from failures.jsonl."""
    config = JobConfig(
        source="retry-failures",
        failure_path=str(failure_path),
        output_dir=output_dir,
        to_db=to_db,
        database_url=database_url,
    )
    return run_job(config, fetcher=fetcher)
