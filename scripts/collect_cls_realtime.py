"""Run the dedicated CLS polling worker until stopped."""
import argparse
from threading import Event
import signal
from time import monotonic, time

import psycopg

from backend.app.collectors.cls.client import CLSClient
from backend.app.collectors.cls.realtime import LOCK, collect_round
from backend.app.core.config import realtime_settings
from scripts.local_db import connect


def main():
    parser = argparse.ArgumentParser(description="财联社实时增量采集并提交 PostgreSQL")
    parser.add_argument("--once", action="store_true", help="只执行一轮")
    args = parser.parse_args()
    interval, count = realtime_settings()
    stopped = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stopped.set())
    print(f"财联社实时采集，每 {interval:g} 秒一轮，每栏 {count} 条", flush=True)
    while not stopped.is_set():
        try:
            with connect("castor_app") as db, CLSClient() as client:
                with db.transaction():
                    if not db.execute("SELECT pg_try_advisory_lock(%s)", (LOCK,)).fetchone()[0]:
                        raise SystemExit("已有财联社实时采集进程")
                cache = {}
                while not stopped.is_set():
                    start = monotonic()
                    status = collect_round(db, client, cache, int(time()), interval, count)
                    if args.once:
                        return 0 if status["ok"] else 1
                    remaining = max(0, start + interval - monotonic())
                    stopped.wait(remaining if status["ok"] else max(remaining, interval))
        except psycopg.Error as exc:
            print(f"采集数据库连接或事务异常，稍后重试：{exc}", flush=True)
            if args.once:
                return 1
            stopped.wait(interval)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
