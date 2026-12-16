"""Offline pages, transaction rollback and private temporary archives only."""

from datetime import UTC, date, datetime, timedelta
import json
from pathlib import Path
import runpy
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from backend.app.archive.history import archive_path, archives
from backend.app.archive.parquet import daily_table
from backend.app.collectors.cls import realtime
from backend.app.collectors.cls.client import Page
from backend.app.collectors.cls.historical import FIRST_VISIBLE, day_bounds, history_step
from backend.app.collectors.cls.history_run import History, pending_history_items
from backend.app.collectors.cls.parser import fingerprint
from backend.app.database import news
from scripts import collect_cls_history
from scripts.collect_cls_day import collect_day
from scripts.collect_cls_history import report
from scripts.local_db import connect


# Keep synthetic days separate from every real archive and checkpoint.
START = date(2099, 12, 11)
END = START + timedelta(days=2)
LO = day_bounds(START)[0]
HI = day_bounds(END)[1]


class Feed:
    def __init__(self):
        self.calls = []
        self.failed = self.missing = self.invalid = self.bad_time = None
        self.rows = [
            {"id": uuid4().hex, "ctime": t, "title": "test", "tags": ["标签"]}
            for t in (HI - 1, LO + 86400, LO, LO - 1, LO - 2, LO - 3)
        ]

    def fetch_page(self, channel, category, cursor):
        assert category == ("" if channel == "all" else channel)
        self.calls.append((channel, cursor))
        if channel == self.failed:
            return Page(channel, cursor, datetime.now(UTC), [], 3, "HTTP 503")
        rows = [r for r in self.rows if r["ctime"] < cursor
                and not (channel == "all" and r["ctime"] == self.missing)]
        if channel == self.invalid:
            rows[1] = dict(rows[1], subjects="bad")
        if channel == self.bad_time:
            rows[0] = dict(rows[0], ctime=cursor)
        return Page(channel, cursor, datetime.now(UTC), rows[:5] if channel == "all" else rows)


@pytest.fixture
def db(tmp_path, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2100, 1, 1, tzinfo=tz)

    monkeypatch.setattr("backend.app.collectors.cls.history_run.datetime", Clock)
    monkeypatch.setattr("scripts.collect_cls_day.datetime", Clock)
    monkeypatch.setenv("CASTOR_DATA_ROOT", str(tmp_path))
    with connect("castor_app") as connection, connection.transaction(force_rollback=True):
        assert not archives(connection, START, END)
        yield connection
        connection.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_page_budget_restart_reuse_and_integrity(db, capsys):
    job, feed = History(START, END), Feed()
    assert job.run(db, feed, max_pages=1, pause=0) == (1, False)
    assert job.checkpoints(db)["all"][:2] == (LO + 1, [feed.rows[2]["id"]])
    assert not archives(db, START, END)
    assert History(START, END).run(db, feed, pause=0) == (7, True)
    assert [t for c, t in feed.calls if c == "all"] == [HI, LO+1]
    assert len(feed.calls) == 8
    assert report(db, job, verify=True)
    assert "3/3" in capsys.readouterr().out
    assert db.execute("""
        SELECT count(*), count(DISTINCT news_key) FROM news.observations
        JOIN system.crawl_tasks USING(task_id) WHERE batch_id=%s
    """, (job.batch,)).fetchone() == (21, 3)
    assert job.run(db, feed, pause=0) == (0, True)
    assert History(START, START).run(db, feed, pause=0) == (0, True)
    path = archive_path(START)
    original = path.read_bytes()
    path.rename(path.with_suffix(".prior"))
    assert not report(db, job, verify=True)
    assert job.run(db, feed, pause=0) == (0, True)
    assert path.read_bytes() == original
    path.write_bytes(b"!" + original[1:])
    assert not report(db, job, verify=True)
    with pytest.raises(ValueError, match="SHA-256"):
        job.run(db, feed, pause=0)
    assert path.read_bytes()[0:1] == b"!"


@pytest.mark.parametrize("fault,status", [("failed", "failed"), ("bad_time", "failed")])
def test_bad_page_does_not_advance(db, fault, status):
    job, feed = History(START, END), Feed()
    setattr(feed, fault, "red")
    with pytest.raises(RuntimeError, match="red"):
        job.run(db, feed, pause=0)
    checkpoint = job.checkpoints(db)["red"]
    assert checkpoint[0] == HI and checkpoint[3] == status
    assert not archives(db, START, END)
    setattr(feed, fault, None)
    job.run(db, feed, pause=0)
    assert [t for c, t in feed.calls if c == "red"] == [HI, HI]
    assert report(db, job, verify=True)


