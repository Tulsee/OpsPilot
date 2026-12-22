"""Request guards for a loopback-first service."""

from __future__ import annotations

import hmac
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from starlette.responses import JSONResponse, Response

from opspilot.settings import LOOPBACK, Settings

MAX_BODY_BYTES = 256 * 1024
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def problem(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status)


def _host(value: str) -> str:
    return urlsplit(f"//{value}").hostname or ""


def guard(settings: Settings) -> Callable[..., Awaitable[Response]]:
    """Reject DNS rebinding, cross-site writes and oversized bodies before any handler runs."""

    async def middleware(request: Request, call_next: Any) -> Response:
        host = _host(request.headers.get("host", ""))
        if settings.api_token is None and host not in LOOPBACK:
            return problem(400, "invalid_host", "this service only answers on loopback names")
        origin = request.headers.get("origin")
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            if (
                origin
                and urlsplit(origin).netloc.lower() != request.headers.get("host", "").lower()
            ):
                return problem(403, "cross_origin", "cross-origin writes are not allowed")
            length = request.headers.get("content-length")
            if length is None and "transfer-encoding" in request.headers:
                return problem(411, "length_required", "a Content-Length header is required")
            if length and (not length.isdigit() or int(length) > MAX_BODY_BYTES):
                return problem(413, "too_large", "request body is too large")
        response: Response = await call_next(request)
        for k, v in HEADERS.items():
            response.headers.setdefault(k, v)
        return response

    return middleware


def authenticate(request: Request) -> str:
    """Return the actor. Identity is never taken from a request body."""
    token = request.app.state.settings.api_token
    if token is None:
        return "local-engineer"
    supplied = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(supplied.encode(), token.get_secret_value().encode()):
        raise HTTPException(401, "a valid bearer token is required")
    return "token-engineer"
