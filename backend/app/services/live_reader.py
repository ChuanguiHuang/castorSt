"""Read closed days from Parquet and open days from the local read-only database."""
from collections import defaultdict
from datetime import date, datetime, timedelta
from functools import lru_cache
from itertools import chain
from threading import Lock

import psycopg
from psycopg.rows import dict_row
import pyarrow.parquet as pq

from backend.app.collectors.cls.historical import SHANGHAI
from backend.app.core.config import data_root
from backend.app.services.reader import COLUMNS, Archive, CalendarMonth, make_entry
from scripts.local_db import connect


_index_lock = Lock()


def today():
    return datetime.now(SHANGHAI).date()


def archive_dates(month=None):
    root = data_root() / "parquet/cls"
    folder = f"{month[:4]}/{month[5:]}" if month else "????/??"
    current = today()
    for path in root.glob(folder + "/????????.parquet"):
        try:
            day = datetime.strptime(path.stem, "%Y%m%d").date()
        except ValueError:
            continue
        if day <= current and path.parent == root / day.strftime("%Y/%m"):
            yield day, path


def database_dates(archived, current):
    # Probe only missing days via articles_time_idx, including partially backfilled months.
    with connect("castor_reader") as db:
        first = db.execute("""
            SELECT (published_at AT TIME ZONE 'Asia/Shanghai')::date
            FROM news.articles WHERE source='cls' ORDER BY published_at LIMIT 1
        """).fetchone()
        if not first:
            return []
        candidates = (first[0] + timedelta(days=i) for i in range((current - first[0]).days + 1))
        gaps = [d for d in candidates if d not in archived]
        if not gaps:
            return []
        return [d for (d,) in db.execute("""
            SELECT d.day FROM unnest(%s::date[]) AS d(day)
            CROSS JOIN LATERAL (
                SELECT 1 FROM news.articles a WHERE a.source='cls'
                AND a.published_at >= d.day AND a.published_at < d.day + 1 LIMIT 1
            ) AS found
        """, (gaps,))]


def calendar_months():
    current = today()
    available = {day for day, _ in archive_dates()}
    try:
        available.update(database_dates(available, current))
    except (psycopg.OperationalError, OSError):
        # The calendar and historical files remain usable without a running database.
        pass
    available.add(current)  # Today's live feed is selectable even before the first article.
    days = defaultdict(list)
    for day in sorted(available):
        days[day.strftime("%Y-%m")].append(day.day)
    return [CalendarMonth(month=m, days=values) for m, values in days.items()]


@lru_cache(maxsize=1)
def archived_entries(files):
    entries = []
    for path in files:
        day = datetime.strptime(path.stem, "%Y%m%d").date()
        for row in pq.ParquetFile(path).read(columns=COLUMNS).to_pylist():
            if row["published_at"].date() != day:
                raise ValueError("归档日期与文件名不一致")
            entries.append(make_entry(row))
    return entries


# Never mix two versions of a published day. Unarchived days include the current day.
WHERE_OPEN = """
    a.source='cls' AND a.published_at >= %s AND a.published_at < %s
    AND NOT ((a.published_at AT TIME ZONE 'Asia/Shanghai')::date = ANY(%s::date[]))
"""
LIVE_ROWS = """
    SELECT a.source_id AS id, a.published_at, coalesce(a.level, 'C') AS level,
        a.title, a.content,
        ARRAY(SELECT channel_code FROM news.article_channels c
              WHERE c.news_key=a.news_key ORDER BY channel_code) AS source_channels,
        (SELECT json_agg(json_build_object('subject_id',s.subject_id,'subject_name',s.subject_name)
                         ORDER BY r.first_seen_at,s.subject_id)
         FROM news.article_subjects r JOIN news.subjects s USING(subject_id)
         WHERE r.news_key=a.news_key) AS subject_refs_all,
        (SELECT json_agg(json_build_object('StockID',r.source_security_id,'name',r.security_name)
                         ORDER BY r.first_seen_at,r.source_security_id)
         FROM news.article_securities r
         WHERE r.news_key=a.news_key AND r.source_field='stock_list') AS stock_refs_all
    FROM news.articles a WHERE
""" + WHERE_OPEN


@lru_cache(maxsize=1)
def _snapshot(month, files, bounds, revision):
    # Each new revision builds an immutable snapshot. Readers never see a partial update.
    live = []
    if revision is not None:
        with connect("castor_reader") as db, db.cursor(row_factory=dict_row) as cur:
            start, end, closed = bounds
            for row in cur.execute(LIVE_ROWS, (start, end, list(closed))):
                live.append(make_entry(row))
    return Archive(chain(archived_entries(files), live), [month])


def live_archive(month, day=None):
    start = date.fromisoformat(month + "-01")
    end = (start + timedelta(days=32)).replace(day=1)
    archived = sorted(archive_dates(month))
    files = tuple(path for _, path in archived)
    closed = [day for day, _ in archived]
    # Skip only the archived prefix. Gaps later in the month can still have live rows.
    while start in closed:
        start += timedelta(days=1)
    bounds = start, end, tuple(closed)
    if start == end:
        with _index_lock:
            return _snapshot(month, files, bounds, None)
    try:
        with connect("castor_reader") as db:
            # Bound the scan by publication time before MAX. Otherwise an empty window
            # can walk the entire updated_at index while history is being backfilled.
            revision = db.execute(
                "WITH open_rows AS MATERIALIZED (SELECT a.updated_at FROM news.articles a WHERE "
                + WHERE_OPEN + ") SELECT max(updated_at) FROM open_rows",
                (start, end, closed),
            ).fetchone()[0]
    except (OSError, psycopg.OperationalError):
        if not files or (day and day not in {d.day for d in closed}) or (not day and start <= today() < end):
            raise
        revision = None
    with _index_lock:
        return _snapshot(month, files, bounds, revision)
