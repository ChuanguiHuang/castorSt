"""Read-only limit pools. Each side can close, fail or recover independently."""
from datetime import date, datetime
import json

from redis.exceptions import RedisError

from backend.app.collectors.ths.archive import POOLS, archive_path, manifest_files, read_pool, validate_pool
from backend.app.collectors.ths.market import SH
from backend.app.collectors.ths.scheduler import CLOSE_START, market_open
from backend.app.core.config import data_root
from backend.app.services.market_reader import reader, session


BAD_DATA = (OSError, ValueError, TypeError, KeyError, OverflowError)


def archive_dates(root, today):
    for path in sorted((root / "market/ths").glob("????/??/??/manifest.json"), reverse=True):
        try:
            day = datetime.strptime("/".join(path.parts[-4:-1]), "%Y/%m/%d").date()
            if day > today:
                continue
            files = manifest_files(root, day)
            if any(isinstance(files.get(k), dict) and archive_path(root, day, k, files[k]).is_file()
                   for k in POOLS):
                yield day
        except BAD_DATA:
            continue


def dates():
    today = datetime.now(SH).date()
    return {"today": today, "dates": list(archive_dates(data_root(), today))}


def empty(status):
    return {"status": status, "source": None, "total": None, "item": [],
            "source_time": None, "received_at": None}


def live_pool(market, kind, now, phase):
    day = now.date()
    try:
        data = market.pool(kind, day)
        raw = market.db.hget(f"{market.prefix}:status:pools", kind)
        state = json.loads(raw) if raw else {}
        if not isinstance(state, dict):
            return empty("invalid")
        failed = state.get("day") == day.isoformat() and state.get("state") != "ok"
        if data is None:
            return empty("error" if failed else "waiting")
        validate_pool(data, day)
        age = (now - datetime.fromisoformat(data["received_at"])).total_seconds()
        late = phase in ("live", "unknown") and market_open(now.time()) and age > 120
        status = "error" if failed else "stale" if late else "ok"
        return {**data, "status": status, "source": "redis"}
    except (OSError, RedisError):
        return empty("offline")
    except BAD_DATA:
        return empty("invalid")


def pools(selected: date | None = None):
    now = datetime.now(SH)
    today = now.date()
    root = data_root()
    if selected and selected > today:
        raise ValueError("不能查看未来的交易日")
    day = selected or today
    market = None
    phase = "history"
    if day == today:
        try:
            market = reader()
            trading = market.db.get(market.key("session", today))
        except (OSError, RedisError, ValueError):
            trading = None
        phase = session(now, trading == "1" if trading is not None else None)
        if phase == "holiday" and selected is None:
            day = next(archive_dates(root, today), today)

    historical = day < today
    use_archive = historical or now.time() >= CLOSE_START
    try:
        files = manifest_files(root, day) if use_archive else {}
    except BAD_DATA:
        files = None

    result = {}
    for kind in POOLS:
        invalid = files is None
        if files and kind in files:
            try:
                if not isinstance(files[kind], dict):
                    raise ValueError("无效的归档信息")
                data = read_pool(root, day, kind, files[kind])
                result[kind] = {**data, "status": "ok", "source": "archive"}
                continue
            except BAD_DATA:
                invalid = True
        if historical:
            result[kind] = empty("invalid" if invalid else "missing")
        else:
            result[kind] = live_pool(market, kind, now, phase) if market else empty("offline")
            if invalid:
                result[kind]["status"] = "invalid"

    if phase == "unknown" and any(p["source"] == "redis" for p in result.values()):
        phase = session(now, True)
    if phase == "closed" and now.time() < CLOSE_START:
        phase = "closing"
    up = result["limit_up"]
    boards = [r["continue_day_cnt"] for r in up["item"] if isinstance(r.get("continue_day_cnt"), int)]
    summary = {"up": up["total"], "down": result["limit_down"]["total"],
               "first": boards.count(1) if up["total"] == len(boards) else None,
               "highest": max(boards, default=None)}
    return {"day": day, "today": today, "phase": phase, "summary": summary, **result}
