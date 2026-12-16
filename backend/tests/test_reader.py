"""Read-only integration checks for the CLS archive and calendar."""
import asyncio

import httpx
import pytest

from backend.app.api.reader import app
from backend.app.core.config import data_root


@pytest.fixture(scope="module")
def get():
    if not (data_root() / "parquet/cls/2026/01").is_dir():
        pytest.skip("No local January 2026 CLS archive")

    async def request(path, params):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://test") as client:
            return await client.get(path, params=params)

    def fetch(path="/api/news", **params):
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


def test_calendar_bounds_and_month_totals(get):
    assert get("/api/calendar").json()[:2] == [
        {"month": "2026-01", "days": list(range(1, 32)), "sample": False},
        {"month": "2026-02", "days": [1, 2, 3], "sample": True},
    ]
    assert get(month="2026-01").json() == get().json()
    assert get(month="2026-02").json()["total"] == 183 + 890 + 893
    assert get(month="2026-02", day=28).json()["total"] == 0
    assert get(month="2026-02", day=29).status_code == 422
    assert get(month="2026-03").status_code == 422


@pytest.mark.parametrize("day", [1, 2, 3])
def test_calendar_samples_preserve_source_and_isolate_ids(get, day):
    original = get(day=day + 24).json()
    preview = get(month="2026-02", day=day).json()
    assert original["counts"] == preview["counts"]
    real = original["items"][0]
    sample = preview["items"][0]
    assert real["sample_source"] is None
    assert sample["month"] == "2026-02" and sample["day"] == day
    assert sample["sample_source"] == f"2026-01-{day + 24}"
    assert real["id"] != sample["id"]
    assert get(ids=sample["id"]).json()["total"] == 0
    assert get(month="2026-02", ids=real["id"]).json()["total"] == 0
    detail = get("/api/news/" + sample["id"]).json()
    source = get("/api/news/" + real["id"]).json()
    assert detail["article"]["body"] == source["article"]["body"]
    assert all(item["month"] == "2026-02" for item in detail["related"])
    assert all(item["month"] == "2026-01" for item in source["related"])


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
