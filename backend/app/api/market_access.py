"""Access for the local reader and the optional single-user HTTPS site."""
import os
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool

from backend.app.services import market_auth


session_router = APIRouter(prefix="/api/market")
COOKIE = "__Host-castor-market"


def reject(status, message):
    raise HTTPException(status, message, headers={"Cache-Control": "no-store"})


def public_request(request: Request, response: Response) -> bool:
    response.headers["Cache-Control"] = "no-store"
    headers = request.headers
    origin = headers.get("origin")
    forwarded = headers.get("x-forwarded-proto")
    # The only public ingress is the host Nginx. It replaces Host and
    # X-Forwarded-Proto. Never grant the local exemption to proxied requests.
    local = (request.url.hostname in ("localhost", "127.0.0.1", "::1")
             and forwarded is None and "x-forwarded-for" not in headers)
    if local:
        expected = f"{request.url.scheme}://{request.url.netloc}"
    else:
        expected = "https://" + headers.get("host", "")
        allowed = os.getenv("CASTOR_MARKET_ORIGINS", "").split(",")
        if forwarded != "https" or expected not in {s.strip() for s in allowed}:
            reject(403, "该地址未启用自选访问")
    if (headers.get("sec-fetch-site") not in (None, "same-origin")
            or (origin is not None and origin != expected)
            or (request.method != "GET" and not origin)
            or headers.get("x-castorst") != "watchlist"):
        reject(403, "请从同一站点的 CastorSt 页面操作")
    return not local


def auth(operation, *args):
    try:
        return operation(*args)
    except UnicodeEncodeError:
        reject(400, "登录信息编码无效")
    except (sqlite3.Error, OSError):
        reject(503, "登录服务暂不可用，请检查行情密码配置")


def require_session(request: Request, public: bool = Depends(public_request)) -> bool:
    if public and not auth(market_auth.valid, request.cookies.get(COOKIE, "")):
        reject(401, "请登录后查看自选行情")
    return public


@session_router.post("/session")
async def login(request: Request, response: Response, public: bool = Depends(public_request)):
    if not public:
        reject(403, "本机无需登录")
    # Reject malformed submissions without reflecting credentials in validation errors.
    try:
        data = await request.json()
    except ValueError:
        reject(400, "请输入登录密码")
    password = data.get("password") if isinstance(data, dict) else None
    if not isinstance(password, str) or not 1 <= len(password) <= 256:
        reject(400, "请输入有效的登录密码")
    token, retry = await run_in_threadpool(auth, market_auth.login, password, request.cookies.get(COOKIE, ""))
    if retry:
        raise HTTPException(429, f"密码错误次数过多，请在 {retry} 秒后重试",
                            headers={"Retry-After": str(retry), "Cache-Control": "no-store"})
    if not token:
        reject(401, "密码不正确")
    response.set_cookie(COOKIE, token, max_age=market_auth.LIFETIME, secure=True, httponly=True, samesite="strict")
    return {"authenticated": True}


@session_router.delete("/session")
def logout(request: Request, response: Response, public: bool = Depends(public_request)):
    if public:
        auth(market_auth.logout, request.cookies.get(COOKIE, ""))
        response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict")
    return {"authenticated": False}
