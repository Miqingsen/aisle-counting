#!/usr/bin/env python3
"""
并发限制+排队功能集成测试

测试场景:
  1. MAX_CONCURRENT_STREAMS=2 时, 提交4个历史任务
  2. 前2个应立即开始处理(PROCESSING)
  3. 后2个应进入排队(QUEUED)
  4. 前面的任务完成后, 排队任务自动开始

使用前:
  1. 在 service/.env 中设置 MAX_CONCURRENT_STREAMS=2
  2. 准备一个可通过HTTP访问的视频文件
  3. 重启服务: bash start_service.sh
  4. 运行: python -m tests.test_queue_concurrency

可选参数:
  --video-url   视频文件URL (默认自动启动本地HTTP Server)
  --base-url    服务地址 (默认 http://127.0.0.1:8000)
  --tasks       提交任务数 (默认4)
"""

import asyncio
import argparse
import json
import time
import sys
import os
import signal
import subprocess
from pathlib import Path
from typing import Dict, List, Optional

try:
    import httpx
except ImportError:
    print("需要安装 httpx: pip install httpx")
    sys.exit(1)


SMALL_VIDEO = "/tmp/history_videos/148_20260324_144000_input.mp4"
HTTP_FILE_SERVER_PORT = 19876


async def start_file_server(video_path: str, port: int) -> Optional[subprocess.Popen]:
    video_dir = str(Path(video_path).parent)
    proc = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(port), "--directory", video_dir],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    await asyncio.sleep(1)
    if proc.poll() is not None:
        print(f"[错误] 文件服务器启动失败(端口{port}可能被占用)")
        return None
    print(f"[文件服务器] 已启动 -> http://127.0.0.1:{port}/ (目录: {video_dir})")
    return proc


async def submit_task(client: httpx.AsyncClient, base_url: str, task_id: str, video_url: str) -> dict:
    payload = {
        "task_id": task_id,
        "video_url": video_url,
        "config": {
            "ref_line": {
                "point_a": [618, 766],
                "point_b": [1720, 720]
            },
            "positive_cross_direction": 1
        }
    }
    resp = await client.post(f"{base_url}/api/v1/history/process", json=payload, timeout=10)
    return resp.json()


async def get_all_progress(client: httpx.AsyncClient, base_url: str) -> dict:
    resp = await client.get(f"{base_url}/api/v1/progress/tasks/progress/all", timeout=10)
    return resp.json()


async def get_concurrency_status(client: httpx.AsyncClient, base_url: str) -> dict:
    resp = await client.get(f"{base_url}/api/v1/video/streams/capacity", timeout=10)
    return resp.json()


def format_task_line(t: dict) -> str:
    tid = t.get("task_id", "?")
    status = t.get("status", "?")
    stage = t.get("stage", "?")
    overall = t.get("overall_progress")
    queue_pos = t.get("queue_position")
    wait = t.get("estimated_wait_time")
    msg = t.get("message", "")

    parts = [f"task={tid}", f"status={status}", f"stage={stage}"]
    if overall is not None:
        parts.append(f"overall={overall}%")
    if queue_pos is not None:
        parts.append(f"queue_pos={queue_pos}")
    if wait is not None:
        parts.append(f"wait={wait}s")
    if msg:
        parts.append(f'msg="{msg}"')
    return " | ".join(parts)


