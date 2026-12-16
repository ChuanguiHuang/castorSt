"""Run only the local THS demo. No Web or PostgreSQL dependency."""
import argparse
from datetime import date, datetime, time
import fcntl
import signal
from threading import Event

from redis.exceptions import RedisError

from backend.app.collectors.ths.archive import archive, directory
from backend.app.collectors.ths.client import THSClient
from backend.app.collectors.ths.market import Market, SH, connect, expiry, prepare, settings
from backend.app.collectors.ths.scheduler import CLOSE_START, Scheduler, interval, market_open
from backend.app.core.config import data_root


def show(market, day, env):
    quotes = market.quotes(day)
    status = market.statuses(day)
    now = datetime.now(SH)
    live = market_open(now.time())
    quote_age = max(15, 3 * interval(env, "CASTOR_THS_QUOTE_INTERVAL", 3))
    pool_age = max(90, 2 * interval(env, "CASTOR_THS_POOL_INTERVAL", 60))
    print(f"\n{now:%Y-%m-%d %H:%M:%S}  自选 {len(quotes)}  "
          f"上轮采集 {status.get('quotes', {}).get('state', '等待采集')}")
    print("代码         名称       现价        涨跌幅%     批次时间")
    for code, row in sorted(quotes.items()):
        stamp = datetime.fromtimestamp(row["source_time"] / 1000, SH)
        late = live and (now - stamp).total_seconds() > quote_age
        print(f"{code:12} {row.get('name') or '-'}  {row['last_price']:>10}    "
              f"{str(row.get('price_change_ratio_pct')):>9}     {stamp:%H:%M:%S}"
              f"{'  行情延迟' if late else ''}")
    for kind, label in (("limit_up", "涨停"), ("limit_down", "跌停")):
        data = market.pool(kind, day)
        if data:
            stamp = datetime.fromtimestamp(data["source_time"] / 1000, SH)
            late = live and (now - stamp).total_seconds() > pool_age
            print(f"{label} {data['total']} 只  批次时间 {stamp:%H:%M:%S}  "
                  f"接收时间 {data['received_at'][11:19]}{'  更新延迟' if late else ''}", flush=True)
    for kind, value in status.items():
        if value["state"] != "ok":
            print(kind, value, flush=True)


def run(args, client, env, root, stopped):
    if args.archive:
        now = datetime.now(SH)
        day = args.archive
        if day > now.date() or (day == now.date() and now.time() < CLOSE_START):
            raise ValueError(f"手动归档只接受过去的交易日或今天 {CLOSE_START:%H:%M} 起")
        if day not in client.trading_days():
            raise ValueError("目标日期不在可用交易日历中")
        report = archive(client, root, day)
        print(directory(root, day), {n: m["counts"] for n, m in report["files"].items()},
              report["errors"])
        return 0 if report["complete"] and not report["errors"] else 1

    market = Market(connect(env))
    scheduler = Scheduler(client, market, root, env)
    calendar_day = None
    rounds = 0
    failed = False
    while not stopped.is_set():
        try:
            now = datetime.now(SH)
            if now.date() != calendar_day:
                trading = now.date() in client.trading_days()
                market.db.set(market.key("session", now.date()), int(trading), exat=expiry(now.date()))
                calendar_day = now.date()
            if not trading or now.time() < time(9, 30):
                if args.once or args.rounds:
                    print("非交易日或尚未开盘，未请求行情")
                    return 1
                stopped.wait(15)
                continue
            if args.rounds and not market_open(now.time()):
                print("限次演示仅在交易时段运行")
                return 1
            result = scheduler.tick(now, force=args.once)
            if result:
                if not args.quiet:
                    show(market, now.date(), env)
                failed |= not all(result.values())
                if "quotes" in result:
                    rounds += 1
            if args.once or (args.rounds and rounds >= args.rounds):
                return int(failed)
            stopped.wait(0.2 if market_open(now.time()) else 5)
        except (RedisError, OSError, ValueError, KeyError, TypeError) as exc:
            print(f"采集暂不可用 {type(exc).__name__}，等待重连", flush=True)
            if args.once or args.rounds:
                return 1
            stopped.wait(5)
            scheduler.next_quote = scheduler.next_pool = 0
    return 0


def main():
    parser = argparse.ArgumentParser(description="同花顺行情本地终端 Demo，默认在前台按交易时段运行")
    parser.add_argument("--quiet", action="store_true", help="常驻进程仅输出错误和盘后任务，不记录行情明细")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prepare", action="store_true", help="首次生成本地 Redis 密码及示例配置")
    mode.add_argument("--show", action="store_true", help="只读 Redis，不请求同花顺")
    mode.add_argument("--once", action="store_true", help="立即更新一次当天行情和两池")
    mode.add_argument("--rounds", type=int, help="按正常间隔运行指定轮数的自选行情")
    mode.add_argument("--archive", type=date.fromisoformat, help="补齐一个交易日的盘后数据 YYYY-MM-DD")
    args = parser.parse_args()
    if args.rounds is not None and args.rounds < 1:
        parser.error("轮数必须为正数")
    if args.prepare:
        print("已准备本地配置，已有文件保持不变", prepare())
        return 0
    env = settings()
    if args.show:
        show(Market(connect(env)), datetime.now(SH).date(), env)
        return 0
    stopped = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stopped.set())
    root = data_root()
    folder = root / "market/ths"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".collector.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("已有同花顺采集任务正在运行") from None
        with THSClient(env.get("HITHINK_FINANCE_API_KEY")) as client:
            return run(args, client, env, root, stopped)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RedisError, OSError, ValueError, KeyError, TypeError) as exc:
        raise SystemExit(str(exc) if isinstance(exc, ValueError) else type(exc).__name__) from None
