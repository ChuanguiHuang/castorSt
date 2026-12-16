"""Local single-user endpoints. Never proxy arbitrary upstream requests."""
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from backend.app.collectors.ths.client import DataError
from backend.app.services import market_reader, watchlist


def local_request(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    origin = request.headers.get("origin")
    if (request.url.hostname not in ("localhost", "127.0.0.1", "::1")
            or request.headers.get("sec-fetch-site") not in (None, "same-origin")
            or (origin and origin != f"{request.url.scheme}://{request.url.netloc}")
            or (request.method == "PUT" and not origin)
            or request.headers.get("x-castorst") != "watchlist"):
        raise HTTPException(403, "请从本机 CastorSt 页面操作")


router = APIRouter(prefix="/api/market", dependencies=[Depends(local_request)])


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
        raise HTTPException(503, "同花顺证券搜索暂不可用，请稍后重试") from None
    except OSError:
        raise HTTPException(503, "本地行情配置暂不可用，请检查配置和文件权限") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/quotes")
def quotes():
    return run(market_reader.quotes)


@router.get("/watchlist")
def current():
    return run(watchlist.watchlist)


@router.put("/watchlist")
def update(edit: WatchlistEdit):
    return run(watchlist.save, edit.stocks, edit.version)


@router.get("/search")
def search(q: str = Query(min_length=1, max_length=40)):
    rows = run(watchlist.securities.search, q)
    return [{"thscode": code, "name": name} for code, name in rows.items()]
