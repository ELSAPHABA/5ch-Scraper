"""Pydantic v2 data models for 5ch scraper."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ThreadKey(StrictModel):
    server: str
    board: str
    thread_id: str

    @property
    def key_str(self) -> str:
        return f"{self.server}/{self.board}/{self.thread_id}"


class SearchCandidate(StrictModel):
    position: int | None = None
    title: str
    thread_url: str
    thread_key: ThreadKey
    board_name: str | None = None
    board_url: str | None = None
    res_count: int | None = None
    ikioi: int | None = None


class PostItem(StrictModel):
    post_number: int = Field(ge=1)
    author_name: str | None = None
    author_raw: str | None = None
    mail: str | None = None
    user_id: str | None = None
    user_post_count: int | None = None
    created_at: datetime | None = None
    created_at_raw: str | None = None
    body_text: str
    body_html: str | None = None
    reply_to_ids: list[int] = Field(default_factory=list)
    external_urls: list[str] = Field(default_factory=list)


class ThreadRecord(StrictModel):
    schema_version: Literal["5ch.thread.v1"] = "5ch.thread.v1"
    site_id: Literal["5ch"] = "5ch"
    server: str
    board: str
    board_name: str | None = None
    thread_id: str
    title: str
    canonical_url: str
    res_count: int | None = None
    ikioi: int | None = None
    scraped_at: datetime = Field(default_factory=utc_now)
    posts: list[PostItem] = Field(default_factory=list)

    @property
    def key(self) -> ThreadKey:
        return ThreadKey(server=self.server, board=self.board, thread_id=self.thread_id)


class FailureRecord(StrictModel):
    stage: Literal["search", "thread", "storage"]
    url: str
    thread_key: ThreadKey | None = None
    reason: str
    retryable: bool = True
    occurred_at: datetime = Field(default_factory=utc_now)


SourceType = Literal[
    "direct-thread",
    "search",
    "board-list",
    "speed",
    "realtime-search",
    "realtime-thread",
    "retry-failures",
]


class JobConfig(StrictModel):
    job_id: str | None = None
    source: SourceType
    urls: list[str] = Field(default_factory=list)
    keyword: str | None = None
    server: str | None = None
    board: str | None = None
    scope: str = "all"
    thread_range: Literal["all", "l50", "incremental"] = "all"
    page_start: int = Field(default=1, ge=1)
    page_end: int | None = Field(default=None, ge=1)
    max_threads: int | None = Field(default=None, ge=1)
    min_res_count: int | None = Field(default=None, ge=0)
    min_ikioi: int | None = Field(default=None, ge=0)
    boards: list[str] = Field(default_factory=list)
    poll_interval_seconds: float = Field(default=30.0, gt=0)
    duration_seconds: int | None = Field(default=None, ge=1)
    end_at: datetime | None = None
    failure_path: str | None = None
    output_dir: str = "./outputs"
    to_db: bool = False
    database_url: str | None = None
    proxy_url: str | None = None
    request_delay: float = Field(default=1.5, ge=0)
    use_scrapling_fallback: bool = True

    @model_validator(mode="after")
    def validate_source_fields(self) -> JobConfig:
        if self.page_end is not None and self.page_end < self.page_start:
            raise ValueError("page_end must be >= page_start")
        if self.source in ("direct-thread", "realtime-thread") and not self.urls:
            raise ValueError(f"{self.source} requires at least one url")
        if self.source in ("search", "realtime-search") and not (self.keyword and self.keyword.strip()):
            raise ValueError(f"{self.source} requires keyword")
        if self.source == "board-list" and not (self.server and self.board):
            raise ValueError("board-list requires server and board")
        if self.source == "retry-failures" and not self.failure_path:
            raise ValueError("retry-failures requires failure_path")
        if self.source in ("realtime-search", "realtime-thread"):
            if (self.duration_seconds is None) == (self.end_at is None):
                raise ValueError("realtime source requires exactly one of duration_seconds or end_at")
        return self


class Checkpoint(StrictModel):
    job_id: str
    source_type: SourceType
    status: Literal["running", "stopped", "completed"] = "running"
    config: JobConfig
    last_page: int = 0
    thread_cursors: dict[str, int] = Field(default_factory=dict)
    realtime_deadline_at: datetime | None = None
    updated_at: datetime = Field(default_factory=utc_now)


class JobReport(StrictModel):
    job_id: str
    run_id: str
    source_type: SourceType
    status: Literal["running", "stopped", "completed", "Network_error"]
    discovered_count: int = 0
    processed_count: int = 0
    success_count: int = 0
    failure_count: int = 0
    unavailable_count: int = 0
    jsonl_path: str | None = None
    failures_path: str | None = None
    db_saved_threads: int = 0
    started_at: datetime
    finished_at: datetime = Field(default_factory=utc_now)
