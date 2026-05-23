#!/usr/bin/env python3
"""Submit a realtime RTSP counting task through HTTP."""

import argparse
import json

import httpx


def main() -> None:
    parser = argparse.ArgumentParser(description="实时点数HTTP提交测试")
    parser.add_argument("--server", default="http://localhost:8000", help="服务地址")
    parser.add_argument("--task-id", required=True, help="任务ID")
    parser.add_argument("--stream-ip", required=True, help="摄像头或公网映射IP")
    parser.add_argument("--stream-port", required=True, help="RTSP端口")
    parser.add_argument("--username", required=True, help="RTSP账号")
    parser.add_argument("--password", required=True, help="RTSP密码")
    parser.add_argument("--start-time", required=True, help="开始时间, 如 2026-05-20 15:28:00")
    parser.add_argument("--end-time", required=True, help="结束时间, 如 2026-05-20 15:29:00")
    parser.add_argument("--need-video", action="store_true", default=True, help="保存结果视频")
    parser.add_argument("--no-video", dest="need_video", action="store_false", help="不保存结果视频")
    args = parser.parse_args()

    payload = {
        "task_id": args.task_id,
        "stream_ip": args.stream_ip,
        "stream_port": args.stream_port,
        "username": args.username,
        "password": args.password,
        "start_time": args.start_time,
        "end_time": args.end_time,
        "need_video": args.need_video,
        "config": {
            "decoder": "ffmpeg",
        },
    }

    url = args.server.rstrip("/") + "/api/v1/video/realtime/process"
    print("POST", url)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    response = httpx.post(url, json=payload, timeout=30.0)
    print("status:", response.status_code)
    try:
        print(json.dumps(response.json(), ensure_ascii=False, indent=2))
    except ValueError:
        print(response.text)
    response.raise_for_status()


if __name__ == "__main__":
    main()
