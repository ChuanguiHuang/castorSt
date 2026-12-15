"""Resumable CLS history. One database transaction per page, one verified file per day."""

from dataclasses import replace
from datetime import datetime, timedelta
import json
from time import sleep
from uuid import NAMESPACE_URL, uuid5

from ...archive.history import archive_failure, archive_path, archives, publish_day, verify_day
from ...core.config import history_pause
from ...database.news import retry_history_item, save_page
from .historical import FIRST_VISIBLE, SHANGHAI, day_bounds, history_step
from .parser import timestamp


LOCK = 1357902468
PREFIX = "clsHistory:"


def pending_history_items(db, start, end):
    """A page can span several days. Block the actual publish day across all ranges."""
    pending = {}
    for item, channel, payload in db.execute("""
        SELECT r.rejected_id, r.channel_code, r.raw_payload
        FROM system.rejected_items r JOIN system.crawl_tasks t USING (task_id)
        WHERE NOT r.resolved AND t.fetch_mode='historical' AND t.status='partial'
        ORDER BY r.fetched_at, r.rejected_id
    """):
        ts = timestamp(json.loads(payload)["ctime"], "ctime")
        day = datetime.fromtimestamp(ts, SHANGHAI).date()
        if start <= day <= end:
            pending.setdefault(day, {})[item] = channel
    return pending


