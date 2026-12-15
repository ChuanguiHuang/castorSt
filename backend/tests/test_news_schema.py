"""Run against the local migrated project database. All sample rows are rolled back."""

from uuid import uuid4

import psycopg
import pytest

from scripts.local_db import connect


def test_schema_and_channel_dictionary():
    with connect("castor_admin") as db:
        tables = set(db.execute("""
            SELECT schemaname || '.' || tablename FROM pg_tables
            WHERE schemaname IN ('news', 'system')
        """).fetchall())
        assert {t for (t,) in tables} == {
            "news.articles", "news.observations", "news.versions", "news.channels",
            "news.article_channels", "news.subjects", "news.article_subjects",
            "news.article_securities", "system.crawl_tasks", "system.archive_tasks",
            "system.checkpoints", "system.rejected_items",
        }
        assert db.execute("""
            SELECT count(*) FROM information_schema.columns
            WHERE table_schema='news' AND table_name='articles'
        """).fetchone() == (40,)
    with connect("castor_reader") as db:
        assert db.execute("""
            SELECT channel_code, request_category FROM news.channels ORDER BY display_order
        """).fetchall() == [(name, "" if name == "all" else name) for name in
                           ("all", "red", "announcement", "watch", "hk_us", "fund", "remind")]
        assert db.execute("SELECT has_table_privilege('news.articles', 'INSERT')").fetchone() == (False,)


def test_news_round_trip_and_constraints():
    article_id = uuid4().hex
    key = "cls:" + article_id
    first, other = uuid4(), uuid4()
    with connect("castor_app") as db, db.transaction(force_rollback=True):
        db.execute("""
            INSERT INTO news.articles
              (news_key, source, source_id, ctime, first_seen_at, last_seen_at, selected_observation_id)
            VALUES (%s, 'cls', %s, 1797206781, now(), now(), %s)
        """, (key, article_id, first))
        payload = '{"level":"C","bold":-1,"tags":[],"subjects":null,"extra":"中文"}'
        db.execute("""
            INSERT INTO news.versions (news_key, payload_hash, text_hash, label_hash, raw_json)
            VALUES (%s, %s, %s, %s, %s)
        """, (key, "a" * 64, "b" * 64, "c" * 64, payload))
        for oid, channel in [(first, "all"), (other, "watch")]:
            db.execute("""
                INSERT INTO news.observations
                  (observation_id, news_key, channel_code, payload_hash, fetched_at, fetch_mode)
                VALUES (%s, %s, %s, %s, now(), 'import')
            """, (oid, key, channel, "a" * 64))
            db.execute("INSERT INTO news.article_channels VALUES (%s, %s, now(), now())",
                       (key, channel))
        db.execute("SET CONSTRAINTS ALL IMMEDIATE")
        assert db.execute("""
            SELECT to_char(a.published_at, 'YYYY-MM-DD HH24:MI:SS'), v.raw_json::text
            FROM news.articles a JOIN news.observations o ON o.observation_id = a.selected_observation_id
            JOIN news.versions v ON v.news_key = a.news_key AND v.payload_hash = o.payload_hash
            WHERE a.news_key = %s
        """, (key,)).fetchone() == ("2026-12-14 08:06:21", payload)
        with pytest.raises(psycopg.errors.UniqueViolation), db.transaction():
            db.execute("INSERT INTO news.article_channels VALUES (%s, 'watch', now(), now())", (key,))
        with pytest.raises(psycopg.errors.ForeignKeyViolation), db.transaction():
            db.execute("UPDATE news.articles SET selected_observation_id=%s WHERE news_key=%s",
                       (uuid4(), key))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute("UPDATE news.versions SET raw_json='{}' WHERE news_key=%s", (key,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute("UPDATE news.observations SET channel_code='red' WHERE news_key=%s", (key,))
        task = db.execute("""
            INSERT INTO system.crawl_tasks (batch_id, channel_code, fetch_mode, range_start)
            VALUES (gen_random_uuid(), 'watch', 'realtime', now()) RETURNING task_id
        """).fetchone()[0]
        with pytest.raises(psycopg.errors.ForeignKeyViolation), db.transaction():
            db.execute("""
                INSERT INTO system.checkpoints
                  (checkpoint_key, channel_code, fetch_mode, task_id, cursor_time)
                VALUES (%s, 'red', 'realtime', %s, 1797206781)
            """, (key, task))
