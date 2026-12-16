"""Redis holds the only live market state. Each payload expires at Shanghai midnight."""
import json
import math
import os
import re
import secrets
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import dotenv_values
from redis import Redis

from backend.app.core.config import ROOT, data_root


SH = ZoneInfo("Asia/Shanghai")
PASSWORD = ROOT / ".secrets/ths_redis"
CODE = re.compile(r"[0-9]{6}\.(SH|SZ|BJ)")


def prepare():
    PASSWORD.parent.mkdir(mode=0o700, exist_ok=True)
    for secret in (PASSWORD, PASSWORD.with_name("ths_reader")):
        if not secret.exists():
            with os.fdopen(os.open(secret, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
                out.write(secrets.token_hex(32) + "\n")
    path = data_root() / "config/watchlist.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open("x") as out:
            out.write('{"stocks": ["600519.SH", "000001.SZ", "300750.SZ"]}\n')
    return path


def watchlist_config(path: Path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("stocks"), list):
        raise ValueError("自选配置需要 stocks 列表")
    codes = []
    for value in data["stocks"]:
        code = value.strip().upper() if isinstance(value, str) else ""
        if not CODE.fullmatch(code):
            raise ValueError("请配置完整的六位证券代码和交易所后缀")
        codes.append(code)
    codes = list(dict.fromkeys(codes))
    etfs = data.get("etfs", {})
    if (not isinstance(etfs, dict) or not etfs.keys() <= set(codes)
            or any(not isinstance(name, str) or not name.strip() for name in etfs.values())):
        raise ValueError("etfs 需要包含自选中的 ETF 代码和名称")
    return codes, etfs


def codes_from(path: Path):
    return watchlist_config(path)[0]


def settings():
    return {**dotenv_values(ROOT / ".env", interpolate=False), **os.environ}


def connect(env):
    return Redis(host="127.0.0.1", port=int(env.get("CASTOR_THS_REDIS_PORT", "16379")),
                 password=PASSWORD.read_text().strip(), socket_timeout=3,
                 socket_connect_timeout=2, decode_responses=True, protocol=2)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def expiry(day):
    return int(datetime.combine(day + timedelta(days=1), time.min, SH).timestamp())


def quote_minute(row):
    """Minute of the Shanghai day. The after-close refresh belongs at 15:00."""
    if not row.get("source_time") or not row.get("volume"):
        return None
    stamp = datetime.fromtimestamp(row["source_time"] / 1000, SH)
    minute = stamp.hour * 60 + stamp.minute
    if 570 <= minute <= 690 or minute >= 780:
        return min(minute, 900)
    return None


class Market:
    def __init__(self, db, prefix="market"):
        self.db = db
        self.prefix = prefix

    def key(self, kind, day):
        return f"{self.prefix}:{kind}:{day:%Y%m%d}"

    def status(self, pipe, kind, day, state, **fields):
        group = "quotes" if kind == "quotes" else "pools"
        key = f"{self.prefix}:status:{group}"
        pipe.hset(key, kind, encode(dict(day=day.isoformat(), at=datetime.now(SH).isoformat(),
                                        state=state, **fields)))
        pipe.expireat(key, expiry(day))

    def failure(self, kind, day, error):
        with self.db.pipeline() as pipe:
            self.status(pipe, kind, day, "error", error=error)
            pipe.execute()

    def quotes(self, day):
        return {k: json.loads(v) for k, v in self.db.hgetall(self.key("quotes", day)).items()}

    def intraday(self, day, codes):
        with self.db.pipeline(transaction=False) as pipe:
            for code in codes:
                pipe.hgetall(f"{self.key('intraday', day)}:{code}")
            results = pipe.execute()
        return {code: sorted((int(minute), float(price)) for minute, price in fields.items())
                for code, fields in zip(codes, results)}

    def samples(self, day, code, offset=0):
        key = f"{self.key('samples', day)}:{code}"
        # Read one overlapping entry to distinguish an empty delta from a lost list.
        rows = self.db.lrange(key, max(0, offset - 1), -1)
        if offset and not rows:
            return self.samples(day, code)
        return offset, [json.loads(raw) for raw in (rows[1:] if offset else rows)]

    def save_quotes(self, day, codes, incoming):
        key = self.key("quotes", day)
        old = self.quotes(day)
        missing, rejected, update = [], [], {}
        for code in codes:
            row = incoming.get(code)
            if not row or not all(isinstance(row.get(k), (int, float)) and math.isfinite(row[k])
                                  for k in ("last_price", "volume", "source_time")):
                missing.append(code)
                continue
            prev = old.get(code)
            if (row["last_price"] <= 0 or row["volume"] < 0 or
                    datetime.fromtimestamp(row["source_time"] / 1000, SH).date() != day or
                    (prev and (row["source_time"] < prev["source_time"] or
                               row["volume"] < prev["volume"]))):
                rejected.append(code)
                continue
            update[code] = encode(row)
        removed = set(old) - set(codes)
        with self.db.pipeline() as pipe:
            if removed:
                pipe.hdel(key, *removed)
            if update:
                pipe.hset(key, mapping=update)
                for code in update:
                    minute = quote_minute(incoming[code])
                    if minute is not None:
                        # Keep every accepted poll, including repeated upstream timestamps.
                        samples = f"{self.key('samples', day)}:{code}"
                        row = incoming[code]
                        pipe.rpush(samples, encode([row["source_time"], row["last_price"]]))
                        pipe.expireat(samples, expiry(day))
                        # The watchlist needs only a compact, one-point-per-minute preview.
                        line = f"{self.key('intraday', day)}:{code}"
                        pipe.hset(line, minute, row["last_price"])
                        pipe.expireat(line, expiry(day))
            pipe.expireat(key, expiry(day))
            self.status(pipe, "quotes", day, "partial" if missing or rejected else "ok",
                        missing=missing, rejected=rejected, updated=len(update))
            pipe.execute()
        return not (missing or rejected)

    def save_pool(self, kind, day, data):
        key = self.key(kind, day)
        old = self.db.get(key)
        valid = not old or data["source_time"] >= json.loads(old)["source_time"]
        with self.db.pipeline() as pipe:
            if valid:
                pipe.set(key, encode(data), exat=expiry(day))
            self.status(pipe, kind, day, "ok" if valid else "older",
                        source_time=data["source_time"], total=data["total"])
            pipe.execute()
        return valid

    def pool(self, kind, day):
        raw = self.db.get(self.key(kind, day))
        return json.loads(raw) if raw else None

    def statuses(self, day):
        states = {}
        for group in ("quotes", "pools"):
            for k, v in self.db.hgetall(f"{self.prefix}:status:{group}").items():
                status = json.loads(v)
                if status["day"] == day.isoformat():
                    states[k] = status
        return states
