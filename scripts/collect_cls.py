"""Fetch one small page per active channel. No polling or checkpoint movement."""

import argparse
from datetime import datetime
import time
from uuid import uuid4
from zoneinfo import ZoneInfo

from backend.app.collectors.cls.client import CLSClient, MAX_COUNT
from backend.app.database.news import save_page
from scripts.local_db import connect


def sample(db, client, last_time, count, *, commit=False):
    with db.transaction():
        channels = db.execute("""
            SELECT channel_code, request_category FROM news.channels
            WHERE is_active ORDER BY display_order
        """).fetchall()
    if not channels:
        raise RuntimeError("没有启用的新闻栏目")

    pages = [client.fetch_page(code, category, last_time, count) for code, category in channels]
    batch_id = uuid4()
    keys = set()
    success = True
    with db.transaction(force_rollback=not commit):
        for page in pages:
            result = save_page(db, page, batch_id)
            keys.update(result.keys)
            success &= result.status == "success"
            print(f"{page.channel:12} {result.status:8} 原始 {len(page.rows):2}  "
                  f"新增观测 {result.observations:2}  异常 {result.rejected:2}", page.error or "")
        # Exercise deferred foreign keys even in rollback mode.
        db.execute("SET CONSTRAINTS ALL IMMEDIATE")
    print(f"批次 {batch_id}  栏目 {len(pages)}  原始 {sum(len(p.rows) for p in pages)}  "
          f"独立新闻 {len(keys)}  {'已提交' if commit else '验证后已回滚'}")
    return success


def main():
    parser = argparse.ArgumentParser(description="财联社单页采集验证，默认检查入库后回滚")
    parser.add_argument("--count", type=int, default=10, help="每栏目 1 至 50 条，默认 10")
    parser.add_argument("--before", type=datetime.fromisoformat,
                        help="发布时刻上界（不含），默认当前时间，无时区时按北京时间")
    parser.add_argument("--commit", action="store_true", help="将样本、任务和异常记录保留在本机数据库")
    args = parser.parse_args()
    if not 1 <= args.count <= MAX_COUNT:
        parser.error("每栏目数量必须在 1 至 50 之间")
    before = args.before
    if before and before.tzinfo is None:
        before = before.replace(tzinfo=ZoneInfo("Asia/Shanghai"))
    last_time = int(before.timestamp() if before else time.time())
    if last_time <= 0:
        parser.error("时间上界必须晚于 Unix 纪元")
    with connect("castor_app") as db, CLSClient() as client:
        if not sample(db, client, last_time, args.count, commit=args.commit):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
