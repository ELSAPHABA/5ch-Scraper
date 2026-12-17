"""CLI entrypoint for 5ch scraper."""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

from .api import resume_job, retry_failures, run_job
from .models import JobConfig
from .processor import (
    aggregate_timeseries,
    export_df,
    extract_reply_edges,
    load_posts_df,
    summarize_threads,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fivech-scraper", description="5ch scraper CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Run a new scraping job")
    run_p.add_argument(
        "--source",
        required=True,
        choices=[
            "direct-thread",
            "search",
            "board-list",
            "speed",
            "realtime-search",
            "realtime-thread",
        ],
    )
    run_p.add_argument("--job-id")
    run_p.add_argument("--url", action="append", default=[])
    run_p.add_argument("--keyword")
    run_p.add_argument("--server")
    run_p.add_argument("--board")
    run_p.add_argument("--scope", default="all")
    run_p.add_argument("--thread-range", default="all", choices=["all", "l50", "incremental"])
    run_p.add_argument("--page-start", type=int, default=1)
    run_p.add_argument("--page-end", type=int)
    run_p.add_argument("--max-threads", type=int)
    run_p.add_argument("--min-res-count", type=int)
    run_p.add_argument("--min-ikioi", type=int)
    run_p.add_argument("--boards", nargs="*", default=[])
    run_p.add_argument("--poll-interval", type=float, default=30.0)
    run_p.add_argument("--duration-seconds", type=int)
    run_p.add_argument("--end-at", type=datetime.fromisoformat)
    run_p.add_argument("--output-dir", default="./outputs")
    run_p.add_argument("--to-db", action="store_true")
    run_p.add_argument("--database-url")
    run_p.add_argument("--proxy-url")
    run_p.add_argument("--request-delay", type=float, default=1.5)
    run_p.add_argument("--no-scrapling-fallback", action="store_true")

    res_p = sub.add_parser("resume", help="Resume a job from checkpoint")
    res_p.add_argument("--job-id", required=True)
    res_p.add_argument("--output-dir", default="./outputs")
    res_p.add_argument("--database-url")

    ret_p = sub.add_parser("retry", help="Retry thread failures from failures.jsonl")
    ret_p.add_argument("--failure-path", required=True)
    ret_p.add_argument("--output-dir", default="./outputs")
    ret_p.add_argument("--to-db", action="store_true")
    ret_p.add_argument("--database-url")

    exp_p = sub.add_parser("export", help="Process JSONL/DB with Polars and export results")
    exp_p.add_argument("--input", required=True, help="Path to threads_*.jsonl or PostgreSQL URI")
    exp_p.add_argument("--format", default="parquet", choices=["parquet", "csv"])
    exp_p.add_argument("--out-dir", default="./processed")
    exp_p.add_argument("--every", default="1h", help="Timeseries bucket interval (e.g. 1h, 1d)")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "run":
        config = JobConfig(
            job_id=args.job_id,
            source=args.source,
            urls=args.url,
            keyword=args.keyword,
            server=args.server,
            board=args.board,
            scope=args.scope,
            thread_range=args.thread_range,
            page_start=args.page_start,
            page_end=args.page_end,
            max_threads=args.max_threads,
            min_res_count=args.min_res_count,
            min_ikioi=args.min_ikioi,
            boards=args.boards,
            poll_interval_seconds=args.poll_interval,
            duration_seconds=args.duration_seconds,
            end_at=args.end_at,
            output_dir=args.output_dir,
            to_db=args.to_db,
            database_url=args.database_url,
            proxy_url=args.proxy_url,
            request_delay=args.request_delay,
            use_scrapling_fallback=not args.no_scrapling_fallback,
        )
        report = run_job(config)
        print(json.dumps(report.model_dump(mode="json", exclude_none=False), ensure_ascii=False))
        return 0 if report.status == "completed" else 1

    if args.command == "resume":
        report = resume_job(args.job_id, output_dir=args.output_dir, database_url=args.database_url)
        print(json.dumps(report.model_dump(mode="json", exclude_none=False), ensure_ascii=False))
        return 0 if report.status == "completed" else 1

    if args.command == "retry":
        report = retry_failures(
            args.failure_path,
            output_dir=args.output_dir,
            to_db=args.to_db,
            database_url=args.database_url,
        )
        print(json.dumps(report.model_dump(mode="json", exclude_none=False), ensure_ascii=False))
        return 0 if report.status == "completed" else 1

    if args.command == "export":
        out_dir = Path(args.out_dir)
        ext = args.format
        df_posts = load_posts_df(args.input)
        paths = {
            "posts": str(export_df(df_posts, out_dir / f"posts.{ext}", fmt=ext)),
            "threads": str(export_df(summarize_threads(df_posts), out_dir / f"threads_summary.{ext}", fmt=ext)),
            "replies": str(export_df(extract_reply_edges(df_posts), out_dir / f"reply_edges.{ext}", fmt=ext)),
            "timeseries": str(
                export_df(aggregate_timeseries(df_posts, every=args.every), out_dir / f"timeseries.{ext}", fmt=ext)
            ),
        }
        print(json.dumps({"ok": True, "outputs": paths}, ensure_ascii=False))
        return 0

    return 2
