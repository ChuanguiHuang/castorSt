"""Watchlist API tests with temporary configuration and no upstream traffic."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
from threading import Barrier

import httpx
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from backend.app.api.reader import app
from backend.app.collectors.ths.market import Market, SH, codes_from
from backend.app.services import market_reader, watchlist


BASE = "http://127.0.0.1:5173"
HEADERS = {"Origin": BASE, "X-CastorSt": "watchlist"}
URL = "/api/market/watchlist"
A, B, C = "600519.SH", "000001.SZ", "000858.SZ"


class LocalClient:
    async def request(self, method, path, **kwargs):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url=BASE, headers=HEADERS) as client:
            return await client.request(method, path, **kwargs)

    def get(self, path, **kwargs):
        return asyncio.run(self.request("GET", path, **kwargs))

    def put(self, path, **kwargs):
        return asyncio.run(self.request("PUT", path, **kwargs))


@pytest.fixture
def web(monkeypatch, tmp_path):
    path = tmp_path / "watchlist.json"
    path.write_text(json.dumps({"stocks": [A, B]}))
    monkeypatch.setattr(watchlist, "path", lambda: path)
    monkeypatch.setattr(watchlist, "securities", watchlist.Securities())
    monkeypatch.setattr(market_reader, "securities", watchlist.securities)
    monkeypatch.setattr(watchlist, "settings", lambda: {"HITHINK_FINANCE_API_KEY": "test-only"})
    monkeypatch.delenv("CASTOR_IN_COMPOSE", raising=False)

    def fake_fetch(self, endpoint, **params):
        assert endpoint == "meta/tickers/search"
        return {"item": [
            dict(thscode=C, name="五粮液", asset_type="a-share"),
            dict(thscode="000858.SH", name="指数", asset_type="index"),
            dict(thscode="000858.BJ", name="退市", asset_type="a-share", end_date="2026-01-01"),
        ]}

    monkeypatch.setattr(watchlist.THSClient, "fetch", fake_fetch)
    return LocalClient()


def test_search_save_reload_and_conflict(web):
    original = web.get(URL).json()
    match = web.get("/api/market/search", params={"q": "五粮液"})
    assert match.json() == [{"thscode": C, "name": "五粮液"}]
    assert match.headers["cache-control"] == "no-store"
    changed = web.put(URL, json={**original, "stocks": [B, C.lower(), A, C]})
    assert changed.status_code == 200
    assert changed.json()["stocks"] == codes_from(watchlist.path()) == [B, C, A]
    assert web.put(URL, json=original).status_code == 409
    assert web.get(URL).json() == changed.json()
    cleared = web.put(URL, json={**changed.json(), "stocks": []})
    assert cleared.json()["stocks"] == codes_from(watchlist.path()) == []


def test_invalid_and_cross_origin_never_modify_config(web):
    original = web.get(URL).json()
    for code in ["123", "000858.OF", "000858.SH"]:
        assert web.put(URL, json={**original, "stocks": [code]}).status_code == 422
    for headers in ({"Origin": "http://elsewhere.invalid"}, {"X-CastorSt": ""},
                    {"Sec-Fetch-Site": "cross-site"}, {"Host": "elsewhere.invalid:5173"}):
        assert web.put(URL, headers=headers, json={**original, "stocks": []}).status_code == 403
    assert web.get(URL).json() == original


def test_concurrent_edits_only_one_wins(web):
    barrier = Barrier(2)
    version = web.get(URL).json()["version"]

    def edit(code):
        barrier.wait()
        try:
            return watchlist.save([code], version)["stocks"]
        except watchlist.Conflict:
            return None

    with ThreadPoolExecutor(2) as workers:
        result = list(workers.map(edit, (A, B)))
    assert result.count(None) == 1
    assert codes_from(watchlist.path()) in result


def test_batch_from_cold_cache_and_failed_replace(web, monkeypatch):
    def lookup(code):
        return {C: "五粮液", "600036.SH": "招商银行"}

    monkeypatch.setattr(watchlist, "lookup", lookup)
    loaded = web.get(URL).json()
    result = web.put(URL, json={**loaded, "stocks": [C, "600036.SH"]})
    assert result.json()["stocks"] == [C, "600036.SH"]

    def fail(*args):
        raise OSError("simulated write failure")

    with monkeypatch.context() as scoped:
        scoped.setattr(watchlist.os, "replace", fail)
        assert web.put(URL, json={**result.json(), "stocks": []}).status_code == 503
    assert web.get(URL).json() == result.json()


def test_quotes_filter_to_config_and_day(web, monkeypatch):
    now = datetime.now(SH)
    today = now.date()
    stamp = int(now.timestamp() * 1000)

    class DB:
        def hgetall(self, key):
            assert key == f"market:quotes:{today:%Y%m%d}"
            return {code: json.dumps({"source_time": ts, "last_price": 11})
                    for code, ts in [(C, stamp), (B, stamp - 86400000), (A, stamp)]}

        def hget(self, key, field):
            return json.dumps({"day": today.isoformat(), "state": "partial", "missing": [B]})

        def get(self, key):
            return "1"

    monkeypatch.setattr(market_reader, "reader", lambda: Market(DB()))
    data = web.get("/api/market/quotes").json()
    assert [item["thscode"] for item in data["rows"]] == [A, B]
    assert data["rows"][0]["last_price"] == 11
    assert "last_price" not in data["rows"][1] and data["rows"][1]["stale"]


def test_offline_redis_still_allows_management(web, monkeypatch):
    def offline():
        raise RedisConnectionError("unavailable")

    monkeypatch.setattr(market_reader, "reader", offline)
    data = web.get("/api/market/quotes").json()
    assert data["state"] == "offline"
    assert data["stocks"] == [A, B]
    assert web.put(URL, json={"version": data["version"], "stocks": [B]}).status_code == 200
    assert web.get("/healthz").status_code == 200


def test_shanghai_sessions():
    start = datetime(2026, 12, 16, 9, 30, tzinfo=SH)
    assert market_reader.session(start, False) == "holiday"
    assert market_reader.session(start, None) == "unknown"
    for minutes, state in [(-1, "before"), (0, "live"), (121, "break"), (210, "live"), (330, "closed")]:
        assert market_reader.session(start + timedelta(minutes=minutes), True) == state
