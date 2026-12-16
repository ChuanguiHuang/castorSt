"""Single-writer, Asia/Shanghai day schedule for the local terminal demo."""
import json
import math
from datetime import time

from backend.app.collectors.ths.archive import POOLS, archive, directory
from backend.app.collectors.ths.client import DataError
from backend.app.collectors.ths.market import watchlist_config


CLOSE_START = time(15, 5)


def interval(env, key, default):
    value = float(env.get(key, default))
    if not math.isfinite(value) or value < 1:
        raise ValueError(f"{key} 至少为 1 秒")
    return value


def market_open(t):
    return time(9, 30) <= t <= time(11, 30) or time(13) <= t < time(15)


class Scheduler:
    def __init__(self, client, market, root, env):
        self.client, self.market, self.root = client, market, root
        self.quote_interval = interval(env, "CASTOR_THS_QUOTE_INTERVAL", 3)
        self.pool_interval = interval(env, "CASTOR_THS_POOL_INTERVAL", 60)
        self.day = None

    def reset(self, day):
        self.day = day
        self.next_quote = self.next_pool = 0
        self.was_open = False
        self.closed = set()
        self.disk_slot = None
        self.archive_slot = None
        self.archive_files = {}
        self.archived = False

    def collect(self, kind, day):
        try:
            if kind == "quotes":
                codes, etfs = watchlist_config(self.root / "config/watchlist.json")
                prices = self.client.quotes(codes, self.market.quotes(day), etfs=etfs)
                return self.market.save_quotes(day, codes, prices)
            return self.market.save_pool(kind, day, self.client.pool(kind, day))
        except (ValueError, OSError, KeyError, TypeError) as exc:
            message = str(exc) if isinstance(exc, DataError) else type(exc).__name__
            self.market.failure(kind, day, message)
            print(f"{kind} 更新失败，保留原数据：{message}", flush=True)
            return False

    def close(self, now):
        day = now.date()
        slot = (now.hour * 60 + now.minute - CLOSE_START.hour * 60 - CLOSE_START.minute) // 30
        if slot == self.archive_slot:
            return {}
        # Keep disk archives independent of Redis and retry only missing files.
        if not self.archived and self.disk_slot != slot:
            report = archive(self.client, self.root, day)
            self.disk_slot = slot
            self.archive_files = report["files"]
            self.archived = report["complete"]
            print("盘后任务", report["trade_date"], list(self.archive_files), report["errors"], flush=True)
        updates = {}
        if "quotes" not in self.closed:
            updates["quotes"] = self.collect("quotes", day)
        for kind in POOLS:
            if kind not in self.closed and kind in self.archive_files:
                # Publish the exact validated closing pool, without a second upstream request.
                path = directory(self.root, day) / (kind + ".json")
                updates[kind] = self.market.save_pool(kind, day, json.loads(path.read_bytes()))
        self.closed.update(kind for kind, ok in updates.items() if ok)
        self.archive_slot = slot
        return updates

    def tick(self, now, *, force=False):
        day, t, ts = now.date(), now.time(), now.timestamp()
        if day != self.day:
            self.reset(day)
        if t >= CLOSE_START and not force:
            return self.close(now)
        active = market_open(t)
        if active and not self.was_open:
            self.next_quote = self.next_pool = 0
        self.was_open = active
        updates = {}
        manual = force and t >= time(9, 30)
        if manual or (active and ts >= self.next_quote):
            updates["quotes"] = self.collect("quotes", day)
            self.next_quote = ts + self.quote_interval
        if manual or (active and ts >= self.next_pool):
            for kind in POOLS:
                updates[kind] = self.collect(kind, day)
            self.next_pool = ts + self.pool_interval
        return updates
