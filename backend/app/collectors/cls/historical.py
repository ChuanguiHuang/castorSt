"""Read one Shanghai calendar day, with an overlap at each timestamp boundary."""

from dataclasses import replace
from datetime import date, datetime, time, timedelta
from time import perf_counter, sleep
from zoneinfo import ZoneInfo

from .parser import identifier, timestamp


SHANGHAI = ZoneInfo("Asia/Shanghai")

# First visible dates from the 2026-12-14 pilot. Never skip a nonempty response
# based on these dates. Only accept EOF around the observed source boundary.
FIRST_VISIBLE = {
    "all": date(2014, 3, 29), "red": date(2015, 1, 27), "remind": date(2016, 10, 31),
    "hk_us": date(2017, 11, 2), "fund": date(2018, 2, 13),
    "announcement": date(2018, 3, 27), "watch": date(2018, 7, 2),
}


def day_bounds(day):
    start = datetime.combine(day, time.min, SHANGHAI)
    return int(start.timestamp()), int((start + timedelta(days=1)).timestamp())


def _overlap_cursor(times, upper):
    # Pages can follow ID order. Re-read the last three rows and their timestamp ties.
    edge = max(times[-3:]) if len(times) > 3 else min(times)
    if edge + 1 == upper and len(times) > 3 and times.count(edge) == 1:
        # A misplaced newest row pins the tail. Exclude just that second, keeping
        # at least three older rows for overlap. Dense same-second pages still stop.
        return edge
    return edge + 1


def history_step(page, lower, overlap, archived, *, resumed=False):
    """Return rows, next exclusive cursor and IDs to suppress on the overlapping page."""
    if page.error is not None:
        raise ValueError(page.error)
    first, first_end = day_bounds(FIRST_VISIBLE[page.channel])
    if not page.rows:
        if page.last_time > first and not (page.last_time <= first_end and resumed):
            raise ValueError("到达已知历史起点前收到空页")
        return page, lower, []
    stamps = []
    seen = set(overlap)
    rows = []
    for raw in page.rows:
        if not isinstance(raw, dict):
            raise ValueError("分页中存在非对象记录")
        ts = timestamp(raw.get("ctime"), "ctime")
        if ts >= page.last_time:
            raise ValueError("分页时间超出请求上界")
        try:
            key = identifier(raw.get("id"), "id")
        except ValueError:
            # A valid timestamp still determines the page boundary. Quarantine
            # each unidentified row separately instead of deduplicating by None.
            key = None
        stamps.append((ts, key))
        if ts >= lower and key not in seen and datetime.fromtimestamp(ts, SHANGHAI).date() not in archived:
            rows.append(raw)
        if key is not None:
            seen.add(key)

    times = [ts for ts, _ in stamps]
    cursor = max(lower, _overlap_cursor(times, page.last_time))
    if cursor >= page.last_time:
        # A short page at the known source origin can contain just one record.
        # Probe immediately before it instead of treating a short page as EOF.
        oldest = min(times)
        if oldest < first_end and len(stamps) < 20:
            cursor = max(lower, oldest)
        else:
            raise ValueError(f"分页停滞于 {cursor - 1}，同秒记录可能未取全")
    carry = sorted({k for ts, k in stamps if k is not None and lower <= ts < cursor})
    return replace(page, rows=rows), cursor, carry


def day_pages(client, channel, category, day, *, pause=0.5, max_pages=40):
    """Yield filtered pages and HTTP timings. Stop on ambiguous coverage instead of publishing it."""
    start, end = day_bounds(day)
    cursor = end
    seen = set()
    for _ in range(max_pages):
        sleep(pause)
        before = perf_counter()
        page = client.fetch_page(channel, category, cursor)
        elapsed = perf_counter() - before
        if page.error is not None:
            raise RuntimeError(f"{channel} {cursor} 请求失败，{page.error}")
        if not page.rows:
            if seen:
                raise RuntimeError(f"{channel} 在到达日期边界前返回空页")
            yield page, elapsed, 0
            return
        times = []
        rows = []
        for row in page.rows:
            ts = timestamp(row["ctime"], "ctime")
            if ts >= cursor:
                raise ValueError(f"{channel} 分页时间越界")
            times.append(ts)
            key = identifier(row.get("id"), "id")
            if ts >= start and key not in seen:
                rows.append(row)
                seen.add(key)
        yield replace(page, rows=rows), elapsed, len(page.rows)
        next_cursor = _overlap_cursor(times, cursor)
        if next_cursor <= start:
            return
        if next_cursor >= cursor:
            raise RuntimeError(f"{channel} 在 {next_cursor - 1} 秒无法继续翻页，请核查同秒新闻")
        cursor = next_cursor
    raise RuntimeError(f"{channel} 超出单日试采的 {max_pages} 页上限")
