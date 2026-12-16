"""Replay without upstream requests. Optional Redis tests use isolated expiring keys."""
from datetime import date, datetime, time, timedelta
import json
import os
from uuid import uuid4

import pytest

from backend.app.collectors.ths.archive import (
    BOARD_FILES, DATASETS, POOLS, archive, atomic_write, directory, read_pool, verified,
)
from backend.app.collectors.ths.client import BOARDS, DataError, THSClient, board_counts
from backend.app.collectors.ths.market import Market, SH, codes_from, connect, expiry, settings, watchlist_config
from backend.app.collectors.ths.scheduler import Scheduler


DAY = date(2026, 12, 15)
A, B = "600519.SH", "000001.SZ"
ETF = "588170.SH"


def test_watchlist(tmp_path):
    path = tmp_path / "watchlist.json"
    path.write_text('{"stocks":["600519.sh", "000001.SZ","600519.SH"]}')
    assert codes_from(path) == [A, B]
    for raw in ("{}", "[]", '{"stocks":["000001"]}', '{"stocks":[""]}'):
        path.write_text(raw)
        with pytest.raises(ValueError):
            codes_from(path)


def test_empty_never_requests_market(monkeypatch):
    with THSClient("fake") as client:
        monkeypatch.setattr(client, "fetch", lambda *a, **k: pytest.fail("unexpected HTTP"))
        assert client.quotes([], {}) == {}


def test_etf_only_batches_and_mixed_quotes(monkeypatch):
    client = THSClient("fake")
    calls = []
    funds = {f"{588170+i}.SH": f"ETF{i}" for i in range(101)}

    def fetch(path, **params):
        fund = path == "fund/market/snapshot"
        assert set(params) == ({"thscode"} if fund else {"thscodes"})
        group = params["thscode" if fund else "thscodes"].split(",")
        calls.append((path, len(group)))
        assert all((code in funds) == fund for code in group)
        return dict(timestamp=678 if fund else 123, item=[
            dict(thscode=c, last_price=0.819, volume=123, name=None if fund else "股票") for c in group])

    monkeypatch.setattr(client, "fetch", fetch)
    assert len(client.quotes(list(funds), {}, etfs=funds)) == 101
    assert calls == [("fund/market/snapshot", 100), ("fund/market/snapshot", 1)]
    quotes = client.quotes([ETF, A], {}, etfs={ETF: "科创半导体ETF华夏"})
    assert quotes[ETF]["name"] == "科创半导体ETF华夏" and quotes[ETF]["last_price"] == 0.819
    assert quotes[A]["source_time"] == 123 and quotes[ETF]["source_time"] == 678
    assert calls[-2:] == [("a-share/prices/snapshot", 1), ("fund/market/snapshot", 1)]


def test_invalid_etf_config(tmp_path):
    path = tmp_path / "watchlist.json"
    for etfs in ([], {B: "ETF"}, {A: ""}):
        path.write_text(json.dumps({"stocks": [A], "etfs": etfs}))
        with pytest.raises(ValueError):
            watchlist_config(path)


def test_batch_size_and_code_filter(monkeypatch):
    client = THSClient("fake")
    batches = []

    def fetch(path, *, thscodes):
        codes = thscodes.split(",")
        batches.append(len(codes))
        return dict(timestamp=1234, item=[dict(thscode=c, name="A") for c in codes])

    monkeypatch.setattr(client, "fetch", fetch)
    codes = [f"{n:06d}.SZ" for n in range(501)]
    assert list(client.quotes(codes, {})) == codes and batches == [500, 1]
    monkeypatch.setattr(client, "fetch", lambda *a, **k: dict(timestamp=1234, item=[dict(thscode=B)]))
    with pytest.raises(DataError):
        client.quotes([A], {})


def test_rate_limit_pauses_requests(monkeypatch):
    client = THSClient("fake")
    requests = []

    class Limited:
        status_code = 429
        headers = {"Retry-After": "60"}

    def fetch(*args, **kwargs):
        requests.append(args)
        return Limited()

    monkeypatch.setattr(client, "get", fetch)
    for _ in range(2):
        with pytest.raises(DataError):
            client.trading_days()
    assert len(requests) == 1


