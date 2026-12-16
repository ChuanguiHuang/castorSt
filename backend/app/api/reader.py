"""Local CLS API. A standalone React server can proxy /api to this process."""
from calendar import monthrange
import json
import os
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
import psycopg

from backend.app.api.market import router as market_router
from backend.app.api.market_access import session_router
from backend.app.collectors.cls.realtime import NOTIFICATIONS
from backend.app.core.config import ROOT
from backend.app.services.live_reader import calendar_months, live_archive, today
from backend.app.services.reader import (
    Archive, CalendarMonth, Channel, Detail, NewsPage, Options, Order,
)
from scripts.local_db import connection_params


app = FastAPI(title="CastorSt", docs_url=None, redoc_url=None)
app.include_router(market_router)
app.include_router(session_router)


Month = Annotated[str, Query(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]


def reading_month(month: Month | None = None):
    current = today().strftime("%Y-%m")
    if month and not "0001-01" <= month <= current:
        raise HTTPException(422, "该月不在阅读范围内")
    return month or current


ReadingMonth = Annotated[str, Depends(reading_month)]


def archive(month: ReadingMonth, day: int | None = Query(None, ge=1, le=31)):
    if day and day > monthrange(*map(int, month.split("-")))[1]:
        raise HTTPException(422, "该月没有这个日期")
    try:
        return live_archive(month, day)
    except psycopg.Error as exc:
        raise HTTPException(503, "实时数据库暂不可用，请检查本机 PostgreSQL") from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(503, "本地归档或数据库配置不可用") from exc


Source = Annotated[Archive, Depends(archive)]


@app.get("/healthz", include_in_schema=False)
async def health():
    return {"status": "ok"}


@app.get("/api/calendar")
def calendar() -> list[CalendarMonth]:
    return calendar_months()


async def event_stream():
    try:
        async with await psycopg.AsyncConnection.connect(
            **connection_params("castor_reader"), autocommit=True,
        ) as db:
            await db.execute(f"LISTEN {NOTIFICATIONS}")
            # Subscribe before asking the client to reconcile a reconnect gap.
            yield 'retry: 3000\ndata: {"sync":true}\n\n'
            while True:
                async for notification in db.notifies(timeout=12, stop_after=1):
                    yield "data: " + json.dumps(json.loads(notification.payload)) + "\n\n"
                yield ": keep-alive\n\n"
    except (OSError, psycopg.Error):
        yield 'retry: 5000\ndata: {"offline":true}\n\n'


@app.get("/api/events")
async def events():
    return StreamingResponse(event_stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/options")
def options(source: Source) -> Options:
    return source.options


@app.get("/api/news")
def news(
    source: Source, month: ReadingMonth, day: int | None = Query(None, ge=1, le=31),
    channel: Channel = "all", order: Order = "featured",
    q: str = Query("", max_length=120),
    subject: list[str] | None = Query(None), stock: str | None = None, ids: str | None = None,
    anchor: str | None = None,
    offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
) -> NewsPage:
    return source.page(month=month, day=day, channel=channel, order=order, q=q, subject=subject,
                       stock=stock, ids=ids, offset=offset, limit=limit, anchor=anchor)


@app.get("/api/news/{article_id}")
def detail(source: Source, article_id: str) -> Detail:
    if article_id not in source.by_id:
        raise HTTPException(404, "在所选月份未找到这条电报")
    return source.detail(article_id)


dist = ROOT / "frontend" / "dist"
if dist.is_dir():
    app.mount("/", StaticFiles(directory=dist, html=True))
elif os.getenv("CASTOR_IN_COMPOSE") == "1":
    # Keep bookmarks to the former local reader entry point working.
    @app.get("/", include_in_schema=False)
    async def frontend():
        return RedirectResponse(f"http://127.0.0.1:{os.getenv('CASTOR_FRONTEND_PORT', '5173')}/")
