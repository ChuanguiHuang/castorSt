"""Pool reader, legacy and Parquet archives without any live upstream access."""
from datetime import date, datetime, timedelta
import json

import pyarrow.parquet as pq
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from backend.app.collectors.ths.archive import POOLS, archive, atomic_write, directory, read_pool, verified
from backend.app.collectors.ths.market import Market, SH
from backend.app.services import pool_reader


DAY = date(2026, 12, 16)
PREV = DAY - timedelta(days=1)
UP, DOWN = POOLS


class Samples:
    def pool(self, kind, day):
        rows = ([dict(thscode="600001.SH", name="甲", continue_day_cnt=1, open_times=None,
                      limit_up_reason="设备+芯片", seal_money=12345678.12),
                 dict(thscode="600002.SH", name="乙", continue_day_cnt=3, open_times=2)]
                if kind == UP else [dict(thscode="000001.SZ", name="丙", last_limit_time="10:03")])
        dt = datetime.combine(day, datetime.min.time(), SH).replace(hour=10, minute=5)
        return dict(item=rows, total=len(rows), trade_date=day.isoformat(),
                    source_time=int(dt.timestamp() * 1000), received_at=dt.isoformat())


class Clock(datetime):
    value = None

    @classmethod
    def now(cls, tz):
        return cls.value


@pytest.fixture
def current(tmp_path, monkeypatch):
    Clock.value = datetime(2026, 12, 16, 10, 6, tzinfo=SH)
    store = {f"market:{k}:20261216": json.dumps(Samples().pool(k, DAY)) for k in POOLS}
    store["market:session:20261216"] = "1"

    class DB:
        def get(self, key):
            return store.get(key)

        def hget(self, key, field):
            return store.get(key + ":" + field)

    monkeypatch.setattr(pool_reader, "datetime", Clock)
    monkeypatch.setattr(pool_reader, "data_root", lambda: tmp_path)
    monkeypatch.setattr(pool_reader, "reader", lambda: Market(DB()))
    return store


def test_market_stale_and_failed_independent(current):
    data = pool_reader.pools()
    assert data["summary"] == dict(up=2, down=1, first=1, highest=3)
    assert data[UP]["source"] == "redis" and data[UP]["status"] == "ok"
    current["market:status:pools:limit_down"] = json.dumps({"state": "older", "day": DAY.isoformat()})
    Clock.value += timedelta(seconds=61)
    old = pool_reader.pools()
    assert old[UP]["status"] == "stale"
    assert old[DOWN]["status"] == "error" and old[DOWN]["item"] == data[DOWN]["item"]
    current.pop("market:session:20261216")
    assert pool_reader.pools()[UP]["status"] == "stale"
    Clock.value = Clock.value.replace(hour=12)
    assert pool_reader.pools()[UP]["status"] == "ok"
    assert pool_reader.pools()["phase"] == "break"


def test_missing_not_zero_or_yesterday(current):
    current.pop("market:limit_up:20261216")
    current["market:limit_down:20261216"] = json.dumps(Samples().pool(DOWN, PREV))
    data = pool_reader.pools()
    assert data[UP]["status"] == "waiting" and data[DOWN]["status"] == "invalid"
    assert all(v is None for v in data["summary"].values())
    current["market:limit_up:20261216"] = json.dumps(dict(Samples().pool(UP, DAY), total=0, item=[]))
    assert pool_reader.pools()["summary"]["up"] == 0
    with pytest.raises(ValueError):
        pool_reader.pools(DAY + timedelta(days=1))


def test_partial_close_and_holiday_fallback(current, tmp_path):
    archive(Samples(), tmp_path, PREV, POOLS)
    current["market:session:20261216"] = "0"
    assert pool_reader.pools()["day"] == PREV
    assert pool_reader.pools(DAY)["day"] == DAY
    current["market:session:20261216"] = "1"
    Clock.value = Clock.value.replace(hour=15, minute=4)
    assert pool_reader.pools()["phase"] == "closing"
    archive(Samples(), tmp_path, DAY, [UP])
    assert pool_reader.pools()[UP]["source"] == "redis"
    Clock.value += timedelta(minutes=1)
    data = pool_reader.pools()
    assert data[UP]["source"] == "archive" and data[DOWN]["source"] == "redis"
    assert pool_reader.dates()["dates"] == [DAY, PREV]


def test_no_redis_history_integrity(current, tmp_path, monkeypatch):
    def offline():
        raise RedisConnectionError()

    monkeypatch.setattr(pool_reader, "reader", offline)
    assert pool_reader.pools()[UP]["status"] == "offline"
    assert pool_reader.pools(PREV)[UP]["status"] == "missing"
    result = archive(Samples(), tmp_path, PREV, POOLS)
    assert not result["complete"]
    folder = directory(tmp_path, PREV)
    table = pq.read_table(folder / "limit_up.parquet")
    assert table.num_rows == 2 and table["open_times"].to_pylist() == [None, 2]
    data = pool_reader.pools(PREV)
    assert data[UP]["item"][0]["limit_up_reason"] == "设备+芯片"
    assert data[DOWN]["total"] == 1
    (folder / "limit_up.parquet").write_bytes(b"broken")
    data = pool_reader.pools(PREV)
    assert data[UP]["status"] == "invalid" and data[DOWN]["status"] == "ok"
    assert data["summary"]["up"] is None and data["summary"]["down"] == 1


def test_mixed_legacy_and_empty_parquet(current, tmp_path):
    class Empty:
        def pool(self, kind, day):
            return dict(Samples().pool(kind, day), total=0, item=[])

    folder = directory(tmp_path, PREV)
    old = Samples().pool(UP, PREV)
    digest = atomic_write(folder / "limit_up.json", old)
    atomic_write(folder / "manifest.json", dict(trade_date=PREV.isoformat(),
                 files={UP: dict(sha256=digest, counts={"total": 2})}))
    archive(Empty(), tmp_path, PREV, POOLS)
    files = verified(tmp_path, PREV)
    assert read_pool(tmp_path, PREV, UP, files[UP]) == old
    assert files[DOWN]["format"] == "parquet"
    assert read_pool(tmp_path, PREV, DOWN, files[DOWN])["item"] == []
    assert pool_reader.pools(PREV)["summary"] == dict(up=2, down=0, first=1, highest=3)