def test_pages(monkeypatch):
    client = THSClient("fake")
    invalid = False

    def fetch(url, **params):
        start = (params["page"] - 1) * 200
        assert params["date_ms"] == 1797264000000
        rows = [{"thscode": f"{i:06d}.SZ"} for i in range(start, min(start+200, 201))]
        if invalid and start:
            rows[0]["thscode"] = "000000.SZ"
        return {"pagination": {"total": 201, "pages": 2, "page": params["page"], "size": 200},
                "item": rows, "timestamp": 1797318000000}

    monkeypatch.setattr(client, "fetch", fetch)
    assert len(client.pool("limit_down", DAY)["item"]) == 201
    invalid = True
    with pytest.raises(DataError):
        client.pool("limit_up", DAY)


def board_data(kind, day=DAY):
    rows = [{"thscode": A, "range_days": n} for n in [1, 3, 10]]
    return dict(board_type=kind, trade_date=day.isoformat(), count=3, stock_count=1,
                stock_items=rows if kind != "hot_money" else [],
                hot_money_items=[] if kind != "hot_money" else [
                    dict(name="甲", buying=12, rows=[dict(rows[0], hot_money_item_net_value=12)]),
                    dict(name="乙", buying=-5, rows=[dict(rows[0], hot_money_item_net_value=-5)]),
                ])


def test_leaderboard(monkeypatch):
    client = THSClient("fake")
    wrong = False

    def fetch(url, **params):
        assert params["date"] == DAY.isoformat()
        return board_data(params["board_type"], DAY - timedelta(days=1) if wrong else DAY)

    monkeypatch.setattr(client, "fetch", fetch)
    assert len(client.leaderboard(DAY)["boards"]["all"]["stock_items"]) == 3
    wrong = True
    with pytest.raises(DataError):
        client.leaderboard(DAY)


def test_incomplete_hot_money(monkeypatch):
    client = THSClient("fake")
    monkeypatch.setattr(client, "fetch", lambda url, **p: dict(
        board_type=p["board_type"], trade_date=p["date"], count=1, stock_count=1,
        stock_items=[dict(thscode=A)], hot_money_items=[{"rows": []}]))
    with pytest.raises(DataError, match="游资"):
        client.leaderboard(DAY)


@pytest.mark.parametrize("count,stocks", [(1, 1), (3, 2)])
def test_hot_money_counts_and_group_totals(count, stocks):
    data = dict(board_data("hot_money"), count=count, stock_count=stocks)
    assert board_counts(data, "hot_money", DAY) == dict(
        count=count, stock_count=stocks, groups=2, rows=2, stocks=1)
    group = data["hot_money_items"][0]
    group["rows"].append(dict(thscode=None, ticker="111012", hot_money_item_net_value=-2))
    with pytest.raises(DataError, match="净买入"):
        board_counts(data, "hot_money", DAY)
    group["buying"] = 10
    assert board_counts(data, "hot_money", DAY)["stocks"] == 2
    group["rows"][0]["hot_money_item_net_value"] = float("nan")
    with pytest.raises(DataError, match="净买入"):
        board_counts(data, "hot_money", DAY)


@pytest.mark.parametrize("kind", BOARDS)
def test_board_rejects_wrong_type_empty_and_missing_code(kind):
    data = board_data(kind)
    with pytest.raises(DataError, match="类型"):
        board_counts(dict(data, board_type="wrong"), kind, DAY)
    with pytest.raises(DataError, match="尚未发布"):
        board_counts(dict(data, count=0, stock_count=0), kind, DAY)
    if kind != "hot_money":
        for updates in (dict(count=5), dict(stock_count=2)):
            with pytest.raises(DataError, match="回报不符"):
                board_counts(dict(data, **updates), kind, DAY)
    row = (data["stock_items"] or data["hot_money_items"][0]["rows"])[0]
    row["thscode"] = None
    with pytest.raises(DataError, match="代码缺失"):
        board_counts(data, kind, DAY)


class Feed:
    broken = False
    empty = False

    def pool(self, kind, day):
        if self.broken and kind == "limit_down":
            raise DataError("bad page")
        return dict(trade_date=day.isoformat(), source_time=100,
                    total=0 if self.empty else 1, item=[] if self.empty else [{"thscode": A}])

    def board(self, kind, day):
        data = board_data(kind, day)
        return data, board_counts(data, kind, day)