def test_partial_page_blocks_only_actual_day_across_restarts(db, capsys):
    job, feed = History(START, END), Feed()
    middle = START + timedelta(days=1)
    feed.invalid = "red"
    assert job.run(db, feed, max_pages=2, pause=0) == (2, False)
    assert job.checkpoints(db)["red"][0] == LO
    pending = pending_history_items(db, START, END)
    assert list(pending) == [middle] and list(pending[middle].values()) == ["red"]
    assert History(START, END).run(db, feed, pause=0) == (6, False)
    assert set(archives(db, START, END)) == {START, END}
    assert not archive_path(middle).exists()
    assert not report(db, job, verify=True)
    assert f"{middle} 待补拉 1 条异常记录  red" in capsys.readouterr().out
    assert job.run(db, feed, pause=0) == (0, False)
    assert pending_history_items(db, START, END) == pending
    with pytest.raises(ValueError, match="待补拉"):
        collect_day(db, feed, middle, commit=True)
    assert [t for c, t in feed.calls if c == "red"] == [HI]


def test_replay_nul_preserves_original_and_cursor(db, monkeypatch):
    job, feed = History(START, END), Feed()
    raw = feed.rows[0]
    raw.update(brief="摘要\x00。", content="正\x00文。", tags=["原始\x00标签"])
    original = json.loads(json.dumps(raw))
    store = news._store

    def reject_once(db, article, page, task_id, mode):
        if article.raw == raw and page.channel == "all":
            raise ValueError("旧版不能写入 NUL")
        return store(db, article, page, task_id, mode)

    with monkeypatch.context() as m:
        m.setattr(news, "_store", reject_once)
        assert job.run(db, feed, pause=0) == (8, False)
    before = job.checkpoints(db)
    item, = pending_history_items(db, START, END)[END]
    with db.transaction(force_rollback=True):
        assert news.retry_history_item(db, item)
        assert not pending_history_items(db, START, END)
    assert job.run(db, feed, pause=0) == (0, True)
    assert news.retry_history_item(db, item)
    assert job.checkpoints(db) == before
    assert report(db, job, verify=True)
    assert db.execute("""
        SELECT r.resolved, r.resolved_at IS NOT NULL, r.fetched_at=o.fetched_at,
               r.request_last_time=o.request_last_time
        FROM system.rejected_items r JOIN news.observations o USING (task_id)
        WHERE r.rejected_id=%s AND o.news_key=%s
    """, (item, "cls:" + raw["id"])).fetchall() == [(True, True, True, True)]
    row, = daily_table(db, END).to_pylist()
    assert (row["brief"], row["content"]) == ("摘要。", "正文。")
    assert raw == original and json.loads(row["tags"]) == original["tags"]
    assert len(row["observations"]) == 7
    for obs in row["observations"]:
        assert json.loads(obs["raw_json"]) == original
        assert obs["payload_hash"] == fingerprint(original)


def test_bad_id_does_not_poison_cursor(db):
    job, feed = History(START, END), Feed()
    feed.rows[0]["id"] = "bad\x00id"
    feed.rows[1]["id"] = None
    assert job.run(db, feed, max_pages=1, pause=0) == (1, False)
    assert job.checkpoints(db)["all"][:2] == (LO + 1, [feed.rows[2]["id"]])
    assert set(pending_history_items(db, START, END)) == {END, START + timedelta(days=1)}


def test_gap_queues_repair_and_only_refetches_affected_channel(db):
    job, feed = History(START, END), Feed()
    feed.missing = LO + 86400
    with pytest.raises(RuntimeError, match="待补拉"):
        job.run(db, feed, pause=0)
    assert set(archives(db, START, END)) == {END}
    assert job.checkpoints(db)["all"][3] == "pending"
    with pytest.raises(RuntimeError, match="待补拉"):
        job.run(db, feed, pause=0)
    assert db.execute("""
        SELECT count(*) FROM system.crawl_tasks WHERE batch_id=%s AND status='pending'
    """, (job.batch,)).fetchone() == (1,)
    feed.missing = None
    feed.calls.clear()
    job.run(db, feed, pause=0)
    assert feed.calls == [("all", HI - 86400)]
    assert report(db, job, verify=True)
    assert db.execute("""
        SELECT status FROM system.crawl_tasks WHERE batch_id=%s AND fetch_mode='backfill'
    """, (job.batch,)).fetchall() == [("success",)]


