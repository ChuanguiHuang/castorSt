"""Check and publish completed historical days without overwriting an existing file."""

from collections import Counter
import hashlib
import os
from tempfile import NamedTemporaryFile

import pyarrow.parquet as pq
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .parquet import daily_table, write_checked
from ..collectors.cls.historical import day_bounds
from ..core.config import data_root


def archive_path(day):
    return data_root() / "parquet" / "cls" / day.strftime("%Y/%m/%Y%m%d.parquet")


def archives(db, start, end):
    with db.cursor(row_factory=dict_row) as cur:
        cur.execute("""
            SELECT DISTINCT ON (publish_date) * FROM system.archive_tasks
            WHERE publish_date BETWEEN %s AND %s
            ORDER BY publish_date, archive_version DESC
        """, (start, end))
        return {row["publish_date"]: row for row in cur}


def checksum(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _counts(db, day, table):
    links = {(key, code) for key, codes in zip(table["news_key"].to_pylist(),
                                               table["source_channels"].to_pylist())
             for code in codes}
    actual = db.execute("""
        SELECT a.news_key, c.channel_code FROM news.articles a
        JOIN news.article_channels c USING (news_key)
        WHERE a.source='cls' AND a.published_at >= to_timestamp(%s)
          AND a.published_at < to_timestamp(%s)
    """, day_bounds(day)).fetchall()
    if links != set(actual):
        raise ValueError("栏目关系和原始观测不一致")
    counts = dict(Counter(code for _, code in links))
    if not counts.get("all"):
        raise ValueError("全部栏目当天无新闻，待复查")
    return counts, sum(len(obs) for obs in table["observations"])


def verify_day(db, day, record, *, deep=True):
    path = archive_path(day)
    if not record or record["status"] != "success":
        raise ValueError((record or {}).get("error_message") or "缺少成功归档记录")
    if not path.is_file():
        raise ValueError("归档文件缺失")
    if path.stat().st_size != record["file_size"] or checksum(path) != record["file_hash"]:
        raise ValueError("归档文件大小或 SHA-256 不一致")
    if deep:
        table = daily_table(db, day)
        counts, observations = _counts(db, day, table)
        if (counts != record["channel_counts"] or observations != record["observation_count"]
                or table.num_rows != record["article_count"]):
            raise ValueError("归档统计与数据库不一致")
        if not pq.ParquetFile(path).read().equals(table):
            raise ValueError("文件与数据库的 70 列数据不一致")


def publish_day(db, day, batch, *, previous=None):
    """Caller holds the writer lock. A file left by an interrupted commit is rechecked."""
    path = archive_path(day)
    table = daily_table(db, day)
    counts, observations = _counts(db, day, table)
    if previous and (previous["article_count"] != table.num_rows
                     or previous["observation_count"] != observations
                     or previous["channel_counts"] != counts):
        raise ValueError(f"{day} 数据库记录数量已变，暂停恢复缺失文件")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if not pq.ParquetFile(path).read().equals(table):
            raise ValueError("已存在内容不同的归档，保留原文件")
    else:
        with NamedTemporaryFile(dir=path.parent) as tmp:
            write_checked(table, tmp.name)
            os.fsync(tmp.fileno())
            if previous and checksum(tmp.name) != previous["file_hash"]:
                raise ValueError(f"{day} 重建结果与原归档哈希不一致，暂停恢复")
            os.link(tmp.name, path)
    digest = checksum(path)
    db.execute("""
        INSERT INTO system.archive_tasks
            (publish_date, archive_version, schema_version, snapshot_at, file_path, file_size,
             file_hash, article_count, observation_count, channel_counts, status,
             validation_result, finished_at)
        SELECT %s, coalesce(max(archive_version),0)+1, 'cls-70-v1', now(), %s, %s, %s,
               %s, %s, %s, 'success', %s, clock_timestamp()
        FROM system.archive_tasks WHERE publish_date=%s
    """, (day, str(path), path.stat().st_size, digest, table.num_rows, observations, Jsonb(counts),
          Jsonb({"batch": str(batch), "round_trip": True, "sha256": True}), day))
    return table.num_rows


def archive_failure(db, day, batch, error):
    db.execute("""
        INSERT INTO system.archive_tasks
            (publish_date, archive_version, schema_version, snapshot_at, status,
             validation_result, error_message, finished_at)
        SELECT %s, coalesce(max(archive_version),0)+1, 'cls-70-v1', now(), 'failed',
               %s, %s, clock_timestamp()
        FROM system.archive_tasks WHERE publish_date=%s
    """, (day, Jsonb({"batch": str(batch)}), str(error), day))
