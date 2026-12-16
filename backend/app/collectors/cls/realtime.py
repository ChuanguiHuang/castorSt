"""Incremental CLS polling, independent of the historical import checkpoints."""

from dataclasses import replace
from datetime import datetime
import json
from time import sleep
from uuid import uuid4

from ...database.news import save_page
from .client import MAX_COUNT
from .historical import SHANGHAI, day_bounds
from .parser import fingerprint, stable_payload, timestamp


LOCK = 1357902469
PREFIX = "clsRealtime:"
NOTIFICATIONS = "castor_cls_news"


def incremental_pages(client, channel, category, until, since, count, previous):
    """Walk backwards through a gap, overlapping the oldest second to include ties."""
    cursor = until
    day_start, _ = day_bounds(datetime.fromtimestamp(until, SHANGHAI).date())
    # Recheck the first page for revisions even if no new article has arrived.
    seen = set()
    size = count
    while True:
        if client.cooldown:
            sleep(client.cooldown)
        page = client.fetch_page(channel, category, cursor, size)
        if page.error or not page.rows:
            yield replace(page, rows=[], error=page.error or "实时接口返回空页"), {}
            return
        try:
            stamps = [timestamp(r.get("ctime") if isinstance(r, dict) else None, "ctime")
                      for r in page.rows]
            if max(stamps) >= cursor:
                raise ValueError("实时分页时间超出请求上界")
        except ValueError as exc:
            yield replace(page, rows=[], error=str(exc)), {}
            return
        changes = {}
        rows = []
        for ts, row in zip(stamps, page.rows):
            if ts < min(day_start, since):
                continue
            key = str(row.get("id"))
            if key in seen:
                continue
            seen.add(key)
            try:
                digest = fingerprint(stable_payload(row))
            except (ValueError, TypeError, AttributeError):
                # Let save_page record malformed entries in rejected_items.
                rows.append(row)
                continue
            changes[key] = digest
            if previous.get(key) != digest:
                rows.append(row)
        yield replace(page, rows=rows), changes
        oldest = min(stamps)
        if oldest < since:
            return
        # A one-item first page can end on the most recent second. Widen the
        # request before declaring a same-second boundary impossible to cover.
        if oldest + 1 >= cursor and size == MAX_COUNT:
            yield replace(page, rows=[], error="实时分页停滞，保留原断点"), {}
            return
        cursor = oldest + 1
        size = MAX_COUNT
        sleep(0.2)


def collect_channel(db, client, channel, category, until, count, previous, batch):
    key = PREFIX + channel
    with db.transaction():
        row = db.execute("SELECT cursor_time FROM system.checkpoints WHERE checkpoint_key=%s",
                         (key,)).fetchone()
    midnight = day_bounds(datetime.fromtimestamp(until, SHANGHAI).date())[0]
    since = row[0] - 120 if row else midnight
    seen = {}
    observations = 0
    for page, changes in incremental_pages(client, channel, category, until, since, count, previous):
        with db.transaction():
            result = save_page(db, page, batch, mode="realtime")
        observations += result.observations
        if result.status != "success":
            print(channel, page.error or f"{result.rejected} 条异常，保留原断点", flush=True)
            return observations, False
        seen.update(changes)
    # Pages are already durable. A crash before this commit only replays the gap.
    with db.transaction():
        db.execute("""
            INSERT INTO system.checkpoints AS c
                (checkpoint_key,channel_code,fetch_mode,task_id,cursor_time,last_success_at)
            VALUES (%s,%s,'realtime',%s,%s,clock_timestamp())
            ON CONFLICT (checkpoint_key) DO UPDATE SET
                cursor_time=greatest(c.cursor_time,excluded.cursor_time),
                task_id=excluded.task_id, last_success_at=excluded.last_success_at
        """, (key, channel, result.task_id, until))
    previous.clear()
    previous.update(seen)
    return observations, True


def collect_round(db, client, cache, until, interval, count):
    with db.transaction():
        channels = db.execute("""
            SELECT channel_code, request_category FROM news.channels
            WHERE is_active ORDER BY display_order
        """).fetchall()
    if not channels:
        raise RuntimeError("没有启用的财联社栏目")
    batch = uuid4()
    changes = success = 0
    for channel, category in channels:
        added, ok = collect_channel(db, client, channel, category, until, count,
                                    cache.setdefault(channel, {}), batch)
        changes += added
        success += int(ok)
    # Only a commit signal and health data travel through NOTIFY, never news text.
    payload = dict(changed=changes, ok=success == len(channels), interval=interval, at=until)
    with db.transaction():
        db.execute("SELECT pg_notify(%s, %s)", (NOTIFICATIONS, json.dumps(payload)))
    print(f"{datetime.fromtimestamp(until, SHANGHAI):%F %T}  成功 {success}/{len(channels)} 栏目  "
          f"新增或变更观测 {changes}", flush=True)
    return payload