def test_archive_retry_integrity_and_idempotence(tmp_path):
    fake = Feed()
    fake.broken = True
    first = archive(fake, tmp_path, DAY)
    assert not first["complete"] and "limit_down" in first["errors"]
    fake.broken = False
    final = archive(fake, tmp_path, DAY)
    assert final["complete"] and verified(tmp_path, DAY) == final["files"]
    assert first["files"]["limit_up"] == final["files"]["limit_up"]
    assert archive(fake, tmp_path, DAY) == final
    file = directory(tmp_path, DAY) / "limit_up.parquet"
    assert len(list(file.parent.glob("*.parquet"))) == 2
    assert {p.name for p in file.parent.glob("*.json")} == {
        "manifest.json", "dragon_tiger_all.json", "dragon_tiger_org.json", "dragon_tiger_hot_money.json"}
    for name, kind in BOARD_FILES.items():
        data = json.loads((file.parent / (name + ".json")).read_bytes())
        assert data.pop("received_at")
        assert data == board_data(kind)
        assert final["files"][name]["counts"] == board_counts(data, kind, DAY)
    fake.empty = True
    assert "limit_up" in archive(fake, tmp_path, DAY, refresh=True)["errors"]
    assert read_pool(tmp_path, DAY, "limit_up", final["files"]["limit_up"])["total"] == 1
    file.write_text("{}")
    assert "limit_up" not in verified(tmp_path, DAY)


def test_legacy_boards_split_without_refetch_or_overwrite(tmp_path, monkeypatch):
    feed = Feed()
    report = archive(feed, tmp_path, DAY, POOLS)
    folder = directory(tmp_path, DAY)
    old = folder / "dragon_tiger.json"
    bundle = dict(trade_date=DAY.isoformat(), received_at="2026-12-15T17:05:00+08:00",
                  boards={kind: board_data(kind) for kind in BOARDS})
    report["files"]["dragon_tiger"] = dict(sha256=atomic_write(old, bundle))
    atomic_write(folder / "manifest.json", report)
    monkeypatch.setattr(feed, "board", lambda *_: pytest.fail("unexpected refetch"))
    result = archive(feed, tmp_path, DAY)
    assert result["complete"] and not result["errors"]
    assert "dragon_tiger" in verified(tmp_path, DAY)
    assert json.loads(old.read_bytes()) == bundle
    for name in BOARD_FILES:
        assert json.loads((folder / (name + ".json")).read_bytes())["received_at"] == bundle["received_at"]


def test_corrupt_board_only_repairs_its_own_file(tmp_path):
    class Repair(Feed):
        def board(self, kind, day):
            assert kind == "org"
            return super().board(kind, day)

        def pool(self, kind, day):
            pytest.fail("unexpected pool request")

    first = archive(Feed(), tmp_path, DAY)
    path = directory(tmp_path, DAY) / "dragon_tiger_org.json"
    path.write_text("{}")
    intact = verified(tmp_path, DAY)
    assert set(intact) == set(first["files"]) - {"dragon_tiger_org"}
    result = archive(Repair(), tmp_path, DAY)
    assert result["complete"] and not result["errors"]
    assert result["files"] == verified(tmp_path, DAY)
    assert all(result["files"][name] == meta for name, meta in intact.items())


def test_clock_and_restart(monkeypatch, tmp_path):
    calls = []

    class Cache:
        def save_pool(self, kind, day, data):
            calls.append(kind)
            return True

    worker = Scheduler(Feed(), Cache(), tmp_path, {})
    monkeypatch.setattr(worker, "collect", lambda name, day: calls.append(name) or True)

    def at(hour, minute, second=0, day=DAY):
        calls.clear()
        worker.tick(datetime.combine(day, time(hour, minute, second), SH))
        return calls

    live = ["quotes", "limit_up", "limit_down"]
    assert at(9, 29) == []
    assert at(9, 30) == live
    assert at(9, 30, 1) == []
    assert at(9, 30, 3) == ["quotes"]
    assert at(9, 31) == live
    assert at(11, 31) == []
    assert at(13, 0) == live
    assert at(15, 1) == []
    assert at(15, 4, 59) == []
    assert not directory(tmp_path, DAY).exists()
    assert at(15, 5) == live
    assert set(verified(tmp_path, DAY)) == set(DATASETS)
    assert at(15, 5, 1) == []
    assert at(15, 35) == []
    assert at(17, 0) == []
    assert at(20, 0) == []
    assert at(9, 30, day=DAY + timedelta(days=1)) == live


