#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from urllib.parse import urlparse

import cv2
import numpy as np
import websockets


def ws_url_from_base(base_url: str, stream_id: str) -> str:
    parsed = urlparse(base_url)
    scheme = "wss" if parsed.scheme == "https" else "ws"
    netloc = parsed.netloc or parsed.path
    return f"{scheme}://{netloc}/api/v1/video/ws/video/{stream_id}"


async def run_smoke(args: argparse.Namespace) -> int:
    url = args.ws_url or ws_url_from_base(args.base_url.rstrip("/"), args.stream_id)
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    cv2.line(frame, (640, 0), (640, 719), (0, 0, 255), 2)
    cv2.putText(frame, "ws binary smoke", (40, 80), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 255, 0), 2)
    ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    if not ok:
        print("FAIL encode jpeg")
        return 1

    async with websockets.connect(url, max_size=32 * 1024 * 1024) as ws:
        connected = json.loads(await ws.recv())
        print("connected:", connected.get("type"), connected.get("data", {}).get("compatMode"))
        await ws.send(json.dumps({
            "type": "start",
            "taskId": args.task_id,
            "needVideo": True,
            "config": {"need_realtime_video": True},
        }, ensure_ascii=False))
        started = json.loads(await ws.recv())
        print("started:", started.get("type"), started.get("data", {}).get("decoder"))
        await ws.send(buf.tobytes())

        got_binary = False
        got_stats = False
        for _ in range(10):
            msg = await asyncio.wait_for(ws.recv(), timeout=args.timeout)
            if isinstance(msg, bytes):
                got_binary = True
                print("frame_bytes:", len(msg))
            else:
                data = json.loads(msg)
                print("json:", data.get("type"), data.get("data", {}).get("frame_count"), data.get("data", {}).get("decoder"))
                if data.get("type") in {"stats", "status"}:
                    got_stats = True
            if got_binary:
                break

        await ws.send(json.dumps({"type": "get_stats"}))
        stats = json.loads(await ws.recv())
        print("stats:", stats.get("type"), stats.get("data", {}).get("frame_count"), stats.get("data", {}).get("decoder"))
        got_stats = got_stats or stats.get("type") == "stats"
        await ws.send(json.dumps({"type": "stop"}))
        stopped = json.loads(await ws.recv())
        print("stopped:", stopped.get("type"), stopped.get("data", {}).get("status"))

    if not got_binary:
        print("FAIL did not receive processed binary frame")
        return 1
    if not got_stats:
        print("FAIL did not receive stats")
        return 1
    print("summary: ok=1 failed=0")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke test WebSocket binary compatibility endpoint")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--ws-url", default="")
    parser.add_argument("--stream-id", default="ws_smoke")
    parser.add_argument("--task-id", default="ws_smoke")
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args()
    return asyncio.run(run_smoke(args))


if __name__ == "__main__":
    sys.exit(main())