class History:
    def __init__(self, start, end):
        if not FIRST_VISIBLE["all"] <= start <= end < datetime.now(SHANGHAI).date():
            raise ValueError("日期须从 2014-03-29 起，起止有序且不含今天")
        self.start, self.end = start, end
        self.lower, self.upper = day_bounds(start)[0], day_bounds(end)[1]
        self.prefix = f"{PREFIX}{start}:{end}:"
        self.batch = uuid5(NAMESPACE_URL, self.prefix)

    def days(self):
        for i in range((self.end - self.start).days + 1):
            yield self.end - timedelta(days=i)

    def checkpoints(self, db):
        rows = db.execute("""
            SELECT c.channel_code, c.cursor_time, c.cursor_ids, c.last_success_at,
                   t.status, t.error_message, t.rejected_count
            FROM system.checkpoints c LEFT JOIN system.crawl_tasks t USING (task_id)
            WHERE c.checkpoint_key LIKE %s ORDER BY c.channel_code
        """, (self.prefix + "%",)).fetchall()
        return {r[0]: r[1:] for r in rows}

    def _prepare(self, db):
        channels = db.execute("""
            SELECT channel_code, request_category FROM news.channels
            WHERE is_active ORDER BY display_order
        """).fetchall()
        if {c for c, _ in channels} != set(FIRST_VISIBLE):
            raise RuntimeError("启用的财联社栏目不完整")
        for code, _ in channels:
            db.execute("""
                INSERT INTO system.checkpoints
                    (checkpoint_key, channel_code, fetch_mode, cursor_time, range_start, range_end)
                VALUES (%s, %s, 'historical', %s, to_timestamp(%s), to_timestamp(%s))
                ON CONFLICT (checkpoint_key) DO NOTHING
            """, (self.prefix + code, code, self.upper, self.lower, self.upper))
        return channels

    def _advance(self, db, channel, cursor, overlap, task):
        db.execute("""
            UPDATE system.checkpoints SET cursor_time=%s, cursor_ids=%s, task_id=%s,
                last_success_at=clock_timestamp() WHERE checkpoint_key=%s
        """, (cursor, overlap, task, self.prefix + channel))

    def _fetch(self, db, client, channel, category, state, archived, pause, pending):
        cursor, overlap, last_success = state[:3]
        with db.transaction():
            started = db.execute("SELECT clock_timestamp()").fetchone()[0]
        sleep(max(pause, getattr(client, "cooldown", 0.0)))
        page = client.fetch_page(channel, category, cursor)
        rejected_page = None
        try:
            page, next_cursor, carry = history_step(
                page, self.lower, overlap, archived, resumed=last_success is not None)
        except ValueError as exc:
            if page.rows:
                rejected_page = json.dumps(page.rows)
            page = replace(page, rows=[], error=str(exc))
        with db.transaction():
            result = save_page(db, page, self.batch, "historical")
            error = page.error or (f"{result.rejected} 条异常记录" if result.rejected else None)
            if rejected_page:
                db.execute("""
                    INSERT INTO system.rejected_items
                        (task_id, channel_code, fetched_at, request_last_time, raw_payload,
                         error_type, error_message)
                    VALUES (%s, %s, %s, %s, %s, 'InvalidHistoryPage', %s)
                """, (result.task_id, channel, page.fetched_at, cursor, rejected_page, error))
            db.execute("""
                UPDATE system.crawl_tasks SET started_at=%s, error_message=%s,
                    rejected_count=rejected_count+%s
                WHERE task_id=%s
            """, (started, error, int(bool(rejected_page)), result.task_id))
            if result.status in ("success", "partial"):
                if result.rejected:
                    pending.update(pending_history_items(db, self.start, self.end))
                self._advance(db, channel, next_cursor, carry, result.task_id)
            else:
                # A failed request or unsafe page boundary cannot advance the cursor.
                db.execute("UPDATE system.checkpoints SET task_id=%s WHERE checkpoint_key=%s",
                           (result.task_id, self.prefix + channel))
        if result.status == "failed":
            raise RuntimeError(f"{channel} 在 {cursor} 暂停，{error}，原范围重跑可补拉")
        return next_cursor, carry, page.fetched_at

    def _finish(self, db, day):
        lo, hi = day_bounds(day)
        with db.transaction():
            present = db.execute("""
                SELECT 1 FROM news.articles a JOIN news.article_channels c USING (news_key)
                WHERE a.source='cls' AND a.published_at >= to_timestamp(%s)
                  AND a.published_at < to_timestamp(%s) AND c.channel_code='all' LIMIT 1
            """, (lo, hi)).fetchone()
            if not present:
                # A page may jump across an entire missing day. Revisit just the main channel.
                message = f"{day} 全部栏目无记录，待补拉"
                pending = db.execute("""
                    SELECT task_id FROM system.crawl_tasks WHERE batch_id=%s AND channel_code='all'
                        AND fetch_mode='backfill' AND status='pending' AND range_start=to_timestamp(%s)
                """, (self.batch, lo)).fetchone()
                if not pending:
                    pending = db.execute("""
                        INSERT INTO system.crawl_tasks
                            (batch_id,channel_code,fetch_mode,range_start,range_end,status,error_message)
                        VALUES (%s,'all','backfill',to_timestamp(%s),to_timestamp(%s),'pending',%s)
                        RETURNING task_id
                    """, (self.batch, lo, hi, message)).fetchone()
                db.execute("""
                    UPDATE system.checkpoints SET cursor_time=%s, cursor_ids='{}', task_id=%s
                    WHERE checkpoint_key=%s
                """, (hi, pending[0], self.prefix + "all"))
        if not present:
            raise RuntimeError(message)
        try:
            with db.transaction():
                count = publish_day(db, day, self.batch)
                db.execute("""
                    UPDATE system.crawl_tasks SET status='success', finished_at=clock_timestamp(),
                        error_message=NULL WHERE batch_id=%s AND fetch_mode='backfill'
                        AND channel_code='all' AND status='pending' AND range_start=to_timestamp(%s)
                """, (self.batch, lo))
                return count
        except Exception as exc:
            with db.transaction():
                archive_failure(db, day, self.batch, exc)
            raise

    def run(self, db, client, *, max_pages=None, pause=None):
        if pause is None:
            pause = history_pause()
            print(f"历史采集 {self.start} 至 {self.end}，每页基础等待 {pause:g} 秒", flush=True)
        if max_pages is not None and max_pages <= 0:
            raise ValueError("页数上限须为正整数")
        with db.transaction():
            if not db.execute("SELECT pg_try_advisory_lock(%s)", (LOCK,)).fetchone()[0]:
                raise RuntimeError("已有历史采集任务运行中")
        try:
            return self._run(db, client, max_pages, pause)
        finally:
            with db.transaction():
                db.execute("SELECT pg_advisory_unlock(%s)", (LOCK,))

    def _run(self, db, client, max_pages, pause):
        with db.transaction():
            channels = self._prepare(db)
            states = self.checkpoints(db)
            known = archives(db, self.start, self.end)
            pending = pending_history_items(db, self.start, self.end)
        archived = {d for d, rec in known.items() if rec["status"] == "success"}
        requests = 0
        for day in self.days():
            lo, _ = day_bounds(day)
            if day in pending and day not in archived:
                for item in list(pending[day]):
                    if retry_history_item(db, item):
                        del pending[day][item]
                if not pending[day]:
                    del pending[day]
            if day in archived:
                with db.transaction():
                    if archive_path(day).exists():
                        verify_day(db, day, known[day], deep=False)
                    else:
                        publish_day(db, day, self.batch, previous=known[day])
                    for code, _ in channels:
                        if states[code][0] > lo:
                            self._advance(db, code, lo, [], None)
                            states[code] = (lo, [], None)
                continue
            for code, category in channels:
                while states[code][0] > lo:
                    if max_pages is not None and requests >= max_pages:
                        return requests, False
                    states[code] = self._fetch(db, client, code, category, states[code], archived, pause,
                                               pending)
                    requests += 1
            if day in pending:
                print(f"{day} 待补拉 {len(pending[day])} 条，暂不归档，继续采集", flush=True)
                continue
            count = self._finish(db, day)
            archived.add(day)
            print(f"{day} 已归档 {count} 条，本次请求 {requests} 页", flush=True)
        return requests, not pending
