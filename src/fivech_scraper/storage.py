"""JSONL, atomic checkpoint, and PostgreSQL storage."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from .models import Checkpoint, FailureRecord, ThreadRecord

POSTGRES_DDL = """
CREATE SCHEMA IF NOT EXISTS fivech;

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

CREATE TABLE IF NOT EXISTS fivech.checkpoints (
    job_id          VARCHAR(128) PRIMARY KEY,
    source_type     VARCHAR(32)  NOT NULL,
    status          VARCHAR(16)  NOT NULL CHECK (status IN ('running', 'stopped', 'completed')),
    config_json     JSONB        NOT NULL,
    progress_json   JSONB        NOT NULL,
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
"""


def append_jsonl(path: Path, record: BaseModel) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record.model_dump(mode="json", exclude_none=False), ensure_ascii=False)
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(line + "\n")


def read_failures_jsonl(path: Path) -> list[FailureRecord]:
    if not path.exists():
        return []
    records: list[FailureRecord] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(FailureRecord.model_validate_json(line))
    return records


def save_checkpoint_file(path: Path, checkpoint: Checkpoint) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    payload = json.dumps(checkpoint.model_dump(mode="json", exclude_none=False), ensure_ascii=False, indent=2)
    with tmp.open("w", encoding="utf-8", newline="\n") as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def load_checkpoint_file(path: Path) -> Checkpoint | None:
    if not path.exists():
        return None
    return Checkpoint.model_validate_json(path.read_text(encoding="utf-8"))


class PostgresStorage:
    """Optional PostgreSQL persistence for threads, posts, and checkpoints."""

    def __init__(self, dsn: str) -> None:
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError("psycopg is required for PostgreSQL storage (pip install .[postgres])") from exc
        self._psycopg = psycopg
        self.dsn = dsn

    def ensure_schema(self) -> None:
        with self._psycopg.connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(POSTGRES_DDL)
            conn.commit()

    def upsert_thread(self, record: ThreadRecord) -> None:
        dated = [p.created_at for p in record.posts if p.created_at is not None]
        first_post_at = min(dated) if dated else None
        last_post_at = max(dated) if dated else None

        with self._psycopg.connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO fivech.threads (
                        server, board, thread_id, board_name, title, canonical_url,
                        res_count, ikioi, first_post_at, last_post_at, scraped_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (server, board, thread_id) DO UPDATE SET
                        board_name = COALESCE(EXCLUDED.board_name, fivech.threads.board_name),
                        title = EXCLUDED.title,
                        res_count = GREATEST(COALESCE(fivech.threads.res_count, 0), COALESCE(EXCLUDED.res_count, 0)),
                        ikioi = COALESCE(EXCLUDED.ikioi, fivech.threads.ikioi),
                        first_post_at = COALESCE(fivech.threads.first_post_at, EXCLUDED.first_post_at),
                        last_post_at = GREATEST(fivech.threads.last_post_at, EXCLUDED.last_post_at),
                        scraped_at = EXCLUDED.scraped_at
                    """,
                    (
                        record.server,
                        record.board,
                        record.thread_id,
                        record.board_name,
                        record.title,
                        record.canonical_url,
                        record.res_count,
                        record.ikioi,
                        first_post_at,
                        last_post_at,
                        record.scraped_at,
                    ),
                )
                if record.posts:
                    rows = [
                        (
                            record.server,
                            record.board,
                            record.thread_id,
                            p.post_number,
                            p.author_name,
                            p.author_raw,
                            p.mail,
                            p.user_id,
                            p.user_post_count,
                            p.created_at,
                            p.created_at_raw,
                            p.body_text,
                            p.body_html,
                            p.reply_to_ids,
                            p.external_urls,
                            record.scraped_at,
                        )
                        for p in record.posts
                    ]
                    cur.executemany(
                        """
                        INSERT INTO fivech.posts (
                            server, board, thread_id, post_number,
                            author_name, author_raw, mail, user_id, user_post_count,
                            created_at, created_at_raw, body_text, body_html,
                            reply_to_ids, external_urls, scraped_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (server, board, thread_id, post_number) DO UPDATE SET
                            author_name = EXCLUDED.author_name,
                            author_raw = EXCLUDED.author_raw,
                            user_post_count = COALESCE(EXCLUDED.user_post_count, fivech.posts.user_post_count),
                            body_text = EXCLUDED.body_text,
                            body_html = EXCLUDED.body_html,
                            reply_to_ids = EXCLUDED.reply_to_ids,
                            external_urls = EXCLUDED.external_urls,
                            scraped_at = EXCLUDED.scraped_at
                        """,
                        rows,
                    )
            conn.commit()

    def save_checkpoint(self, checkpoint: Checkpoint) -> None:
        progress: dict[str, Any] = {
            "last_page": checkpoint.last_page,
            "thread_cursors": checkpoint.thread_cursors,
            "realtime_deadline_at": (
                checkpoint.realtime_deadline_at.isoformat() if checkpoint.realtime_deadline_at else None
            ),
        }
        with self._psycopg.connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO fivech.checkpoints (job_id, source_type, status, config_json, progress_json, updated_at)
                    VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s)
                    ON CONFLICT (job_id) DO UPDATE SET
                        status = EXCLUDED.status,
                        config_json = EXCLUDED.config_json,
                        progress_json = EXCLUDED.progress_json,
                        updated_at = EXCLUDED.updated_at
                    """,
                    (
                        checkpoint.job_id,
                        checkpoint.source_type,
                        checkpoint.status,
                        json.dumps(checkpoint.config.model_dump(mode="json", exclude_none=False)),
                        json.dumps(progress),
                        checkpoint.updated_at,
                    ),
                )
            conn.commit()

    def load_checkpoint(self, job_id: str) -> Checkpoint | None:
        with self._psycopg.connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status, config_json, progress_json, updated_at FROM fivech.checkpoints WHERE job_id = %s",
                    (job_id,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                status, config_json, progress_json, updated_at = row
                return Checkpoint.model_validate(
                    {
                        "job_id": job_id,
                        "source_type": config_json["source"],
                        "status": status,
                        "config": config_json,
                        "last_page": progress_json.get("last_page", 0),
                        "thread_cursors": progress_json.get("thread_cursors", {}),
                        "realtime_deadline_at": progress_json.get("realtime_deadline_at"),
                        "updated_at": updated_at,
                    }
                )
