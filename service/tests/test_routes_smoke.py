#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys

import httpx


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke test service HTTP routes")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--timeout", type=float, default=5.0)
    args = parser.parse_args()

    routes = [
        ("GET", "/", "root"),
        ("GET", "/api/v1/health", "health"),
        ("GET", "/api/v1/video/streams/capacity", "capacity"),
        ("GET", "/api/v1/video/streams/active", "active streams"),
        ("GET", "/api/v1/progress/tasks/progress/all", "all progress"),
    ]
    ok = 0
    failed = 0
    with httpx.Client(timeout=args.timeout) as client:
        for method, path, name in routes:
            try:
                response = client.request(method, args.base_url.rstrip("/") + path)
                if response.status_code < 400:
                    print(f"OK {response.status_code:3d} {name}: {path}")
                    ok += 1
                else:
                    print(f"FAIL {response.status_code:3d} {name}: {path} body={response.text[:200]}")
                    failed += 1
            except Exception as exc:
                print(f"FAIL ERR {name}: {path} error={exc}")
                failed += 1
    print(f"summary: ok={ok} failed={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
