"""Read today's THS quotes and request daily bars for an individual watchlist entry."""
from datetime import datetime, time
from functools import lru_cache
import json
import os
from pathlib import Path

from redis import Redis
from redis.exceptions import RedisError

from backend.app.collectors.ths.market import Market, PASSWORD, SH, quote_minute, settings
from backend.app.collectors.ths.scheduler import market_open
from backend.app.services.watchlist import finance_client, load_watchlist, securities


def require_watchlist_code(code):
    config, etfs = load_watchlist()
    if code not in config["stocks"]:
        raise ValueError("仅支持查询自选中的股票或 ETF")
    return code in etfs


def daily_bars(code):
    etf = require_watchlist_code(code)
    with finance_client() as client:
        return client.daily_bars(code, etf=etf)


@lru_cache(maxsize=1)
def reader():
    docker = os.getenv("CASTOR_IN_COMPOSE") == "1"
    password = Path("/run/secrets/ths_reader") if docker else PASSWORD.with_name("ths_reader")
    return Market(Redis(host="redis" if docker else "127.0.0.1",
                        port=6379 if docker else int(settings().get("CASTOR_THS_REDIS_PORT", 16379)),
                        username="web", password=password.read_text().strip(),
                        socket_timeout=1, socket_connect_timeout=1, decode_responses=True, protocol=2))


def session(now, trading):
    if trading is None:
        return "unknown"
    if not trading:
        return "holiday"
    t = now.time()
    if market_open(t):
        return "live"
    if t < time(9, 30):
        return "before"
    return "break" if t < time(13) else "closed"


def intraday():
    config, _ = load_watchlist()
    day = datetime.now(SH).date()
    lines = reader().intraday(day, config["stocks"])
    return {"day": day.isoformat(), "series": lines}


def samples(code, offset):
    require_watchlist_code(code)
    day = datetime.now(SH).date()
    offset, points = reader().samples(day, code, offset)
    return {"day": day.isoformat(), "offset": offset, "points": points}


def quotes():
    config, etfs = load_watchlist()
    now = datetime.now(SH)
    day = now.date()
    try:
        market = reader()
        prices = market.quotes(day)
        raw = market.db.hget(f"{market.prefix}:status:quotes", "quotes")
        state = json.loads(raw) if raw else {}
        if state.get("day") != day.isoformat():
            state = {}
        trading = market.db.get(market.key("session", day))
        phase = session(now, trading == "1" if trading is not None else (True if prices else None))
    except (OSError, RedisError, ValueError):
        prices, state, phase = {}, {"state": "offline"}, "unknown"
    unavailable = set(state.get("missing", [])) | set(state.get("rejected", []))
    rows = []
    for code in config["stocks"]:
        row = prices.get(code, {})
        stamp = row.get("source_time")
        if stamp and datetime.fromtimestamp(stamp / 1000, SH).date() != day:
            row, stamp = {}, None
        late = phase == "live" and bool(stamp) and now.timestamp() - stamp / 1000 > 15
        rows.append({**row, "thscode": code, "name": row.get("name") or etfs.get(code) or securities.name(code),
                     "asset_type": "fund-etf" if code in etfs else "a-share",
                     "minute": quote_minute(row), "stale": late or code in unavailable})
    return {**config, "day": day.isoformat(), "phase": phase, "state": state.get("state"),
            "received_at": state.get("at"), "rows": rows}
