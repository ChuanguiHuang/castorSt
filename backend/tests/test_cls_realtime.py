"""Deterministic feed replay. No external requests or committed test news."""
import asyncio
from datetime import date, datetime, timezone
from uuid import uuid4

import pytest

from backend.app.collectors.cls.client import Page
from backend.app.collectors.cls.historical import day_bounds
from backend.app.collectors.cls import realtime
from backend.app.core.config import realtime_settings
from backend.app.services import live_reader
from scripts.local_db import connect


START = day_bounds(date(2099, 12, 14))[0]


class Feed:
    cooldown = 0
    failed = False

    def __init__(self, offsets):
        self.rows = [{"id": uuid4().hex, "ctime": START + offset, "content": "测试电报", "level": "C"}
                     for offset in offsets]
        self.requests = []

    def fetch_page(self, channel, category, cursor, size):
        self.requests.append((cursor, size))
        rows = [row for row in self.rows if row["ctime"] < cursor][:size]
        return Page(channel, cursor, datetime.now(timezone.utc), rows,
                    error="模拟传输中断" if self.failed else None)


def test_config(monkeypatch):
    monkeypatch.setenv("CASTOR_CLS_REALTIME_INTERVAL", "17.5")
    monkeypatch.setenv("CASTOR_CLS_REALTIME_COUNT", "8")
    assert realtime_settings() == (17.5, 8)
    for bad in ("0", "nan", "inf"):
        monkeypatch.setenv("CASTOR_CLS_REALTIME_INTERVAL", bad)
        with pytest.raises(ValueError):
            realtime_settings()
    monkeypatch.setenv("CASTOR_CLS_REALTIME_INTERVAL", "15")
    monkeypatch.setenv("CASTOR_CLS_REALTIME_COUNT", "51")
    with pytest.raises(ValueError):
        realtime_settings()


def test_overlap_ties_and_midnight(monkeypatch):
    monkeypatch.setattr(realtime, "sleep", lambda _: None)
    feed = Feed([120, 30, 30, 30, 0, -1, -10])
    pages = list(realtime.incremental_pages(feed, "all", "", START + 121, START, 2, {}))
    assert [item for page, _ in pages for item in page.rows] == feed.rows[:5]
    assert feed.requests == [(START + 121, 2), (START + 31, 50)]
    # On recovery, include the end of the preceding day.
    pages = list(realtime.incremental_pages(feed, "all", "", START + 121, START - 2, 20, {}))
    assert pages[0][0].rows == feed.rows[:6]


def test_stalled_boundary_fails_without_advancing():
    pages = list(realtime.incremental_pages(Feed([99] * 50), "all", "", START + 100, START, 50, {}))
    assert pages[-1][0].error and "停滞" in pages[-1][0].error


def test_realtime_yields_and_retries_same_page(monkeypatch):
    monkeypatch.setattr(realtime, "PREFIX", "test:" + uuid4().hex)
    feed = Feed([60, -1])
    waits = []
    with connect("castor_app") as history, connect("castor_app") as db, db.transaction(force_rollback=True):
        history.execute("LOCK TABLE news.articles IN ROW EXCLUSIVE MODE")

        def release_writer(seconds):
            waits.append(seconds)
            assert history.execute("SELECT 1").fetchone() == (1,)
            history.rollback()

        monkeypatch.setattr(realtime, "sleep", release_writer)
        assert realtime.collect_channel(db, feed, "all", "", START + 90, 20, {}, uuid4()) == (1, True)
        assert waits == [0.1]
        assert feed.requests == [(START + 90, 20)]
        with connect("castor_reader") as reader:
            reader.execute("SET LOCAL lock_timeout = '500ms'")
            reader.execute("SELECT 1 FROM news.articles LIMIT 1")


