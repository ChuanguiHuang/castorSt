"""CLS history, archive coverage and offline integrity checks."""

import argparse
from datetime import date, datetime, timedelta

import psycopg

from backend.app.archive.history import archive_path, archives, verify_day
from backend.app.collectors.cls import realtime
from backend.app.collectors.cls.client import CLSClient
from backend.app.collectors.cls.historical import SHANGHAI, day_bounds
from backend.app.collectors.cls.history_run import History, pending_history_items
from scripts.local_db import connect


PROGRESS_START = date(2015, 1, 26)


def report_realtime(db, today):
    """Count each published article once, even across channels and revisions."""
    count, latest, last_success = db.execute("""
        SELECT count(*), max(a.published_at),
               (SELECT max(last_success_at) FROM system.checkpoints
                WHERE fetch_mode='realtime' AND checkpoint_key = %s || channel_code)
        FROM news.articles a
        WHERE a.source='cls' AND a.published_at >= to_timestamp(%s)
          AND a.published_at < to_timestamp(%s)
          AND EXISTS (
              SELECT 1 FROM news.observations o
              WHERE o.news_key=a.news_key AND o.fetch_mode='realtime'
          )
    """, (realtime.PREFIX, *day_bounds(today))).fetchone()

    def display_time(value):
        return value.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S") if value else "暂无"

    print(f"\n今日实时采集  {today}")
    print(f"已采集新闻    {count} 条")
    print(f"最新新闻时间  {display_time(latest)}")
    print(f"上次成功抓取  {display_time(last_success)}")


def report(db, job, *, verify=False, coverage_only=False):
    """Fast status uses the catalog and file size. Verification reads every field and hash."""
    known = archives(db, job.start, job.end)
    pending = pending_history_items(db, job.start, job.end)
    print(f"clsTelegraph  {job.start} 至 {job.end}")
    total = (job.end - job.start).days + 1
    done = articles = timed = 0
    archive_seconds = 0.0
    missing = []
    for day in job.days():
        if day in pending:
            channels = ", ".join(sorted(set(pending[day].values())))
            print(f"{day} 待补拉 {len(pending[day])} 条异常记录  {channels}")
            continue
        record = known.get(day)
        if not record:
            missing.append(day)
            continue
        try:
            if verify:
                verify_day(db, day, record)
            elif record["status"] != "success":
                raise ValueError(record["error_message"] or record["status"])
            elif archive_path(day).stat().st_size != record["file_size"]:
                raise ValueError("文件大小不一致")
        except (ValueError, OSError) as exc:
            print(f"{day} 待复核  {exc}")
            continue
        done += 1
        articles += record["article_count"]
        if not coverage_only and (record["validation_result"] or {}).get("batch") == str(job.batch):
            timed += 1
            archive_seconds += (record["finished_at"] - record["snapshot_at"]).total_seconds()
    if missing:
        print(f"未归档 {len(missing)} 天  " + " ".join(map(str, missing if verify else missing[:5])))
    if coverage_only:
        print(f"已归档 {done}/{total} 天 ({done/total:.2%})  独立新闻 {articles} 条")
        return done == total

    states = job.checkpoints(db)
    # A day imported by the original single-day command has its own batch ID.
    prior = [(r["validation_result"] or {}).get("batch") for r in known.values()]
    batches = [str(job.batch)] if states else [b for b in prior if b]
    pages, seconds = db.execute("""
        SELECT coalesce(sum(page_count),0), coalesce(sum(extract(epoch FROM finished_at-started_at)),0)
        FROM system.crawl_tasks WHERE batch_id = ANY(%s::uuid[])
          AND fetch_mode='historical' AND status='success'
    """, (batches,)).fetchone()
    seconds = float(seconds) + archive_seconds
    problems = 0
    for channel, (cursor, _, _, status, error, rejected) in states.items():
        state = "已覆盖" if cursor == job.lower else "下次上界 " + str(datetime.fromtimestamp(cursor, SHANGHAI))
        if status in ("failed", "pending"):
            problems += 1
            state = f"待补拉 {state}  {error or str(rejected) + ' 条异常记录'}"
        print(f"{channel:12} {state}")
    print(f"已归档 {done}/{total} 天 ({done/total:.1%})  独立新闻 {articles} 条  任务成功请求 {pages} 页")
    speed = f"{float(pages)/seconds:.2f} 页/秒" if states and seconds and pages else "暂无计时"
    eta = "待首日完成"
    if done == total:
        eta = "0"
    elif timed and seconds:
        eta = str(timedelta(seconds=round(seconds / timed * (total - done))))
    print(f"平均速度 {speed}  预计剩余 {eta}")
    return done == total and not problems


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("action", choices=("history", "progress", "verify"))
    parser.add_argument("dates", nargs="*", type=date.fromisoformat)
    parser.add_argument("--max-pages", type=int)
    args = parser.parse_args()
    if len(args.dates) != 2 and not (args.action == "progress" and not args.dates):
        parser.error("需要起止日期 YYYY-MM-DD YYYY-MM-DD")
    if args.max_pages is not None and (args.action != "history" or args.max_pages <= 0):
        parser.error("页数上限仅用于采集，须为正整数")
    if args.dates:
        job = History(*args.dates)
    else:
        today = datetime.now(SHANGHAI).date()
        job = History(PROGRESS_START, today - timedelta(days=1))
    with connect("castor_app") as db:
        if args.action == "history":
            with CLSClient() as client:
                pages, finished = job.run(db, client, max_pages=args.max_pages)
            if not finished and pages == args.max_pages:
                print(f"已请求 {pages} 页，达到本次上限。使用相同日期范围继续。")
        with db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            ok = report(db, job, verify=args.action == "verify", coverage_only=not args.dates)
            if not args.dates:
                report_realtime(db, today)
            if args.action == "history" and not finished and pages != args.max_pages:
                raise SystemExit("翻页完成，仍有异常记录待补拉，相关日期未归档")
            if args.action == "verify":
                if not ok:
                    raise SystemExit("校验未通过，存在未归档日期、文件异常或待补拉栏目")
                print("校验通过  SHA-256、70 列内容、观测及栏目关联一致")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, psycopg.Error) as exc:
        raise SystemExit(str(exc)) from exc
