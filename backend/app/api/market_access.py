"""Access for the local reader and the optional single-user HTTPS site."""
from hashlib import sha256
import os
import re
import secrets
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException, Request, Response


session_router = APIRouter(prefix="/api/market")
COOKIE = "__Host-castor-market"
LIFETIME = 12 * 3600
# One Uvicorn worker. Restarting it revokes all browser sessions.
_sessions: dict[str, float] = {}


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


async def require_session(request: Request, public: bool = Depends(public_request)) -> bool:
    if public and _sessions.get(request.cookies.get(COOKIE, ""), 0) <= monotonic():
        reject(401, "请登录后查看自选行情")
    return public


@session_router.post("/session")
async def login(request: Request, response: Response, public: bool = Depends(public_request)):
    if not public:
        reject(403, "本机无需登录")
    digest = os.getenv("CASTOR_MARKET_ACCESS_SHA256", "")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        reject(503, "服务器尚未配置自选访问码")
    match = re.fullmatch(r"Bearer ([A-Za-z0-9_-]{43})", request.headers.get("authorization", ""))
    if not match or not secrets.compare_digest(sha256(match[1].encode()).hexdigest(), digest):
        reject(401, "访问码不正确")
    now = monotonic()
    for token in list(_sessions):
        if _sessions[token] <= now:
            del _sessions[token]
    _sessions.pop(request.cookies.get(COOKIE, ""), None)
    if len(_sessions) >= 16:
        del _sessions[next(iter(_sessions))]
    token = secrets.token_urlsafe(32)
    _sessions[token] = now + LIFETIME
    response.set_cookie(COOKIE, token, max_age=LIFETIME, secure=True, httponly=True, samesite="strict")
    return {"authenticated": True}


@session_router.delete("/session")
async def logout(request: Request, response: Response, public: bool = Depends(public_request)):
    if public:
        _sessions.pop(request.cookies.get(COOKIE, ""), None)
        response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict")
    return {"authenticated": False}