def test_realtime_busy_writer_preserves_checkpoint_and_cache(monkeypatch):
    monkeypatch.setattr(realtime, "PREFIX", "test:" + uuid4().hex)
    waits = []
    monkeypatch.setattr(realtime, "sleep", waits.append)
    feed = Feed([60, -1])
    cache = {}
    key = realtime.PREFIX + "all"
    with connect("castor_app") as history, connect("castor_app") as db, db.transaction(force_rollback=True):
        db.execute("""
            INSERT INTO system.checkpoints (checkpoint_key, channel_code, fetch_mode, cursor_time)
            VALUES (%s, 'all', 'realtime', %s)
        """, (key, START + 150))
        history.execute("LOCK TABLE news.articles IN ROW EXCLUSIVE MODE")
        batch = uuid4()
        assert realtime.collect_channel(db, feed, "all", "", START + 180, 20, cache, batch) == (0, False)
        assert len(waits) == realtime.WRITE_RETRIES
        assert not cache
        assert not db.execute("SELECT 1 FROM system.crawl_tasks WHERE batch_id=%s", (batch,)).fetchone()
        assert db.execute("SELECT cursor_time FROM system.checkpoints WHERE checkpoint_key=%s",
                          (key,)).fetchone() == (START + 150,)
        history.rollback()
        assert realtime.collect_channel(db, feed, "all", "", START + 195, 20, cache, uuid4()) == (1, True)
        assert cache
        assert db.execute("SELECT cursor_time FROM system.checkpoints WHERE checkpoint_key=%s",
                          (key,)).fetchone() == (START + 195,)


def test_replay_revision_and_failed_checkpoint(monkeypatch):
    monkeypatch.setattr(realtime, "PREFIX", "test:" + uuid4().hex)
    monkeypatch.setattr(realtime, "sleep", lambda _: None)
    feed = Feed([280, 240, 130, 0, -1])
    cache = {}
    with connect("castor_app") as db, db.transaction(force_rollback=True):
        def collect(offset):
            return realtime.collect_channel(db, feed, "all", "", START + offset, 2, cache, uuid4())

        def cursor():
            return db.execute("SELECT cursor_time FROM system.checkpoints WHERE checkpoint_key=%s",
                              (realtime.PREFIX + "all",)).fetchone()[0]

        assert collect(301) == (4, True)
        assert collect(316) == (0, True)
        feed.rows[0]["reading_num"] = 1
        assert collect(331) == (0, True)
        feed.rows[0]["content"] = "内容修订"
        assert collect(346) == (1, True)
        feed.failed = True
        assert collect(361) == (0, False)
        assert cursor() == START + 346
        feed.failed = False
        feed.rows[:0] = Feed([390, 380, 370, 350]).rows
        assert collect(415) == (4, True)
        assert cursor() == START + 415
        db.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_calendar_with_database_offline(monkeypatch, tmp_path):
    def offline(*args):
        raise OSError("offline")
    monkeypatch.setattr(live_reader, "connect", offline)
    monkeypatch.setattr(live_reader, "data_root", lambda: tmp_path)
    monkeypatch.setattr(live_reader, "today", lambda: date(2027, 1, 1))
    directory = tmp_path / "parquet/cls/2026/12"
    directory.mkdir(parents=True)
    (directory / "20261215.parquet").touch()
    assert [(m.month, m.days) for m in live_reader.calendar_months()[-2:]] == [
        ("2026-12", [15]), ("2027-01", [1])]


def test_event_stream_reconnect_and_change(monkeypatch):
    from backend.app.api import reader
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    db = AsyncMock()
    db.__aenter__.return_value = db
    async def notifications(**kwargs):
        yield SimpleNamespace(payload='{"ok":true,"changed":2,"interval":15}')
    db.notifies = notifications
    monkeypatch.setattr(reader, "connection_params", lambda _: {})
    monkeypatch.setattr(reader.psycopg.AsyncConnection, "connect", AsyncMock(return_value=db))

    async def frames():
        stream = reader.event_stream()
        assert '"sync":true' in await anext(stream)
        assert '"changed": 2' in await anext(stream)
        await stream.aclose()
    asyncio.run(frames())
    db.execute.assert_awaited_once_with("LISTEN castor_cls_news")
