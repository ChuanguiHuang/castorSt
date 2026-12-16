"""Ordered local watchlist. Only security metadata is cached here, never prices."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock
from time import monotonic, sleep

from backend.app.collectors.ths.client import THSClient, items
from backend.app.collectors.ths.market import CODE, settings, watchlist_config
from backend.app.core.config import data_root


class Conflict(Exception):
    pass


class SearchBusy(Exception):
    pass


def finance_client():
    if os.getenv("CASTOR_IN_COMPOSE") == "1":
        key = Path("/run/secrets/ths_search").read_text().strip()
    else:
        key = settings().get("HITHINK_FINANCE_API_KEY")
    return THSClient(key)


# Several instruments can share a bare six-digit ticker. Keep the exchange
# and asset type supplied by the listing.
def lookup(query):
    with finance_client() as client:
        rows = items(client.fetch("meta/tickers/search", q=query, asset_type="a-share,fund-etf"))
    return {row["thscode"]: {"name": row["name"], "asset_type": row["asset_type"]} for row in rows
            if row.get("asset_type") in ("a-share", "fund-etf") and not row.get("end_date")
            and CODE.fullmatch(row.get("thscode") or "") and row.get("name")}


class Securities:
    def __init__(self):
        self.cache = {}
        self.lock = Lock()
        self.next_call = 0

    def search(self, query, *, validating=False):
        query = re.sub(r"^(SH|SZ|BJ)[:：]([0-9]{6})$", r"\2.\1", query.strip().upper())
        if not query or not re.fullmatch(r"[\w .*-]+", query):
            raise ValueError("请输入股票或 ETF 的名称或代码")
        with self.lock:
            now = monotonic()
            self.cache = {k: v for k, v in self.cache.items() if v[0] > now}
            if query in self.cache:
                return self.cache[query][1]
            if now < self.next_call:
                if not validating:
                    raise SearchBusy()
                # Direct batch saves also work after a process restart or a cache miss.
                sleep(self.next_call - now)
            self.next_call = monotonic() + 0.2
            result = lookup(query)
            if re.fullmatch(r"\d{6}", query):
                result = {c: n for c, n in result.items() if c[:6] == query}
            if CODE.fullmatch(query):
                result = {c: n for c, n in result.items() if c == query}
            self.cache[query] = (now + 300, result)
            for code, security in result.items():
                self.cache[code] = (now + 3600, {code: security})
            return result

    def name(self, code):
        until, row = self.cache.get(code, (0, {}))
        return row[code]["name"] if until > monotonic() and code in row else None


securities = Securities()


def path():
    return data_root() / "config/watchlist.json"


def load_watchlist():
    codes, etfs = watchlist_config(path())
    revision = ",".join(codes)
    if etfs:
        revision += json.dumps(etfs, sort_keys=True)
    version = hashlib.sha256(revision.encode()).hexdigest()
    return {"version": version, "stocks": codes}, etfs


def watchlist():
    return load_watchlist()[0]


def save(stocks, version):
    codes = list(dict.fromkeys(c.strip().upper() for c in stocks))
    if any(not CODE.fullmatch(c) for c in codes):
        raise ValueError("请先搜索或导入有效的 A 股或 ETF 代码")
    original, etfs = load_watchlist()
    if original["version"] != version:
        raise Conflict()
    existing = set(original["stocks"])
    for code in codes:
        if code not in existing:
            match = securities.search(code, validating=True).get(code)
            if not match:
                raise ValueError(f"未查到有效的 A 股或 ETF {code}")
            if match["asset_type"] == "fund-etf":
                etfs[code] = match["name"]
    target = path()
    with target.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if watchlist()["version"] != version:
            raise Conflict()
        if codes != original["stocks"]:
            with NamedTemporaryFile(mode="w", dir=target.parent, delete=False) as out:
                try:
                    config = {"stocks": codes}
                    selected = {c: etfs[c] for c in codes if c in etfs}
                    if selected:
                        config["etfs"] = selected
                    json.dump(config, out, ensure_ascii=False)
                    out.write("\n")
                    out.flush()
                    os.fsync(out.fileno())
                    os.replace(out.name, target)
                finally:
                    Path(out.name).unlink(missing_ok=True)
        return watchlist()
