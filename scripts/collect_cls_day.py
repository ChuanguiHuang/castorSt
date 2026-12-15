"""One closed Shanghai day only. No scheduler, realtime cursors or automatic range expansion."""

import argparse
from collections import Counter
from datetime import date, datetime
import hashlib
from io import BytesIO
import json
import os
from tempfile import NamedTemporaryFile
from time import perf_counter
from uuid import uuid4

from psycopg.types.json import Jsonb

from backend.app.archive.parquet import daily_table, write_checked
from backend.app.collectors.cls.client import CLSClient
from backend.app.collectors.cls.historical import SHANGHAI, day_pages
from backend.app.collectors.cls.history_run import pending_history_items
from backend.app.core.config import data_root
from backend.app.database.news import save_page
from scripts.local_db import connect


def collect_day(db, client, day, *, commit=False):
    if day >= datetime.now(SHANGHAI).date():
        raise ValueError("试采仅支持已经结束的北京时间自然日")
    path = data_root() / "parquet" / "cls" / day.strftime("%Y/%m/%Y%m%d.parquet")
    if commit and path.exists():
        raise FileExistsError(f"已存在日归档，停止以免覆盖 {path}")
    with db.transaction():
        if commit and pending_history_items(db, day, day):
            raise ValueError(f"{day} 有历史异常记录待补拉，暂不发布日归档")
        channels = db.execute("""
            SELECT channel_code, request_category FROM news.channels
            WHERE is_active ORDER BY display_order
        """).fetchall()
    if len(channels) != 7:
        raise RuntimeError("请先核对七个启用的财联社栏目")
    batch = uuid4()
    pages, latencies, sizes = [], [], []
    counts = {}
    started = perf_counter()
    for code, category in channels:
        counts[code] = 0
        for page, elapsed, size in day_pages(client, code, category, day):
            pages.append(page)
            latencies.append(round(elapsed, 5))
            sizes.append(size)
            counts[code] += len(page.rows)
    fetched = perf_counter()
    expected = {("cls:" + str(r["id"]), p.channel) for p in pages for r in p.rows}
    if not expected:
        raise RuntimeError("所有栏目均为空，跳过发布")
    with db.transaction(force_rollback=not commit):
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        for page in pages:
            result = save_page(db, page, batch, mode="historical")
            if result.status != "success":
                errors = db.execute("""
                    SELECT error_message FROM system.rejected_items WHERE task_id=%s LIMIT 3
                """, (result.task_id,)).fetchall()
                raise ValueError(f"{page.channel} 异常记录 {result.rejected} 条，整日回滚 {errors}")
        db.execute("SET CONSTRAINTS ALL IMMEDIATE")
        written = perf_counter()
        table = daily_table(db, day)
        actual = {(key, channel) for key, codes in zip(table["news_key"].to_pylist(),
                                                     table["source_channels"].to_pylist())
                  for channel in codes}
        if not expected.issubset(actual):
            raise ValueError("数据库缺少本批次的栏目关联")
        output = BytesIO()
        write_checked(table, output)
        payload = output.getvalue()
        digest = hashlib.sha256(payload).hexdigest()
        observations = sum(len(v) for v in table["observations"])
        if commit:
            archive_id = db.execute("""
                INSERT INTO system.archive_tasks
                    (publish_date, archive_version, schema_version, snapshot_at, file_path, file_size,
                     file_hash, article_count, observation_count, channel_counts, status)
                SELECT %s, coalesce(max(archive_version), 0)+1, 'cls-70-v1', now(), %s, %s,
                       %s, %s, %s, %s, 'running' FROM system.archive_tasks WHERE publish_date=%s
                RETURNING archive_id
            """, (day, str(path), len(payload), digest, table.num_rows, observations,
                  Jsonb(dict(Counter(c for _, c in actual))), day)).fetchone()[0]
    if commit:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=path.parent) as temporary:
                temporary.write(payload)
                temporary.flush()
                os.fsync(temporary.fileno())
                temporary.seek(0)
                if hashlib.sha256(temporary.read()).hexdigest() != digest:
                    raise IOError("落盘文件校验失败")
                os.link(temporary.name, path)
        except OSError as exc:
            with db.transaction():
                db.execute("""
                    UPDATE system.archive_tasks SET status='failed', finished_at=clock_timestamp(),
                        validation_result=%s WHERE archive_id=%s
                """, (Jsonb({"error": str(exc)}), archive_id))
            raise
        with db.transaction():
            db.execute("""
                UPDATE system.archive_tasks SET status='success', finished_at=clock_timestamp(),
                    validation_result=%s WHERE archive_id=%s
            """, (Jsonb({"batch": str(batch), "round_trip": True, "sha256": True}), archive_id))
    finished = perf_counter()
    return dict(day=day.isoformat(), batch=str(batch), counts=counts, unique=len({k for k, _ in expected}),
                observations=observations, retries=sum(p.retries for p in pages), sizes=sizes,
                latencies=latencies, fetch_s=round(fetched-started, 4), db_s=round(written-fetched, 4),
                archive_s=round(finished-written, 4), wall=round(finished-started, 4),
                archive_rows=table.num_rows, columns=table.num_columns, bytes=len(payload),
                sha256=digest, path=str(path) if commit else None, committed=commit)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="财联社单日试采与 70 列 Parquet 校验")
    parser.add_argument("day", type=date.fromisoformat, help="北京时间日期 YYYY-MM-DD")
    parser.add_argument("--commit", action="store_true", help="保留当天新闻和 Parquet，默认仅验证")
    args = parser.parse_args()
    with connect("castor_app") as connection, CLSClient() as client:
        print(json.dumps(collect_day(connection, client, args.day, commit=args.commit), ensure_ascii=False))
