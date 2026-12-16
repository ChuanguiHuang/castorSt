"""Exercise day boundaries and the 70-column archive without contacting CLS."""

from datetime import UTC, date, datetime
from io import BytesIO
import json
from unittest.mock import Mock
from uuid import uuid4

import pyarrow.parquet as pq
import pytest

from backend.app.archive.parquet import daily_table, write_checked
from backend.app.collectors.cls.client import Page
from backend.app.collectors.cls.historical import day_bounds, day_pages
from backend.app.core.config import ROOT, data_root
from backend.app.database.news import save_page
from scripts.local_db import connect


DAY = date(2026, 12, 14)
START, END = day_bounds(DAY)


def test_relative_data_root_is_project_relative(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CASTOR_DATA_ROOT", "data")
    assert data_root() == ROOT / "data"
    monkeypatch.setenv("CASTOR_DATA_ROOT", str(tmp_path))
    assert data_root() == tmp_path


def _page(cursor, items):
    return Page("all", cursor, datetime.now(UTC), [
        {"id": key, "ctime": START + offset} for key, offset in items
    ])


def test_out_of_order_and_same_second_boundary():
    assert (START, END) == (1797177600, 1797264000)
    client = Mock()
    client.fetch_page.side_effect = [
        _page(END, [(7, 75), (6, 30), (5, 15), (4, 20)]),
        _page(START+31, [(6, 30), (5, 15), (4, 20), (3, 20), (2, 0), (1, -1), (8, -2), (9, -3)]),
    ]
    pages = list(day_pages(client, "all", "", DAY, pause=0))
    assert client.fetch_page.call_args_list[1].args[-1] == START + 31
    assert [row["id"] for page, _, _ in pages for row in page.rows] == [7, 6, 5, 4, 3, 2]


def test_out_of_order_tail_does_not_stall_day():
    client = Mock()
    client.fetch_page.side_effect = [
        _page(END, [(7, 80), (6, 60), (5, 86399), (4, 20), (3, 10)]),
        _page(END-1, [(7, 80), (6, 60), (4, 20), (3, 10), (2, 10),
                      (1, -1), (8, -2), (9, -3)]),
    ]
    pages = list(day_pages(client, "all", "", DAY, pause=0))
    assert client.fetch_page.call_args_list[1].args[-1] == END - 1
    assert [r["id"] for page, _, _ in pages for r in page.rows] == [7, 6, 5, 4, 3, 2]


def test_stalled_page_fails_closed():
    client = Mock()
    client.fetch_page.return_value = _page(END, [(v, 80) for v in range(1, 51)])
    with pytest.raises(RuntimeError, match="无法继续翻页"):
        list(day_pages(client, "all", "", DAY, pause=0))


def test_archive_roundtrip_and_original_labels():
    key = uuid4().hex
    raw = {"id": key, "ctime": START, "tags": ["原标签"], "subjects": [
        {"subject_name": "旧专题", "subject_id": 12, "article_id": 7},
        {"subject_name": "无统一编号的指数", "subject_id": 0}],
        "funds": None, "stock_list": [{"StockID": "sz000001", "name": "平安银行"}],
        "extra": {"source": "test"}, "type": -1}
    revised = dict(raw, tags=[], subjects=[], stock_list=[], modified_time=START + 30)
    with connect("castor_app") as db, db.transaction(force_rollback=True):
        for channel, item in [("all", raw), ("red", revised)]:
            result = save_page(db, Page(channel, END, datetime.now(UTC), [item]), uuid4(), "historical")
            assert result.status == "success"
        db.execute("SET CONSTRAINTS ALL IMMEDIATE")
        table = daily_table(db, DAY)
        buf = BytesIO()
        write_checked(table, buf)
        assert table.num_columns == 70
        rows = pq.ParquetFile(buf).read().to_pylist()
        row, = [r for r in rows if r["id"] == key]
        assert row["source_channels"] == ["all", "red"]
        assert row["publish_date"] == DAY and row["published_at"].hour == 0
        assert row["stock_list"] == [] and row["funds"] is None
        assert row["stock_refs_all"][0]["StockID"] == "sz000001"
        assert row["subject_refs_all"][0]["article_id"] == "7"
        assert row["subject_refs_all"][1]["subject_name"] == "无统一编号的指数"
        assert db.execute("SELECT subject_id FROM news.article_subjects WHERE news_key=%s",
                          ("cls:" + key,)).fetchall() == [(12,)]
        assert row["tags"] == "[]" and json.loads(row["tags_all"]) == ["原标签"]
        assert [json.loads(o["raw_json"]) for o in row["observations"]] == [raw, revised]
