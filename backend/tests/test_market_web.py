"""Watchlist API tests with temporary configuration and no upstream traffic."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
import secrets
from threading import Barrier

import httpx
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from backend.app.api import market_access
from backend.app.api.reader import app
from backend.app.collectors.ths.market import Market, SH, codes_from
from backend.app.services import market_auth, market_reader, watchlist


BASE = "http://127.0.0.1:5173"
HEADERS = {"Origin": BASE, "X-CastorSt": "watchlist"}
URL = "/api/market/watchlist"
A, B, C = "600519.SH", "000001.SZ", "000858.SZ"
ETF = "588170.SH"
ETF_NAME = "科创半导体ETF华夏"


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
        assert params["asset_type"] == "a-share,fund-etf"
        if params["q"] in (ETF_NAME, "588170", ETF):
            return {"item": [
                dict(thscode=ETF, name=ETF_NAME, asset_type="fund-etf"),
                dict(thscode="588170.SZ", name="场外基金", asset_type="fund-otc"),
                dict(thscode="588171.SH", name="其他基金", asset_type="fund-lof"),
                dict(thscode="588172.SH", name="已退市", asset_type="fund-etf", end_date="20251231"),
            ]}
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
    assert match.json() == [{"thscode": C, "name": "五粮液", "asset_type": "a-share"}]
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


def test_daily_bars_stock_and_etf(web, monkeypatch):
    original = web.get(URL).json()
    assert web.put(URL, json={**original, "stocks": [A, ETF]}).status_code == 200
    day = datetime.now(SH).replace(hour=0, minute=0, second=0, microsecond=0)
    calls = []

    def daily(self, endpoint, **params):
        calls.append((endpoint, params))
        return {"item": [dict(thscode=params["thscode"], date_ms=int((day - timedelta(days=i)).timestamp() * 1000),
                              open_price=1.2, high_price=1.4, low_price=1.1, close_price=1.345, volume=1200)
                         for i in range(145)]}

    monkeypatch.setattr(watchlist.THSClient, "fetch", daily)
    path = "/api/market/daily-bars"
    assert web.get(path, params={"thscode": B}).status_code == 422
    assert not calls
    for code, endpoint in ((A, "a-share/prices/historical"), (ETF, "fund/market/historical")):
        response = web.get(path, params={"thscode": code.lower()})
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        bars = response.json()
        assert [bar["day"] for bar in bars] == [(day - timedelta(days=i)).date().isoformat()
                                               for i in reversed(range(140))]
        assert bars[-1] == dict(day=day.date().isoformat(), open=1.2, high=1.4, low=1.1, close=1.345, volume=1200)
        request_path, params = calls.pop()
        assert request_path == endpoint and params["thscode"] == code and params["interval"] == "1d"
        assert params.get("adjust") == ("forward" if code == A else None)


def test_daily_bars_missing_and_invalid_data(web, monkeypatch):
    path = "/api/market/daily-bars?thscode=" + A
    rows = []
    monkeypatch.setattr(watchlist.THSClient, "fetch", lambda *a, **kw: {"item": rows})
    assert web.get(path).json() == []
    bar = dict(thscode=A, date_ms=int(datetime.now(SH).timestamp() * 1000),
               open_price=12, high_price=14, low_price=11, close_price=13, volume=100)
    for invalid in ([bar, bar], [dict(bar, thscode=B)], [dict(bar, date_ms=0)],
                    [dict(bar, high_price=12)], [dict(bar, close_price=None)], [dict(bar, volume=-1)]):
        rows[:] = invalid
        result = web.get(path)
        assert result.status_code == 503 and "日 K" in result.json()["detail"]


PUBLIC = "https://stocks.example.test"
SESSION = "/api/market/session"


@pytest.fixture
def access(web, monkeypatch, tmp_path):
    password = "测试@" + secrets.token_urlsafe(8)
    monkeypatch.setenv("CASTOR_MARKET_ORIGINS", f"https://other.example.test, {PUBLIC}")
    monkeypatch.setattr(market_auth, "path", lambda: tmp_path / "private" / "access.sqlite3")
    market_auth.set_password(password)
    headers = {"X-Forwarded-Proto": "https", "Origin": PUBLIC, "X-CastorSt": "watchlist",
               "Sec-Fetch-Site": "same-origin"}
    return headers, {"password": password}


def test_public_watchlist_login_edit_logout(web, access, monkeypatch):
    headers, credentials = access
    monkeypatch.setattr(market_reader, "quotes", lambda: {"rows": [], "state": "ok"})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url=PUBLIC, headers=headers) as client:
            original = watchlist.watchlist()
            for url in (URL, "/api/market/quotes", "/api/market/search?q=000858",
                        "/api/market/daily-bars?thscode=" + A, "/api/market/intraday",
                        "/api/market/intraday/samples?thscode=" + A,
                        "/api/market/limit-pools", "/api/market/limit-pools/dates"):
                assert (await client.get(url)).status_code == 401
            assert (await client.put(URL, json={**original, "stocks": []})).status_code == 401
            assert watchlist.watchlist() == original
            bad = await client.post(SESSION, json={"password": secrets.token_urlsafe(12)})
            assert bad.status_code == 401 and not client.cookies
            result = await client.post(SESSION, json=credentials)
            assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
            assert all(s in result.headers["set-cookie"] for s in
                       ("__Host-", "HttpOnly", "Secure", "SameSite=strict", "Path=/", "Max-Age=2592000"))
            cookie = client.cookies[market_access.COOKIE]
            stored = market_auth.path().read_bytes()
            assert cookie.encode() not in stored and credentials["password"].encode() not in stored
            assert market_auth.path().stat().st_mode & 0o777 == 0o600
            assert (await client.get("/api/market/quotes")).json()["public"] is True
            assert (await client.get(URL)).json() == original
            assert (await client.get("/api/market/search?q=000858")).json()[0]["thscode"] == C
            edit = {**original, "stocks": [C, A]}
            for extra in ({"Origin": "https://other.example.test"}, {"Origin": ""},
                          {"Sec-Fetch-Site": "cross-site"}, {"X-CastorSt": ""}):
                assert (await client.put(URL, json=edit, headers=extra)).status_code == 403
            assert watchlist.watchlist() == original
            assert (await client.put(URL, json=edit)).json()["stocks"] == [C, A]
            assert (await client.put(URL, json=edit)).status_code == 409
            assert (await client.delete(SESSION)).status_code == 200 and not client.cookies
            client.cookies.set(market_access.COOKIE, cookie)
            assert (await client.get(URL)).status_code == 401

    asyncio.run(scenario())
    assert web.get(URL).json()["stocks"] == [C, A]


def test_proxy_origin_and_session_expiry(web, access, monkeypatch):
    base_headers, credentials = access
    now = 1_800_000_000
    monkeypatch.setattr(market_auth, "time", lambda: now)

    async def scenario():
        nonlocal now
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url=PUBLIC, headers=base_headers) as client:
            for headers in ({"Host": "outside.example.test"}, {"Host": "localhost"},
                            {"X-Forwarded-Proto": "http"}, {"X-Forwarded-Proto": "https,http"},
                            {"Origin": "null"}):
                assert (await client.post(SESSION, headers=headers)).status_code == 403
            del client.headers["Origin"]
            assert (await client.post(SESSION)).status_code == 403
            assert (await client.post(SESSION, headers={"Origin": PUBLIC}, json=credentials)).status_code == 200
            now += 30 * 86400 - 1
            assert (await client.get(URL)).status_code == 200
            now += 1
            assert (await client.get(URL)).status_code == 401
            monkeypatch.setattr(market_auth, "path", lambda: watchlist.path().with_name("not-configured"))
            assert (await client.post(SESSION, headers={"Origin": PUBLIC}, json=credentials)).status_code == 503
            assert not market_auth.path().exists()
            monkeypatch.delenv("CASTOR_MARKET_ORIGINS")
            assert (await client.get(URL)).status_code == 403

    asyncio.run(scenario())
    assert web.get(URL, headers={"X-Forwarded-Proto": "https"}).status_code == 403
    assert web.get(URL, headers={"X-Forwarded-For": "192.0.2.1"}).status_code == 403
    assert web.get(URL).status_code == 200


def test_password_rotation_revokes_all_browsers(access):
    headers, credentials = access

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url=PUBLIC, headers=headers) as client:
            assert (await client.post(SESSION, json=credentials)).status_code == 200
            first = client.cookies[market_access.COOKIE]
            client.cookies.clear()
            assert (await client.post(SESSION, json=credentials)).status_code == 200
            second = client.cookies[market_access.COOKIE]
            assert first != second and market_auth.valid(first) and market_auth.valid(second)
            new = secrets.token_urlsafe(14)
            market_auth.set_password(new)
            assert not market_auth.valid(first) and not market_auth.valid(second)
            assert (await client.get(URL)).status_code == 401
            assert (await client.post(SESSION, json=credentials)).status_code == 401
            assert (await client.post(SESSION, json={"password": new})).status_code == 200

    asyncio.run(scenario())


def test_password_throttle_does_not_block_an_existing_session(access, monkeypatch):
    headers, credentials = access
    now = 1_800_000_000
    monkeypatch.setattr(market_auth, "time", lambda: now)

    async def scenario():
        nonlocal now
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url=PUBLIC, headers=headers) as client:
            assert (await client.post(SESSION, json=credentials)).status_code == 200
            assert (await client.post(SESSION, json={"password": ""})).status_code == 400
            malformed = await client.post(SESSION, content=br'{"password":"\ud800"}')
            assert malformed.status_code == 400
            for _ in range(5):
                assert (await client.post(SESSION, json={"password": "wrong"})).status_code == 401
            blocked = await client.post(SESSION, json=credentials)
            assert blocked.status_code == 429 and blocked.headers["retry-after"] == "300"
            assert (await client.get(URL)).status_code == 200
            now += 300
            assert (await client.post(SESSION, json=credentials)).status_code == 200

    asyncio.run(scenario())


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
        return {c: {"name": n, "asset_type": "a-share"} for c, n in [(C, "五粮液"), ("600036.SH", "招商银行")]}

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


@pytest.mark.parametrize("query", [ETF_NAME, "588170", ETF, "SH:588170"])
def test_etf_search(web, query):
    result = web.get("/api/market/search", params={"q": query})
    assert result.json() == [{"thscode": ETF, "name": ETF_NAME, "asset_type": "fund-etf"}]


def test_etf_save_reload_reorder_and_remove(web, monkeypatch):
    original = web.get(URL).json()
    mixed = web.put(URL, json={**original, "stocks": [A, ETF, B, ETF]}).json()
    assert mixed["stocks"] == [A, ETF, B]
    assert json.loads(watchlist.path().read_text())["etfs"] == {ETF: ETF_NAME}
    watchlist.securities.cache.clear()
    monkeypatch.setattr(watchlist, "lookup", lambda _: pytest.fail("unexpected metadata request"))
    changed = web.put(URL, json={**mixed, "stocks": [ETF, B, A]}).json()
    def offline():
        raise RedisConnectionError()

    monkeypatch.setattr(market_reader, "reader", offline)
    rows = web.get("/api/market/quotes").json()["rows"]
    assert rows[0]["name"] == ETF_NAME and rows[0]["asset_type"] == "fund-etf"
    assert rows[1]["asset_type"] == "a-share"
    assert web.put(URL, json={**changed, "stocks": [A, B]}).json() == original
    assert json.loads(watchlist.path().read_text()) == {"stocks": [A, B]}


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
    assert web.get("/api/market/intraday").status_code == 503
    assert web.get("/api/market/intraday/samples?thscode=" + A).status_code == 503
    assert data["stocks"] == [A, B]
    assert web.put(URL, json={"version": data["version"], "stocks": [B]}).status_code == 200
    assert web.get("/healthz").status_code == 200


def test_intraday_only_reads_todays_watchlist(web, monkeypatch):
    today = datetime.now(SH).date()

    class Reader:
        def intraday(self, day, codes):
            assert day == today and codes == [A, B]
            return {A: [(570, 11.2), (780, 10.9)], B: []}

    monkeypatch.setattr(market_reader, "reader", Reader)
    res = web.get("/api/market/intraday")
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    assert res.json() == {"day": today.isoformat(), "series": {A: [[570, 11.2], [780, 10.9]], B: []}}


def test_samples_validate_watchlist_and_offset(web, monkeypatch):
    today = datetime.now(SH).date()
    stamp = int(datetime.now(SH).timestamp() * 1000)

    class Reader:
        def samples(self, day, code, offset):
            assert day == today and code == A and offset == 2
            return offset, [[stamp, 18.55]]

    monkeypatch.setattr(market_reader, "reader", Reader)
    url = "/api/market/intraday/samples"
    assert web.get(url, params={"thscode": C}).status_code == 422
    assert web.get(url, params={"thscode": A, "offset": -1}).status_code == 422
    res = web.get(url, params={"thscode": A.lower(), "offset": 2})
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    assert res.json() == {"day": today.isoformat(), "offset": 2, "points": [[stamp, 18.55]]}


def test_shanghai_sessions():
    start = datetime(2026, 12, 16, 9, 30, tzinfo=SH)
    assert market_reader.session(start, False) == "holiday"
    assert market_reader.session(start, None) == "unknown"
    for minutes, state in [(-1, "before"), (0, "live"), (121, "break"), (210, "live"), (330, "closed")]:
        assert market_reader.session(start + timedelta(minutes=minutes), True) == state
