"""Read-only integration checks for the CLS archive and calendar."""
import asyncio
from datetime import date, datetime

import psycopg
import pyarrow as pa
import pyarrow.parquet as pq

import httpx
import pytest

from backend.app.api.reader import app
from backend.app.core.config import data_root
from backend.app.services import live_reader


@pytest.fixture(scope="module")
def get():
    if not (data_root() / "parquet/cls/2026/01").is_dir():
        pytest.skip("No local January 2026 CLS archive")

    async def request(path, params):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://test") as client:
            return await client.get(path, params=params)

    def fetch(path="/api/news", **params):
        params.setdefault("month", "2026-01")
        return asyncio.run(request(path, params))

    return fetch


def test_channel_union_and_projection(get):
    page = get().json()
    assert page["total"] == page["counts"]["all"] == 18852
    assert page["counts"]["red"] == 2236
    assert sum(page["counts"].values()) > page["total"]
    assert "body" not in page["items"][0]
    # This item only appeared in the company channel.
    assert get(day=30, order="newest").json()["items"][0]["id"] == "2276271"


def test_priority_and_text(get):
    page = get(day=30).json()
    assert page["total"] == 974
    item = page["items"][0]
    assert item["level"] == "A"
    detail = get("/api/news/" + item["id"]).json()
    assert detail["article"]["body"].startswith("财联社1月30日电")
    assert all(article["id"] != item["id"] for article in detail["related"])
    assert any("白银" in article["title"] for article in detail["related"])
    short = get(ids="2276261").json()["items"][0]
    assert not short["title"] and short["preview"].startswith("财联社")
    assert get(ids="").json()["total"] == 0


def test_topic_stock_intersection_and_paging(get):
    assert get(subject="11575").json()["total"] == 153
    search = dict(subject="11575", stock="sz002202")
    page = get(**search).json()
    assert page["total"] == 8
    assert get(**search, q="金风科技", offset=4).json()["items"] == page["items"][4:]
    assert get(**search, order="oldest").json()["items"] == get(
        **search, order="newest").json()["items"][::-1]


@pytest.mark.parametrize("params", [{"day": 0}, {"day": 32}, {"day": "2026-02-01"},
                                     {"offset": -1}, {"limit": 101}, {"channel": "other"}])
def test_reject_invalid_queries(get, params):
    assert get(**params).status_code == 422


def test_missing_article(get):
    assert get("/api/news/not-in-archive").status_code == 404


@pytest.fixture
def archive_api(tmp_path, monkeypatch):
    monkeypatch.setattr(live_reader, "data_root", lambda: tmp_path)
    monkeypatch.setattr(live_reader, "today", lambda: date(2026, 12, 16))

    def offline(role):
        raise psycopg.OperationalError("offline")

    monkeypatch.setattr(live_reader, "connect", offline)

    async def request(path, params):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://test") as client:
            return await client.get(path, params=params)

    def fetch(path="/api/news", **params):
        return asyncio.run(request(path, params))

    def publish(day, key, stocks=None):
        stamp = datetime.fromisoformat(day + "T12:10:20+08:00")
        path = tmp_path / "parquet/cls" / stamp.strftime("%Y/%m/%Y%m%d.parquet")
        path.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.Table.from_pylist([dict(
            id=key, published_at=stamp, level="B", title="新闻" + key, content="正文" + key,
            source_channels=["all"], subject_refs_all=[], stock_refs_all=stocks or [],
        )]), path)

    return fetch, publish


def test_headlines_share_only_their_own_cls_securities_with_details(archive_api):
    fetch, publish = archive_api
    index = {"StockID": "sh000001", "name": "上证指数"}
    bank = {"StockID": "sz000001", "name": "平安银行"}
    publish("2026-11-12", "one", [index, bank])
    publish("2026-11-13", "two", [index])
    publish("2026-11-14", "none")
    items = {item["id"]: item for item in fetch(month="2026-11").json()["items"]}
    detail = fetch("/api/news/one", month="2026-11").json()
    assert items["one"]["stocks"] == detail["article"]["stocks"] == [
        {"id": "sh000001", "name": "上证指数"}, {"id": "sz000001", "name": "平安银行"}]
    assert items["none"]["stocks"] == []
    assert detail["related"][0]["stocks"] == items["two"]["stocks"] == items["one"]["stocks"][:1]
    assert "body" not in items["one"] and "subjects" not in items["one"]
    assert fetch(month="2026-11", stock="sz000001").json()["items"] == [items["one"]]


