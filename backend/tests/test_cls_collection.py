"""CLS client, parsing and local PostgreSQL ingestion. No HTTP requests or committed tests."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
import requests

from backend.app.collectors.cls.client import CLSClient, Page, URL, request_params, roll_data
from backend.app.collectors.cls.parser import parse_article
from backend.app.database.news import save_page
from scripts.collect_cls import sample
from scripts.local_db import connect


BEFORE = 1797207300
AT = datetime.fromtimestamp(BEFORE, UTC)


def page(channel, rows, offset=0):
    return Page(channel, BEFORE, AT + timedelta(seconds=offset), rows)


@pytest.fixture
def article():
    return {
        "id": uuid4().hex, "ctime": BEFORE - 30, "modified_time": BEFORE - 10,
        "level": "C", "bold": -1, "category": "", "title": "标题", "content": "初稿",
        "type": -1, "shareurl": "https://example.org", "reading_num": 10, "user_id": 0,
        "tags": [{"name": "原始标签"}], "plate_list": [], "extra": {"unknown": None},
        "subjects": [{"subject_id": 1103, "subject_name": "盘面直播", "attention_num": 12}],
        "stock_list": [{"StockID": "sz000001", "name": "平安银行", "last": 12.5}],
        "funds": [{"StockID": "sz159730", "name": "家电ETF博时", "RiseRange": 0.36}],
    }


@pytest.fixture
def db():
    with connect("castor_app") as conn, conn.transaction(force_rollback=True):
        yield conn
        conn.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_v1_parameters_and_no_fallback(monkeypatch):
    with CLSClient() as client:
        get = Mock()
        monkeypatch.setattr(client, "get", get)
        get.return_value.raw.retries.history = ()
        get.return_value.json.return_value = {"errno": 0, "data": {"roll_data": [{"id": 1}]}}
        result = client.fetch_page("all", "", BEFORE, 5)
        assert result.rows == [{"id": 1}]
        params = get.call_args.kwargs["params"]
        assert params["sign"] == "acff8b7adfa2c8534269326d6023b59a"
        assert params["category"] == "" and params["rn"] == "5"
        get.assert_called_once_with(URL, params=params, timeout=10)
        get.side_effect = requests.Timeout("timeout")
        failed = client.fetch_page("red", "red", BEFORE)
        assert failed.error == "timeout" and not failed.rows
        assert get.call_count == 2
    with pytest.raises(ValueError):
        request_params("", BEFORE, 51)


@pytest.mark.parametrize("body", [None, {}, {"errno": 15}, {"data": None}, {"data": {"roll_data": {}}}])
def test_bad_responses_cannot_look_like_empty_pages(body):
    with pytest.raises(ValueError):
        roll_data(body)


def test_preserve_raw_and_distinguish_labels_from_activity(article):
    initial = deepcopy(article)
    first = parse_article(article)
    assert article == initial
    changed = deepcopy(article)
    changed["stock_list"][0]["last"] = 13
    changed["subjects"][0]["attention_num"] = 200
    changed["reading_num"] = 23
    second = parse_article(changed)
    assert second.payload_hash != first.payload_hash
    assert second.label_hash == first.label_hash
    assert parse_article(dict(article, plate_list=None)).label_hash != first.label_hash
    assert parse_article(dict(article, tags=[])).label_hash != first.label_hash
    assert parse_article(dict(article, recommend=1)).label_hash != first.label_hash


def test_column_union_replay_and_activity(db, article):
    key = "cls:" + article["id"]
    for i, channel in enumerate(("all", "watch", "red", "remind")):
        written = save_page(db, page(channel, [article], i), uuid4())
        assert written.observations == 1 and written.keys == {key}
    updated = deepcopy(article)
    updated["reading_num"] = 50
    updated["stock_list"][0]["last"] = 15
    updated["funds"][0]["RiseRange"] = 0.5
    updated["subjects"][0]["attention_num"] = 200
    assert save_page(db, page("all", [updated], 5), uuid4()).observations == 0
    assert save_page(db, page("all", [article], 0), uuid4()).observations == 0
    assert db.execute("""
        SELECT news_type, share_url, bold, user_id, reading_num, last_seen_at,
               has_label_variants, has_text_variants FROM news.articles WHERE news_key=%s
    """, (key,)).fetchone() == (-1, article["shareurl"], -1, "0", 50, AT + timedelta(seconds=5),
                               False, False)
    assert db.execute("SELECT raw_json FROM news.versions WHERE news_key=%s", (key,)).fetchall() == [
        (article,)
    ]
    assert db.execute("""
        SELECT channel_code, count(*) FROM news.observations JOIN news.article_channels
        USING (news_key, channel_code) WHERE news_key=%s GROUP BY channel_code ORDER BY channel_code
    """, (key,)).fetchall() == [("all", 1), ("red", 1), ("remind", 1), ("watch", 1)]
    assert db.execute("""
        SELECT source_field, source_security_id, raw_data FROM news.article_securities
        WHERE news_key=%s ORDER BY source_field
    """, (key,)).fetchall() == [("funds", "sz159730", updated["funds"][0]),
                               ("stock_list", "sz000001", updated["stock_list"][0])]


def test_edits_reversions_and_older_versions(db, article):
    key = "cls:" + article["id"]
    relabeled = dict(article, level="B", subjects=[{"subject_id": 9829, "subject_name": "新专题"}])
    edited = dict(relabeled, modified_time=BEFORE - 1, content="修订稿")
    for i, row in enumerate((article, relabeled, article, edited)):
        assert save_page(db, page("all", [row], i), uuid4()).observations == 1
    # An old page replay is idempotent. A newly discovered channel may carry an older revision.
    assert save_page(db, page("all", [relabeled], 1), uuid4()).observations == 0
    assert save_page(db, page("watch", [article], 4), uuid4()).observations == 1
    assert db.execute("""
        SELECT a.content, a.level, a.has_label_variants, a.has_text_variants, v.raw_json
        FROM news.articles a JOIN news.observations o ON o.observation_id=a.selected_observation_id
        JOIN news.versions v ON v.news_key=a.news_key AND v.payload_hash=o.payload_hash
        WHERE a.news_key=%s
    """, (key,)).fetchone() == ("修订稿", "B", True, True, edited)
    assert db.execute("SELECT count(*) FROM news.versions WHERE news_key=%s", (key,)).fetchone() == (3,)
    assert db.execute("SELECT count(*) FROM news.observations WHERE news_key=%s", (key,)).fetchone() == (5,)
    assert db.execute("""
        SELECT subject_id FROM news.article_subjects WHERE news_key=%s ORDER BY subject_id
    """, (key,)).fetchall() == [(1103,), (9829,)]


def test_bad_rows_quarantined_and_no_partial_article(db, article):
    bad = dict(article, id=uuid4().hex, bold=2**40)
    invalid_ref = dict(article, stock_list=[{"StockID": "sz000001", "name": {"bad": True}}])
    rows = [None, {}, dict(article, ctime=BEFORE), bad, invalid_ref, article, article]
    result = save_page(db, page("all", rows), uuid4())
    assert result.status == "partial" and result.observations == 1
    assert db.execute("""
        SELECT raw_count, unique_count, duplicate_count, rejected_count FROM system.crawl_tasks
        WHERE task_id=%s
    """, (result.task_id,)).fetchone() == (7, 1, 1, 5)
    rejected = db.execute("SELECT raw_payload FROM system.rejected_items WHERE task_id=%s",
                          (result.task_id,)).fetchall()
    assert len(rejected) == 5 and bad in [json.loads(r[0]) for r in rejected]
    assert not db.execute("SELECT 1 FROM news.articles WHERE news_key=%s", ("cls:" + bad["id"],)).fetchone()


def test_sample_seven_channels_rollback_and_failure(db, article):
    called = []

    def fetch(code, category, last_time, count):
        called.append((code, category))
        assert (last_time, count) == (BEFORE, 1)
        if code == "red":
            return Page(code, BEFORE, AT, [], 3, "HTTP 503")
        return page(code, [article])

    assert not sample(db, SimpleNamespace(fetch_page=fetch), BEFORE, 1)
    assert called == [(k, "" if k == "all" else k) for k in
                      ("all", "red", "announcement", "watch", "hk_us", "fund", "remind")]
    assert not db.execute("SELECT 1 FROM news.articles WHERE news_key=%s", ("cls:" + article["id"],)).fetchone()
    # Commit the inner savepoint only. The fixture still rolls back the outer transaction.
    assert not sample(db, SimpleNamespace(fetch_page=fetch), BEFORE, 1, commit=True)
    assert db.execute("""
        SELECT count(*) FROM news.article_channels WHERE news_key=%s
    """, ("cls:" + article["id"],)).fetchone() == (6,)
    assert db.execute("""
        SELECT status, page_count, retry_count, error_message FROM system.crawl_tasks
        WHERE channel_code='red' AND batch_id=(
            SELECT t.batch_id FROM system.crawl_tasks t JOIN news.observations o USING (task_id)
            WHERE o.news_key=%s LIMIT 1
        )
    """, ("cls:" + article["id"],)).fetchone() == ("failed", 0, 3, "HTTP 503")