@pytest.mark.parametrize("delayed", BOARDS)
def test_delayed_leaderboard_only_retries_missing_files(tmp_path, monkeypatch, delayed):
    calls = []

    class Delayed(Feed):
        def pool(self, kind, day):
            calls.append(kind)
            return super().pool(kind, day)

        def board(self, kind, day):
            calls.append(kind)
            if kind == delayed and calls.count(kind) == 1:
                raise DataError("未发布")
            return super().board(kind, day)

    class Cache:
        def save_pool(self, kind, day, data):
            assert data == read_pool(tmp_path, day, kind, verified(tmp_path, day)[kind])
            return True

    def new_worker():
        worker = Scheduler(Delayed(), Cache(), tmp_path, {})
        monkeypatch.setattr(worker, "collect", lambda kind, day: True)
        return worker

    worker = new_worker()
    worker.tick(datetime.combine(DAY, time(15, 5), SH))
    assert calls == [*POOLS, *BOARDS]
    saved = verified(tmp_path, DAY)
    missing = "dragon_tiger_" + delayed
    assert set(saved) == set(DATASETS) - {missing}
    manifest = json.loads((directory(tmp_path, DAY) / "manifest.json").read_bytes())
    assert not manifest["complete"] and manifest["errors"] == {missing: "未发布"}
    worker.tick(datetime.combine(DAY, time(15, 34, 59), SH))
    assert len(calls) == 5
    worker.tick(datetime.combine(DAY, time(15, 35), SH))
    assert calls[5:] == [delayed]
    final = verified(tmp_path, DAY)
    assert set(final) == set(DATASETS)
    assert all(final[name] == meta for name, meta in saved.items())
    new_worker().tick(datetime.combine(DAY, time(16, 2), SH))
    assert len(calls) == 6


@pytest.fixture
def market():
    if os.getenv("CASTOR_THS_TEST_REDIS") != "1":
        pytest.skip("需要本机 Demo Redis")
    instance = Market(connect(settings()), "ths-test:" + uuid4().hex)
    yield instance
    for key in instance.db.scan_iter(instance.prefix + ":*"):
        instance.db.expire(key, 1)


def test_real_redis_recovery_filter_and_reload(tmp_path, market, monkeypatch):
    day = datetime.now(SH).date()
    stamp = int(datetime.combine(day, time(10), SH).timestamp() * 1000)
    row = dict(volume=100, last_price=12, source_time=stamp)
    assert market.save_quotes(day, [A, B], {A: row, B: row})
    reopened = Market(connect(settings()), market.prefix)
    assert reopened.quotes(day) == {A: row, B: row}
    assert not reopened.save_quotes(day, [A, B], {A: dict(row, volume=99)})
    assert reopened.statuses(day)["quotes"]["missing"] == [B]
    assert not reopened.save_quotes(day, [A, B], {A: dict(row, source_time=stamp-100)})
    assert reopened.quotes(day) == {A: row, B: row}
    assert reopened.quotes(day + timedelta(days=1)) == {}
    assert reopened.db.expiretime(reopened.key("quotes", day)) == expiry(day)

    config = tmp_path / "config/watchlist.json"
    config.parent.mkdir()
    config.write_text('{"stocks":["600519.SH"]}')
    worker = Scheduler(THSClient("fake"), reopened, tmp_path, {})
    monkeypatch.setattr(worker.client, "fetch", lambda *a, **k: dict(timestamp=stamp, item=[dict(row, thscode=A, name="A")]))
    assert worker.collect("quotes", day) and list(reopened.quotes(day)) == [A]
    config.write_text("{")
    assert not worker.collect("quotes", day) and list(reopened.quotes(day)) == [A]
    config.write_text('{"stocks":[]}')
    assert worker.collect("quotes", day) and reopened.quotes(day) == {}


