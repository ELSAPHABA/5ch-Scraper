"""Polars data loading, normalization, and aggregation pipeline."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    import polars as pl


def _pl():
    try:
        import polars as pl
    except ImportError as exc:
        raise RuntimeError("polars is required for data processing (pip install polars)") from exc
    return pl


def threads_to_posts_df(df_threads: pl.DataFrame) -> pl.DataFrame:
    """Flatten ThreadRecord DataFrame (from JSONL) into one row per post."""
    pl = _pl()
    if df_threads.is_empty():
        return pl.DataFrame()
    df = (
        df_threads.select(["server", "board", "board_name", "thread_id", "title", "ikioi", "posts"])
        .explode("posts")
        .filter(pl.col("posts").is_not_null())
        .unnest("posts")
    )
    if "created_at" in df.columns and df.schema["created_at"] == pl.Utf8:
        df = df.with_columns(
            pl.col("created_at")
            .str.to_datetime(format="%Y-%m-%dT%H:%M:%S%.f%z", strict=False)
            .dt.convert_time_zone("Asia/Tokyo")
            .alias("created_at")
        )
    return df


def load_posts_df(source: Path | str) -> pl.DataFrame:
    """Load posts DataFrame from a JSONL file or PostgreSQL URI."""
    pl = _pl()
    src_str = str(source)
    if src_str.startswith(("postgresql://", "postgres://")):
        query = """
            SELECT p.*, t.board_name, t.title, t.ikioi
            FROM fivech.posts p
            JOIN fivech.threads t
              ON p.server = t.server AND p.board = t.board AND p.thread_id = t.thread_id
        """
        return pl.read_database_uri(query, uri=src_str)
    return threads_to_posts_df(pl.read_ndjson(Path(source)))


def summarize_threads(df_posts: pl.DataFrame) -> pl.DataFrame:
    pl = _pl()
    if df_posts.is_empty():
        return pl.DataFrame()
    return (
        df_posts.group_by(["server", "board", "thread_id", "title"])
        .agg(
            pl.len().alias("post_count"),
            pl.col("user_id").drop_nulls().n_unique().alias("unique_user_ids"),
            pl.col("created_at").min().alias("first_post_at"),
            pl.col("created_at").max().alias("last_post_at"),
            pl.col("body_text").str.len_chars().mean().alias("avg_body_chars"),
            (pl.col("external_urls").list.len() > 0).mean().alias("external_url_ratio"),
        )
        .sort("post_count", descending=True)
    )


def extract_reply_edges(df_posts: pl.DataFrame) -> pl.DataFrame:
    pl = _pl()
    if df_posts.is_empty():
        return pl.DataFrame()
    return (
        df_posts.select(
            "server",
            "board",
            "thread_id",
            pl.col("post_number").alias("source_post"),
            pl.col("reply_to_ids").alias("target_post"),
        )
        .explode("target_post")
        .filter(pl.col("target_post").is_not_null())
    )


def aggregate_timeseries(df_posts: pl.DataFrame, every: str = "1h") -> pl.DataFrame:
    pl = _pl()
    if df_posts.is_empty() or df_posts.schema.get("created_at") == pl.Null:
        return pl.DataFrame()
    return (
        df_posts.filter(pl.col("created_at").is_not_null())
        .with_columns(pl.col("created_at").dt.truncate(every).alias("bucket"))
        .group_by(["board", "bucket"])
        .agg(
            pl.len().alias("post_count"),
            pl.col("user_id").drop_nulls().n_unique().alias("unique_users"),
        )
        .sort(["board", "bucket"])
    )


def export_df(
    df: pl.DataFrame,
    out_path: Path,
    fmt: Literal["parquet", "csv"] = "parquet",
) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "parquet":
        df.write_parquet(out_path)
    else:
        df.write_csv(out_path, include_bom=True)
    return out_path
