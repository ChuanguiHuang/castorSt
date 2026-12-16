"""Fuyao stock and ETF requests. No key or request headers in error reports."""
from datetime import date, datetime, time, timedelta
from math import fsum, isfinite
from time import monotonic

import requests

from backend.app.collectors.ths.market import SH


BOARDS = ("all", "org", "hot_money")


class DataError(ValueError):
    pass


def items(data):
    rows = data.get("item")
    if not isinstance(rows, list) or not all(isinstance(x, dict) for x in rows):
        raise DataError("缺少有效 item 数组")
    return rows


def timestamp(data):
    value = data.get("timestamp")
    if not isinstance(value, int) or value <= 0:
        raise DataError("缺少有效时间戳")
    return value


def board_counts(data, kind, day):
    """Validate one board. Upstream records and grouped hot-money rows differ."""
    if (kind not in BOARDS or not isinstance(data, dict) or data.get("trade_date") != day.isoformat()
            or data.get("board_type") != kind):
        raise DataError("龙虎榜日期或类型不匹配")
    count, stocks = data.get("count"), data.get("stock_count")
    if type(count) is not int or type(stocks) is not int or not 0 < stocks <= count:
        raise DataError("龙虎榜尚未发布或统计无效")
    counts = dict(count=count, stock_count=stocks)
    if kind == "hot_money":
        groups = data.get("hot_money_items")
        if not isinstance(groups, list) or not groups:
            raise DataError("游资榜缺少分组")
        counts["groups"] = len(groups)
        rows = []
        for group in groups:
            if (not isinstance(group, dict) or not isinstance(group.get("name"), str)
                    or not group["name"].strip() or not isinstance(group.get("rows"), list)
                    or not group["rows"] or not all(isinstance(r, dict) for r in group["rows"])):
                raise DataError("游资榜明细不完整")
            amounts = [r.get("hot_money_item_net_value") for r in group["rows"]]
            buying = group.get("buying")
            if (not all(type(v) in (int, float) and isfinite(v) for v in [buying, *amounts])
                    or abs(fsum(amounts) - buying) > 0.01):
                raise DataError("游资榜分组净买入与明细不符")
            rows.extend(group["rows"])
    else:
        rows = data.get("stock_items")
        if not isinstance(rows, list) or len(rows) != count:
            raise DataError("龙虎榜条数与回报不符")
    codes = set()
    for row in rows:
        # Convertible bonds can have a null thscode and a valid ticker.
        code = (row.get("thscode") or row.get("ticker")) if isinstance(row, dict) else None
        if not isinstance(code, str) or not code.strip():
            raise DataError("龙虎榜证券代码缺失")
        codes.add(code)
    if kind != "hot_money" and len(codes) != stocks:
        raise DataError("龙虎榜证券数量与回报不符")
    return dict(counts, rows=len(rows), stocks=len(codes))


