from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fivech_scraper.api import resume_job, retry_failures, run_job
from fivech_scraper.fetcher import FiveChFetcher
from fivech_scraper.models import FailureRecord, JobConfig, ThreadKey
from fivech_scraper.processor import (
    aggregate_timeseries,
    extract_reply_edges,
    load_posts_df,
    summarize_threads,
)
from fivech_scraper.storage import append_jsonl, load_checkpoint_file
from tests.test_parser import THREAD_HTML


def test_run_job_and_incremental_resume(tmp_path: Path) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, text=THREAD_HTML)

    fetcher = FiveChFetcher(request_delay=0, client=httpx.Client(transport=httpx.MockTransport(handler)))
    cfg = JobConfig(
        job_id="test-job-1",
        source="direct-thread",
        urls=["https://krsw.5ch.io/test/read.cgi/gamesm/1797219921/"],
        thread_range="incremental",
        output_dir=str(tmp_path),
    )
    report = run_job(cfg, fetcher=fetcher)
    assert report.status == "completed"
    assert report.success_count == 1
    assert Path(report.jsonl_path).exists()

    ckpt = load_checkpoint_file(tmp_path / "test-job-1" / "checkpoint.json")
    assert ckpt is not None
    assert ckpt.thread_cursors["krsw/gamesm/1797219921"] == 261

    # Resuming in incremental mode should request /262-n
    report2 = resume_job("test-job-1", output_dir=str(tmp_path), fetcher=fetcher)
    assert report2.status == "completed"
    assert calls[-1].endswith("/262-n")


def test_retry_failures(tmp_path: Path) -> None:
    fail_file = tmp_path / "failures.jsonl"
    append_jsonl(
        fail_file,
        FailureRecord(
            stage="thread",
            url="https://krsw.5ch.io/test/read.cgi/gamesm/1797219921/",
            thread_key=ThreadKey(server="krsw", board="gamesm", thread_id="1797219921"),
            reason="timeout",
            retryable=True,
        ),
    )
    fetcher = FiveChFetcher(
        request_delay=0,
        client=httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, text=THREAD_HTML))),
    )
    report = retry_failures(fail_file, output_dir=str(tmp_path), fetcher=fetcher)
    assert report.status == "completed"
    assert report.success_count == 1


@pytest.mark.skipif(importlib.util.find_spec("polars") is None, reason="polars not installed")
def test_polars_pipeline_from_jsonl(tmp_path: Path) -> None:
    fetcher = FiveChFetcher(
        request_delay=0,
        client=httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, text=THREAD_HTML))),
    )
    report = run_job(
        JobConfig(
            source="direct-thread",
            urls=["https://krsw.5ch.io/test/read.cgi/gamesm/1797219921/"],
            output_dir=str(tmp_path),
        ),
        fetcher=fetcher,
    )
    df_posts = load_posts_df(report.jsonl_path)
    assert len(df_posts) == 2
    assert summarize_threads(df_posts)["post_count"][0] == 2
    assert len(extract_reply_edges(df_posts)) == 4
    assert len(aggregate_timeseries(df_posts, every="1d")) >= 1