def test_intraday_minute_overwrite_sessions_and_recovery(market):
    day = datetime.now(SH).date()

    def quote(h, m, s, price, volume=100):
        moment = datetime.combine(day, time(h, m, s), SH)
        return dict(volume=volume, last_price=price, source_time=int(moment.timestamp() * 1000))

    for row in (quote(9, 29, 59, 1), quote(9, 30, 0, 1.012), quote(9, 30, 56, 1.014),
                quote(11, 30, 0, 1.016), quote(12, 15, 0, 1.01), quote(13, 0, 0, 1.015)):
        assert market.save_quotes(day, [ETF], {ETF: row})
    assert not market.save_quotes(day, [ETF], {ETF: quote(12, 59, 59, 1.01)})
    assert not market.save_quotes(day, [ETF], {ETF: quote(13, 1, 0, 1.01, 99)})
    assert market.save_quotes(day, [ETF, A], {ETF: quote(15, 5, 0, 1.011), A: quote(15, 5, 0, 10, 0)})
    reopened = Market(connect(settings()), market.prefix)
    assert reopened.intraday(day, [ETF, A]) == {
        ETF: [(570, 1.014), (690, 1.016), (780, 1.015), (900, 1.011)], A: []}
    assert reopened.intraday(day + timedelta(days=1), [ETF]) == {ETF: []}
    assert reopened.db.expiretime(reopened.key("intraday", day) + ":" + ETF) == expiry(day)
    assert [p[1] for p in reopened.samples(day, ETF)[1]] == [1.012, 1.014, 1.016, 1.015, 1.011]
    assert reopened.samples(day, A) == (0, [])


def test_every_poll_appends_and_offsets_survive_reconnect(market):
    day = datetime.now(SH).date()
    stamp = int(datetime.combine(day, time(9, 30), SH).timestamp() * 1000)
    prices = [[stamp, 10], [stamp, 10], [stamp, 10.01], [stamp + 3123, 10.01]]
    for ts, price in prices:
        row = dict(volume=100, last_price=price, source_time=ts)
        assert market.save_quotes(day, [A], {A: row})
    reopened = Market(connect(settings()), market.prefix)
    assert reopened.samples(day, A) == (0, prices)
    assert reopened.samples(day, A, 2) == (2, prices[2:])
    assert reopened.samples(day, A, 4) == (4, [])
    assert reopened.samples(day, A, 5) == (0, prices)
    assert reopened.samples(day + timedelta(days=1), A, 4) == (0, [])
    assert reopened.intraday(day, [A]) == {A: [(570, 10.01)]}
    assert reopened.db.expiretime(reopened.key("samples", day) + ":" + A) == expiry(day)


def test_real_redis_pool_rollback(market, tmp_path):
    day = datetime.now(SH).date()
    client = Feed()
    good = client.pool("limit_down", day)
    assert market.save_pool("limit_down", day, good)
    assert not market.save_pool("limit_down", day, dict(good, source_time=99, item=[]))
    client.broken = True
    assert not Scheduler(client, market, tmp_path, {}).collect("limit_down", day)
    assert market.pool("limit_down", day) == good
    assert market.db.expiretime(market.key("limit_down", day)) == expiry(day)


@pytest.mark.parametrize("failed", [A, ETF])
def test_mixed_redis_failure_isolation_and_recovery(market, tmp_path, monkeypatch, failed):
    day = datetime.now(SH).date()
    stamp = int(datetime.combine(day, time(10), SH).timestamp() * 1000)
    config = tmp_path / "config/watchlist.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"stocks": [ETF, A], "etfs": {ETF: "科创半导体ETF华夏"}}))
    client = THSClient("fake")
    failing = None

    def fetch(path, **params):
        code = params.get("thscode", params.get("thscodes"))
        if code == failing:
            raise DataError("暂时无报价")
        row = dict(thscode=code, volume=50, name="股票", last_price=0.819 if code == ETF else 1500)
        return dict(timestamp=stamp, item=[row])

    monkeypatch.setattr(client, "fetch", fetch)
    worker = Scheduler(client, market, tmp_path, {})
    assert worker.collect("quotes", day)
    failing = failed
    stamp += 3000
    assert not worker.collect("quotes", day)
    reopened = Market(connect(settings()), market.prefix)
    assert reopened.statuses(day)["quotes"]["missing"] == [failed]
    assert reopened.quotes(day)[failed]["source_time"] == stamp - 3000
    assert reopened.quotes(day)[A if failed == ETF else ETF]["source_time"] == stamp
    failing = None
    assert Scheduler(client, reopened, tmp_path, {}).collect("quotes", day)
    assert reopened.quotes(day)[ETF]["last_price"] == 0.819
    assert reopened.statuses(day)["quotes"]["state"] == "ok"
    assert reopened.db.expiretime(reopened.key("quotes", day)) == expiry(day)