class THSClient(requests.Session):
    def __init__(self, key):
        super().__init__()
        if not key:
            raise DataError("未配置 HITHINK_FINANCE_API_KEY")
        self.trust_env = False
        self.headers.update({"X-api-key": key})
        self.blocked_until = 0

    def fetch(self, path, **params):
        if monotonic() < self.blocked_until:
            raise DataError("接口退避中")
        try:
            response = self.get("https://fuyao.aicubes.cn/api/" + path, params=params,
                                timeout=(4, 8), allow_redirects=False)
            if response.status_code == 429:
                wait = response.headers.get("Retry-After", "")
                self.blocked_until = monotonic() + max(60, int(wait) if wait.isdigit() else 0)
            if response.status_code != 200:
                raise DataError(f"同花顺 HTTP {response.status_code}")
            payload = response.json()
        except requests.RequestException as exc:
            raise DataError(f"同花顺请求异常 {type(exc).__name__}") from None
        if not isinstance(payload, dict):
            raise DataError("无效 JSON 响应")
        code = payload.get("code")
        if code == 4001:
            self.blocked_until = monotonic() + 60
        if code != 0 or not isinstance(payload.get("data"), dict):
            raise DataError(f"同花顺业务异常 {code if isinstance(code, int) else 'unknown'}")
        return payload["data"]

    def trading_days(self):
        rows = items(self.fetch("a-share/calendar/trading-days"))
        if not rows:
            raise DataError("交易日历为空")
        return {datetime.strptime(x["date"], "%Y%m%d").date() for x in rows}

    def daily_bars(self, code, *, etf=False):
        now = datetime.now(SH)
        start = datetime.combine(now.date() - timedelta(days=365), time.min, SH)
        # ETF prices are already forward-adjusted. Its endpoint has no adjust parameter.
        path = "fund/market/historical" if etf else "a-share/prices/historical"
        data = self.fetch(path, thscode=code, interval="1d", start=int(start.timestamp() * 1000),
                          end=int(now.timestamp() * 1000), **({} if etf else {"adjust": "forward"}))
        bars = {}
        for row in items(data):
            ms = row.get("date_ms")
            if (type(ms) is not int or not start.timestamp() * 1000 <= ms <= now.timestamp() * 1000
                    or row.get("thscode", code) != code):
                raise DataError("日 K 日期或证券代码异常")
            day = datetime.fromtimestamp(ms / 1000, SH).date().isoformat()
            prices = [row.get(k + "_price") for k in ("open", "high", "low", "close")]
            if not all(type(v) in (int, float) and isfinite(v) for v in prices):
                raise DataError("日 K 价格缺失")
            opening, high, low, close = prices
            volume = row.get("volume")
            if (day in bars or not low <= min(opening, close) <= max(opening, close) <= high
                    or type(volume) not in (int, float) or not isfinite(volume) or volume < 0):
                raise DataError("日 K 数据异常")
            bars[day] = dict(day=day, open=opening, high=high, low=low, close=close, volume=volume)
        # Include warm-up closes before the first visible candle.
        return [bars[d] for d in sorted(bars)[-140:]]

    def quotes(self, codes, previous, *, etfs=None):
        etfs = etfs or {}
        if not etfs:
            return self._quotes(codes, previous)
        result = {}
        failure = None
        for funds in (False, True):
            group = [code for code in codes if (code in etfs) == funds]
            if not group:
                continue
            try:
                result.update(self._quotes(group, previous, etfs if funds else None))
            except DataError as exc:
                # save_quotes retains missing rows and flags only those codes as stale.
                failure = exc
        if failure and not result:
            raise failure
        return result

    def _quotes(self, codes, previous, etfs=None):
        result = {}
        lookups = 0
        size = 100 if etfs else 500
        for start in range(0, len(codes), size):
            # An omitted thscodes would request market-wide data.
            group = codes[start:start + size]
            if etfs:
                data = self.fetch("fund/market/snapshot", thscode=",".join(group))
            else:
                data = self.fetch("a-share/prices/snapshot", thscodes=",".join(group))
            received = datetime.now(SH).isoformat()
            for row in items(data):
                code = row.get("thscode")
                if code not in group or code in result:
                    raise DataError("快照含未请求或重复代码")
                name = etfs[code] if etfs else row.get("name") or previous.get(code, {}).get("name")
                if not name and lookups < 3:
                    lookups += 1
                    try:
                        matches = items(self.fetch("meta/tickers/search", q=code))
                        name = next((x.get("name") for x in matches if x.get("thscode") == code), None)
                    except DataError:
                        pass  # Prices can still be used. Retry name resolution on the next round.
                result[code] = dict(row, name=name, source_time=timestamp(data), received_at=received)
        return result

    def pool(self, kind, day: date):
        side = {"limit_up": "up", "limit_down": "down"}[kind]
        midnight = int(datetime.combine(day, time.min, SH).timestamp() * 1000)
        rows, stamps, seen = [], [], set()
        page = 1
        while True:
            data = self.fetch(f"a-share/special-data/limit-{side}-pool",
                              date_ms=midnight, page=page, size=200)
            meta = data.get("pagination") or {}
            if not isinstance(meta, dict) or data.get("trade_date", day.isoformat()) != day.isoformat():
                raise DataError("股票池日期或分页信息无效")
            block = items(data)
            if page == 1:
                total = meta.get("total")
                if not isinstance(total, int) or total < 0:
                    raise DataError("股票池 total 无效")
            pages = (total + 199) // 200
            if (meta.get("page") != page or meta.get("total") != total or
                    meta.get("size") != 200 or meta.get("pages") != pages or
                    len(block) != min(200, total - len(rows))):
                raise DataError("股票池分页缺失或总数变化")
            for row in block:
                code = row.get("thscode")
                if not code or code in seen:
                    raise DataError("股票池代码缺失或跨页重复")
                seen.add(code)
            stamps.append(timestamp(data))
            rows.extend(block)
            if page >= pages:
                break
            page += 1
        now = datetime.now(SH)
        if day == now.date():
            field = "limit_up_time" if side == "up" else "last_limit_time"
            if (datetime.fromtimestamp(min(stamps) / 1000, SH).date() != day or
                    any((row.get(field) or "") > now.strftime("%H:%M") for row in rows)):
                raise DataError("股票池疑似跨日或包含未来封板时间")
        return dict(trade_date=day.isoformat(), source_time=min(stamps), received_at=now.isoformat(),
                    page_times=stamps, total=total, item=rows)

    def board(self, kind, day):
        data = self.fetch("a-share/special-data/dragon-tiger-list",
                          board_type=kind, date=day.isoformat())
        return data, board_counts(data, kind, day)

    def leaderboard(self, day):
        # Keep the combined response for callers that explicitly request all three.
        result = {kind: self.board(kind, day)[0] for kind in BOARDS}
        return dict(trade_date=day.isoformat(), received_at=datetime.now(SH).isoformat(), boards=result)