def test_archive_calendar_discovers_actual_months(archive_api):
    fetch, publish = archive_api
    publish("2021-04-17", "early")
    publish("2026-01-25", "january")
    publish("2026-11-25", "november")
    calendar = fetch("/api/calendar").json()
    assert [(m["month"], m["days"]) for m in calendar] == [
        ("2021-04", [17]), ("2026-01", [25]), ("2026-11", [25]), ("2026-12", [16])]
    assert not any(m["sample"] for m in calendar)
    assert fetch(month="2021-04").json()["items"][0]["id"] == "early"
    assert fetch(month="2026-11", day=25).json()["total"] == 1
    assert fetch(month="2026-02", day=29).status_code == 422
    assert fetch(month="2027-01").status_code == 422


def test_february_only_serves_published_entries(archive_api):
    fetch, publish = archive_api
    publish("2026-01-25", "january")
    publish("2026-02-01", "february")
    page = fetch(month="2026-02").json()
    assert page["total"] == 1 and page["items"][0]["id"] == "february"
    assert page["items"][0]["sample_source"] is None
    assert fetch("/api/news/february", month="2026-02").json()["article"]["body"] == "正文february"
    assert fetch("/api/news/sample-2026-02-january", month="2026-02").status_code == 404
    assert fetch("/api/options", month="2026-02").status_code == 200
    publish("2026-02-28", "late")
    assert fetch(month="2026-02").json()["total"] == 2
    assert fetch("/api/calendar").json()[1]["days"] == [1, 28]


def test_default_is_current_month_and_missing_day_is_not_copied(archive_api, monkeypatch):
    fetch, publish = archive_api
    publish("2026-01-25", "january")
    publish("2026-12-14", "december")
    class EmptyDB:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, sql, params):
            assert params[0] == date(2026, 12, 1)
            assert params[2] == [date(2026, 12, 14)]
            return self

        def fetchone(self):
            return (None,)

    monkeypatch.setattr(live_reader, "connect", lambda role: EmptyDB())
    assert fetch().json()["items"][0]["id"] == "december"
    assert fetch(month="2026-12", day=15).json()["items"] == []
    assert fetch("/api/news/december").status_code == 200


def test_database_days_merge_with_real_archives(archive_api, monkeypatch):
    fetch, publish = archive_api
    publish("2026-11-25", "archived")
    def extra_days(existing, current):
        assert existing == {date(2026, 11, 25)}
        return [date(2026, 11, 26), current]

    monkeypatch.setattr(live_reader, "database_dates", extra_days)
    assert fetch("/api/calendar").json() == [
        {"month": "2026-11", "days": [25, 26], "sample": False},
        {"month": "2026-12", "days": [16], "sample": False},
    ]


def test_subject_union_counts_and_pages(get):
    metals, gold = "1171", "1483"
    def load(subject, **params):
        return get(day=30, subject=subject, limit=100, **params).json()

    first, second = load(metals), load(gold)
    merged = load([metals, gold])
    expected = {row["id"] for row in first["items"] + second["items"]}
    assert (first["total"], second["total"], merged["total"]) == (54, 36, 62)
    assert len(expected) == merged["counts"]["all"] == len(merged["items"])
    assert {row["id"] for row in merged["items"]} == expected
    assert load([gold, metals, gold]) == merged
    assert load([metals, gold], channel="red")["total"] == merged["counts"]["red"]
    assert load([metals, gold], q="白银")["total"] < merged["total"]
    anchor = merged["items"][54]["id"]
    anchored = get(day=30, subject=[metals, gold], anchor=anchor).json()
    assert anchored["offset"] == 50
    assert anchored["items"] == merged["items"][50:]
    assert get(day=30, subject=[metals, gold], anchor="missing").json()["offset"] == 0


def test_union_respects_stock_and_saved_ids(get):
    params = dict(stock="sz002202", limit=100)
    subjects = ["11575", "1321"]
    union = get(subject=subjects, **params).json()
    ids = {row["id"] for topic in subjects for row in get(subject=topic, **params).json()["items"]}
    assert len(ids) == union["total"] == len(union["items"])
    assert {a["id"] for a in union["items"]} == ids
    picked = union["items"][0]["id"]
    assert get(subject=subjects, ids=picked, **params).json()["items"] == union["items"][:1]
