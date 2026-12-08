from __future__ import annotations

import asyncio
import json
import os
from urllib.request import urlopen

import websockets
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

router = APIRouter()

BACKEND_WS_URL = os.getenv("ROKID_WS_BACKEND_URL", "ws://127.0.0.1:18080/ws")
BACKEND_HTTP_URL = os.getenv("ROKID_HTTP_BACKEND_URL", "http://127.0.0.1:18080")


@router.get("/health")
def rokid_health() -> dict:
    with urlopen(f"{BACKEND_HTTP_URL.rstrip('/')}/health", timeout=3) as response:
        return json.loads(response.read().decode("utf-8"))


@router.websocket("/ws/{device_id}")
async def rokid_ws(websocket: WebSocket, device_id: str) -> None:
    await websocket.accept()
    backend_url = f"{BACKEND_WS_URL}?device_id={device_id}"
    try:
        async with websockets.connect(backend_url, max_size=16 * 1024 * 1024) as backend:
            async def client_to_backend() -> None:
                while True:
                    message = await websocket.receive()
                    if message.get("type") == "websocket.disconnect":
                        return
                    if message.get("text") is not None:
                        await backend.send(message["text"])
                    elif message.get("bytes") is not None:
                        await backend.send(message["bytes"])

            async def backend_to_client() -> None:
                async for message in backend:
                    if isinstance(message, bytes):
                        await websocket.send_bytes(message)
                    else:
                        await websocket.send_text(message)

            await asyncio.gather(client_to_backend(), backend_to_client())
    except (WebSocketDisconnect, websockets.exceptions.ConnectionClosed):
        pass
    finally:
        try:
            await websocket.close()
        except Exception:
            pass