def test_interruption_between_page_and_checkpoint_rolls_both_back(db, monkeypatch):
    job, feed = History(START, END), Feed()

    def interrupt(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(job, "_advance", interrupt)
    with pytest.raises(KeyboardInterrupt):
        job.run(db, feed, pause=0)
    assert job.checkpoints(db)["all"][0] == HI
    assert db.execute("SELECT count(*) FROM system.crawl_tasks WHERE batch_id=%s",
                      (job.batch,)).fetchone() == (0,)
    assert not db.execute("SELECT 1 FROM news.articles WHERE news_key=%s",
                          ("cls:" + feed.rows[0]["id"],)).fetchone()
    assert History(START, END).run(db, feed, max_pages=1, pause=0) == (1, False)
    assert feed.calls == [("all", HI), ("all", HI)]


def test_failed_archive_retries_from_database(db, monkeypatch):
    job, feed = History(START, END), Feed()
    with monkeypatch.context() as m:
        def fail_write(*args):
            raise OSError("写入失败")

        m.setattr("backend.app.archive.history.write_checked", fail_write)
        with pytest.raises(OSError, match="写入失败"):
            job.run(db, feed, pause=0)
    assert archives(db, START, END)[END]["status"] == "failed"
    assert not archive_path(END).exists()
    feed.calls.clear()
    assert job.run(db, feed, pause=0) == (1, True)
    assert feed.calls == [("all", LO+1)]
    assert report(db, job, verify=True)


def test_resume_with_newest_timestamp_in_page_tail():
    # Relative times from the hk_us page on 2022-11-11, in the original ID order.
    upper = LO + 7 * 3600 + 41
    offsets = (1208, 1739, 2770, 3087, 4454, 5323, 7187, 7202, 8173, 8867,
               9790, 9936, 13796, 14524, 14894, 16007, 16237, 1, 18032, 18482)
    rows = [{"id": 20-i, "ctime": upper-delta} for i, delta in enumerate(offsets)]
    page = Page("hk_us", upper, datetime.now(UTC), rows)
    overlap = [str(row["id"]) for row in rows[:-1]]
    result, cursor, carry = history_step(page, LO, overlap, set(), resumed=True)
    assert result.rows == [rows[-1]]
    assert cursor == upper - 1
    assert carry == sorted(str(r["id"]) for r in rows if r["ctime"] < cursor)

    # Re-read the overlap, including a previously unseen ID at its oldest second.
    extra = {"id": 21, "ctime": rows[-1]["ctime"]}
    repeated = [r for r in rows if r["ctime"] < cursor]
    following = Page("hk_us", cursor, page.fetched_at, repeated + [extra])
    result, next_cursor, _ = history_step(following, LO, carry, set(), resumed=True)
    assert result.rows == [extra]
    assert next_cursor < cursor


def test_empty_stall_and_same_second():
    now = datetime.now(UTC)
    with pytest.raises(ValueError, match="空页"):
        history_step(Page("all", HI, now, []), LO, [], set())
    origin = day_bounds(FIRST_VISIBLE["red"])[0]
    assert history_step(Page("red", origin, now, []), origin-86400, [], set())[1] == origin-86400
    tied = [{"id": i, "ctime": LO} for i in range(1, 51)]
    with pytest.raises(ValueError, match="停滞"):
        history_step(Page("all", LO+1, now, tied), LO, ["1"], set())
    # A tail inversion with multiple records at the newest second is still ambiguous.
    dense = [{"id": 50+i, "ctime": LO-i} for i in range(1, 4)] + tied[:-3]
    with pytest.raises(ValueError, match="停滞"):
        history_step(Page("all", LO+1, now, dense), LO-10, [], set())
    result, _, _ = history_step(Page("all", LO+1, now, tied[:2] + [
        {"id": i, "ctime": LO-i} for i in range(3, 6)]), LO, ["1"], set())
    assert result.rows == [tied[1]]


@pytest.mark.parametrize("hour,minute,end,expected", [
    (15, 59, "2026-12-14", "4341/4341 天 (100.00%)"),
    (16, 0, "2026-12-15", "4341/4342 天 (99.98%)"),
])
def test_progress_rolls_over_at_shanghai_midnight(monkeypatch, tmp_path, capsys,
                                                 hour, minute, end, expected):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz.key == "Asia/Shanghai"
            return datetime(2026, 12, 15, hour, minute, tzinfo=UTC).astimezone(tz)

    connection = MagicMock()
    connection.__enter__.return_value = connection
    show_today = MagicMock()
    monkeypatch.setattr(collect_cls_history, "report_realtime", show_today)
    monkeypatch.setattr(collect_cls_history, "connect", lambda role: connection)
    monkeypatch.setattr(collect_cls_history, "datetime", Clock)
    monkeypatch.setattr("backend.app.collectors.cls.history_run.datetime", Clock)
    monkeypatch.setattr("sys.argv", ["collect_cls_history", "progress"])
    path = tmp_path / "sample.parquet"
    path.write_bytes(b"x")
    monkeypatch.setattr(collect_cls_history, "archive_path", lambda day: path)
    record = {"status": "success", "file_size": 1, "article_count": 2}
    known = {date(2015, 1, 26) + timedelta(days=i): record for i in range(4341)}
    monkeypatch.setattr(collect_cls_history, "archives", lambda db, start, end: known)
    monkeypatch.setattr(collect_cls_history, "pending_history_items", lambda db, start, end: {})

    collect_cls_history.main()
    output = capsys.readouterr().out
    assert f"clsTelegraph  2015-01-26 至 {end}" in output
    assert f"已归档 {expected}  独立新闻 8682 条" in output
    assert ("未归档 1 天  2026-12-15" in output) == (end == "2026-12-15")
    connection.execute.assert_called_once_with("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    show_today.assert_called_once_with(connection, date.fromisoformat(end) + timedelta(days=1))


def test_realtime_progress_counts_unique_news_and_independent_success(db, monkeypatch, capsys):
    monkeypatch.setattr(realtime, "PREFIX", "test:" + uuid4().hex)
    db.execute("SET LOCAL TIME ZONE 'UTC'")

    def output(day):
        collect_cls_history.report_realtime(db, day)
        return capsys.readouterr().out

    assert "上次成功抓取  暂无" in output(START)
    db.execute("""
        INSERT INTO system.checkpoints
            (checkpoint_key, channel_code, fetch_mode, cursor_time, last_success_at)
        VALUES (%s, 'all', 'realtime', 1, to_timestamp(%s)),
               (%s, 'red', 'realtime', 1, to_timestamp(%s)),
               (%s, 'watch', 'historical', 1, to_timestamp(%s))
    """, (realtime.PREFIX + "all", LO + 80, realtime.PREFIX + "red", LO + 95,
          realtime.PREFIX + "watch", LO + 100))
    empty = output(START)
    assert "已采集新闻    0 条" in empty and "最新新闻时间  暂无" in empty
    assert f"上次成功抓取  {START} 00:01:35" in empty

    def save(channel, rows, mode="realtime"):
        page = Page(channel, HI, datetime.fromtimestamp(HI, UTC), rows)
        assert news.save_page(db, page, uuid4(), mode).status == "success"

    rows = [{"id": uuid4().hex, "ctime": LO + t} for t in (-1, 0, 60, 86400)]
    save("all", rows)
    save("red", [rows[2]])
    save("all", [dict(rows[2], title="修订")])
    save("all", [{"id": uuid4().hex, "ctime": LO + 90}], "historical")
    assert output(START).splitlines() == [
        "", f"今日实时采集  {START}", "已采集新闻    2 条",
        f"最新新闻时间  {START} 00:01:00", f"上次成功抓取  {START} 00:01:35",
    ]
    assert f"上次成功抓取  {START} 00:01:35" in output(END)


def test_history_cli_requires_range_and_never_calls_docker(monkeypatch):
    entry = runpy.run_path(str(Path(__file__).resolve().parents[2] / "bin/castor_st"))
    calls = []
    monkeypatch.setitem(entry["main"].__globals__, "run", calls.append)
    for args in [["--history"], ["--history", str(START), str(END), "--max-pages", "0"],
                 ["--progress", str(START)], ["--status", "--max-pages", "5"]]:
        with pytest.raises(SystemExit):
            entry["main"](args)
    assert not calls
    entry["main"](["--history", str(START), str(END), "--max-pages", "7"])
    entry["main"](["--progress"])
    entry["main"](["--verify-history", str(START), str(END)])
    entry["main"](["--progress", str(START), str(END)])
    assert calls[0][-5:] == ["history", str(START), str(END), "--max-pages", "7"]
    assert calls[1][-1] == "progress"
    assert calls[2][-3:] == ["verify", str(START), str(END)]
    assert calls[3][-3:] == ["progress", str(START), str(END)]
    assert all("scripts.collect_cls_history" in cmd for cmd in calls)
