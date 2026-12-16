"""Single-user endpoints. Never proxy arbitrary upstream requests."""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from redis.exceptions import RedisError

from backend.app.api.market_access import require_session
from backend.app.collectors.ths.client import DataError
from backend.app.services import market_reader, pool_reader, watchlist


router = APIRouter(prefix="/api/market", dependencies=[Depends(require_session)])


class WatchlistEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(pattern="^[a-f0-9]{64}$")
    stocks: list[str]


def run(operation, *args):
    try:
        return operation(*args)
    except watchlist.Conflict:
        raise HTTPException(409, "自选已在其他页面更改，请重新载入后再编辑") from None
    except watchlist.SearchBusy:
        raise HTTPException(429, "搜索太快，请稍后再试") from None
    except DataError:
        feature = "日 K" if operation is market_reader.daily_bars else "证券搜索"
        raise HTTPException(503, f"同花顺{feature}暂不可用，请稍后重试") from None
    except RedisError:
        raise HTTPException(503, "分时数据暂不可用，请稍后重试") from None
    except OSError:
        raise HTTPException(503, "本地行情配置暂不可用，请检查配置和文件权限") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/quotes")
def quotes(public: bool = Depends(require_session)):
    return {**run(market_reader.quotes), "public": public}


@router.get("/intraday")
def intraday():
    return run(market_reader.intraday)


@router.get("/intraday/samples")
def samples(thscode: str = Query(min_length=9, max_length=9), offset: int = Query(0, ge=0, le=1000000)):
    return run(market_reader.samples, thscode.strip().upper(), offset)


@router.get("/daily-bars")
def daily_bars(thscode: str = Query(min_length=9, max_length=9)):
    return run(market_reader.daily_bars, thscode.strip().upper())


@router.get("/limit-pools/dates")
def pool_dates():
    return run(pool_reader.dates)


@router.get("/limit-pools")
def limit_pools(day: date | None = Query(None, alias="date"), public: bool = Depends(require_session)):
    return {**run(pool_reader.pools, day), "public": public}


@router.get("/watchlist")
def current():
    return run(watchlist.watchlist)


@router.put("/watchlist")
def update(edit: WatchlistEdit):
    return run(watchlist.save, edit.stocks, edit.version)


@router.get("/search")
def search(q: str = Query(min_length=1, max_length=40)):
    rows = run(watchlist.securities.search, q)
    return [{"thscode": code, **security} for code, security in rows.items()]
