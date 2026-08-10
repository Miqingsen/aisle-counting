from __future__ import annotations

import secrets
from urllib.parse import parse_qs

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from aisle_count.core.config import settings


PUBLIC_PATHS = {"/", "/api/v1/health"}


class ApiTokenMiddleware:
    """Protect business HTTP and WebSocket endpoints with a shared API token."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    @staticmethod
    def _provided_token(scope: Scope) -> str:
        headers = Headers(scope=scope)
        token = str(headers.get("x-api-key") or "").strip()
        if token:
            return token
        if scope["type"] == "websocket":
            query = parse_qs(scope.get("query_string", b"").decode("utf-8", errors="ignore"))
            return str((query.get("apiKey") or query.get("api_key") or [""])[0]).strip()
        return ""

    @staticmethod
    async def _reject_http(send: Send, status_code: int, message: str) -> None:
        body = ('{"code":%d,"message":"%s","data":null}' % (status_code, message)).encode("utf-8")
        await send({
            "type": "http.response.start",
            "status": status_code,
            "headers": [(b"content-type", b"application/json; charset=utf-8"), (b"content-length", str(len(body)).encode())],
        })
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path") or "")
        if path in PUBLIC_PATHS or path.startswith("/videos/"):
            await self.app(scope, receive, send)
            return
        configured = str(settings.api_token or "").strip()
        if not configured:
            if scope["type"] == "http":
                await self._reject_http(send, 503, "API_TOKEN未配置")
            else:
                await send({"type": "websocket.close", "code": 1011, "reason": "API_TOKEN未配置"})
            return
        provided = self._provided_token(scope)
        expected = configured
        if not provided or not expected or not secrets.compare_digest(provided, expected):
            if scope["type"] == "http":
                await self._reject_http(send, 401, "API Token无效")
            else:
                await send({"type": "websocket.close", "code": 1008, "reason": "API Token无效"})
            return
        await self.app(scope, receive, send)