async def run_test(base_url: str, video_url: str, num_tasks: int):
    task_ids = [f"queue_test_{int(time.time())}_{i+1}" for i in range(num_tasks)]

    async with httpx.AsyncClient() as client:
        print("\n" + "=" * 70)
        print(f"  并发限制+排队功能测试")
        print(f"  服务地址: {base_url}")
        print(f"  视频URL:  {video_url}")
        print(f"  任务数:   {num_tasks}")
        print("=" * 70)

        try:
            cs = await get_concurrency_status(client, base_url)
            data = cs.get("data", {})
            max_c = data.get("max_concurrent_streams", "?")
            active = data.get("active_streams", "?")
            print(f"\n[并发状态] 最大并发={max_c}, 当前活跃={active}")
            if active != 0:
                print("[警告] 当前有活跃流, 测试结果可能不准确. 建议等待已有任务完成后再测试.")
        except Exception as e:
            print(f"[警告] 无法获取并发状态: {e}")

        print(f"\n{'='*70}")
        print(f"  步骤1: 提交 {num_tasks} 个历史任务")
        print(f"{'='*70}")

        for tid in task_ids:
            result = await submit_task(client, base_url, tid, video_url)
            success = result.get("success", False)
            msg = result.get("message", "")
            icon = "OK" if success else "FAIL"
            print(f"  [{icon}] {tid}: {msg}")

        await asyncio.sleep(2)

        print(f"\n{'='*70}")
        print(f"  步骤2: 轮询进度 (每10秒一次, 最多120次)")
        print(f"{'='*70}")

        saw_queued = False
        all_done = False

        for poll_round in range(1, 121):
            await asyncio.sleep(10)
            try:
                progress_resp = await get_all_progress(client, base_url)
            except Exception as e:
                print(f"  [第{poll_round}轮] 查询失败: {e}")
                continue

            tasks_data = progress_resp.get("data", {}).get("tasks", [])
            my_tasks = [t for t in tasks_data if t.get("task_id") in task_ids]

            if not my_tasks:
                print(f"  [第{poll_round}轮] 未找到测试任务")
                continue

            statuses = {}
            for t in my_tasks:
                s = t.get("status", "unknown")
                statuses[s] = statuses.get(s, 0) + 1

            status_summary = ", ".join(f"{k}={v}" for k, v in sorted(statuses.items()))

            if "queued" in statuses:
                saw_queued = True

            print(f"\n  ---- 第{poll_round}轮 [{status_summary}] ----")
            for t in my_tasks:
                print(f"    {format_task_line(t)}")

            terminal_states = {"completed", "failed"}
            if all(t.get("status") in terminal_states for t in my_tasks):
                all_done = True
                break

        print(f"\n{'='*70}")
        print(f"  测试结果")
        print(f"{'='*70}")

        if saw_queued:
            print("  [PASS] 检测到排队状态(QUEUED) - 并发限制生效")
        else:
            print("  [FAIL] 未检测到排队状态 - 检查 MAX_CONCURRENT_STREAMS 配置")

        if all_done:
            progress_resp = await get_all_progress(client, base_url)
            tasks_data = progress_resp.get("data", {}).get("tasks", [])
            my_tasks = [t for t in tasks_data if t.get("task_id") in task_ids]
            
            completed = sum(1 for t in my_tasks if t.get("status") == "completed")
            failed = sum(1 for t in my_tasks if t.get("status") == "failed")
            print(f"  [INFO] 全部任务已结束: {completed}个完成, {failed}个失败")
            
            if completed == num_tasks:
                print("  [PASS] 所有任务都成功完成 - 排队→处理→完成 流程正确")
            elif completed > 0:
                print("  [WARN] 部分任务完成 - 检查失败任务的原因")
            else:
                print("  [FAIL] 所有任务都失败 - 检查服务日志")
        else:
            print("  [INFO] 轮询超时, 部分任务仍在处理中")

        print(f"\n{'='*70}\n")


async def main():
    parser = argparse.ArgumentParser(description="并发限制+排队功能测试")
    parser.add_argument("--video-url", type=str, default=None, help="视频文件URL")
    parser.add_argument("--base-url", type=str, default="http://127.0.0.1:8000", help="服务地址")
    parser.add_argument("--tasks", type=int, default=3, help="提交任务数")
    parser.add_argument("--video-path", type=str, default=SMALL_VIDEO, help="本地视频路径(用于自动启动文件服务)")
    args = parser.parse_args()

    file_server_proc = None
    video_url = args.video_url

    try:
        if not video_url:
            if not Path(args.video_path).exists():
                print(f"[错误] 视频文件不存在: {args.video_path}")
                print("请用 --video-url 指定可访问的视频URL, 或 --video-path 指定本地视频文件")
                sys.exit(1)

            file_server_proc = await start_file_server(args.video_path, HTTP_FILE_SERVER_PORT)
            if not file_server_proc:
                sys.exit(1)

            filename = Path(args.video_path).name
            video_url = f"http://127.0.0.1:{HTTP_FILE_SERVER_PORT}/{filename}"

        await run_test(args.base_url, video_url, args.tasks)

    finally:
        if file_server_proc:
            file_server_proc.terminate()
            file_server_proc.wait()
            print("[文件服务器] 已关闭")


if __name__ == "__main__":
    asyncio.run(main())
