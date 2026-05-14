#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
历史视频处理速度基准测试
对比3种模式:
  1. 旧模型基线 (USE_CROP_ONNX_DETECTOR=false, need_video=true)
  2. 新裁剪模型 (USE_CROP_ONNX_DETECTOR=true,  need_video=true)
  3. 极速模式   (USE_CROP_ONNX_DETECTOR=true,  need_video=false)

用法:
  python -m tests.test_speed_benchmark --mode 1
  python -m tests.test_speed_benchmark --mode 2
  python -m tests.test_speed_benchmark --mode 3
  python -m tests.test_speed_benchmark --mode all

注意: 切换mode 1→2需要修改.env中USE_CROP_ONNX_DETECTOR并重启服务
"""

import argparse
import asyncio
import http.server
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

try:
    import httpx
except ImportError:
    print("需要安装httpx: pip install httpx")
    sys.exit(1)

SERVICE_BASE = "http://127.0.0.1:8000"
VIDEO_FILE = "/mnt/sdc/deepseek_vllm/算法开发/过道点数/测试视频.mp4"
FILE_SERVER_PORT = 18888
ENV_FILE = Path(__file__).resolve().parent.parent / ".env"

MODES = {
    1: {"name": "旧模型基线", "use_crop": False, "need_video": True},
    2: {"name": "新裁剪模型", "use_crop": True, "need_video": True},
    3: {"name": "极速模式(无视频输出)", "use_crop": True, "need_video": False},
}


def start_file_server(video_dir: str, port: int) -> subprocess.Popen:
    proc = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(port), "--directory", video_dir],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(1)
    return proc


def set_env_value(key: str, value: str):
    content = ENV_FILE.read_text(encoding="utf-8")
    pattern = rf"^#?\s*{key}=.*$"
    replacement = f"{key}={value}"
    if re.search(pattern, content, re.MULTILINE):
        content = re.sub(pattern, replacement, content, flags=re.MULTILINE)
    else:
        content += f"\n{replacement}\n"
    ENV_FILE.write_text(content, encoding="utf-8")


def get_env_value(key: str) -> str:
    content = ENV_FILE.read_text(encoding="utf-8")
    m = re.search(rf"^{key}=(.*)$", content, re.MULTILINE)
    return m.group(1).strip() if m else ""


async def check_service() -> bool:
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.get(f"{SERVICE_BASE}/docs")
            return r.status_code == 200
    except Exception:
        return False


async def submit_task(task_id: str, video_url: str, need_video: bool) -> dict:
    payload = {
        "task_id": task_id,
        "video_url": video_url,
        "need_video": need_video,
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        r = await client.post(
            f"{SERVICE_BASE}/api/v1/history/process",
            json=payload,
        )
        return r.json()


async def poll_progress(task_id: str, interval: float = 3.0) -> dict:
    async with httpx.AsyncClient(timeout=10.0) as client:
        last_overall = -1
        start = time.time()
        while True:
            try:
                r = await client.get(f"{SERVICE_BASE}/api/v1/progress/tasks/progress/all")
                data = r.json()
                tasks_list = data.get("data", {}).get("tasks", [])
                task = None
                for t in tasks_list:
                    if t.get("task_id") == task_id:
                        task = t
                        break
                if task:
                    status = task.get("status")
                    overall = task.get("overall_progress")
                    stage = task.get("stage")
                    elapsed = time.time() - start
                    if overall != last_overall:
                        print(
                            f"  [{elapsed:6.1f}s] status={status}, stage={stage}, "
                            f"overall={overall}%, frames={task.get('processed_frames')}/{task.get('total_frames')}"
                        )
                        last_overall = overall

                    if status in ("completed", "failed"):
                        return {
                            "status": status,
                            "elapsed": elapsed,
                            "task": task,
                        }
                else:
                    elapsed = time.time() - start
                    if elapsed > 300:
                        return {"status": "timeout", "elapsed": elapsed, "task": None}
            except Exception as e:
                print(f"  [轮询异常] {e}")

            await asyncio.sleep(interval)


async def run_single_test(mode_id: int):
    mode = MODES[mode_id]
    print(f"\n{'='*60}")
    print(f" 测试模式 {mode_id}: {mode['name']}")
    print(f" USE_CROP_ONNX_DETECTOR={mode['use_crop']}, need_video={mode['need_video']}")
    print(f"{'='*60}")

    if not await check_service():
        print("[ERROR] 服务未运行,请先启动服务: bash start_service.sh")
        return None

    current_crop = get_env_value("USE_CROP_ONNX_DETECTOR")
    expected_crop = str(mode["use_crop"]).lower()
    if current_crop.lower() != expected_crop:
        print(f"[WARN] 当前.env中USE_CROP_ONNX_DETECTOR={current_crop}, 期望={expected_crop}")
        print(f"[WARN] 请修改.env并重启服务后再运行此测试")
        return None

    video_dir = str(Path(VIDEO_FILE).parent)
    video_name = Path(VIDEO_FILE).name

    print(f"[1] 启动临时文件服务器(port={FILE_SERVER_PORT})...")
    file_server = start_file_server(video_dir, FILE_SERVER_PORT)

    try:
        video_url = f"http://127.0.0.1:{FILE_SERVER_PORT}/{video_name}"
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.head(video_url)
            if r.status_code != 200:
                print(f"[ERROR] 文件服务器无法访问视频: {r.status_code}")
                return None
        print(f"[OK] 视频可访问: {video_url}")

        task_id = f"speed_test_mode{mode_id}_{int(time.time())}"
        print(f"\n[2] 提交任务: task_id={task_id}, need_video={mode['need_video']}")
        resp = await submit_task(task_id, video_url, mode["need_video"])
        print(f"    响应: {json.dumps(resp, ensure_ascii=False)}")

        if not resp.get("success"):
            print("[ERROR] 任务提交失败")
            return None

        print(f"\n[3] 轮询进度(每3秒)...")
        t_start = time.time()
        result = await poll_progress(task_id, interval=3.0)
        total_time = time.time() - t_start

        print(f"\n[结果] 模式{mode_id} ({mode['name']}):")
        print(f"  状态: {result['status']}")
        print(f"  总耗时: {total_time:.1f}s")
        if result.get("task"):
            t = result["task"]
            total_frames = t.get("total_frames", 0)
            if total_frames and total_time > 0:
                fps = total_frames / total_time
                print(f"  总帧数: {total_frames}")
                print(f"  平均FPS: {fps:.2f}")
        
        return {
            "mode": mode_id,
            "name": mode["name"],
            "status": result["status"],
            "total_time": total_time,
            "total_frames": result.get("task", {}).get("total_frames", 0),
        }

    finally:
        file_server.terminate()
        file_server.wait()
        print("[清理] 文件服务器已停止")


async def run_all_tests():
    results = []
    for mode_id in [1, 2, 3]:
        r = await run_single_test(mode_id)
        if r:
            results.append(r)
        else:
            print(f"\n[跳过] 模式{mode_id}测试未完成")
    
    if len(results) > 1:
        print(f"\n{'='*60}")
        print(f" 速度对比汇总")
        print(f"{'='*60}")
        print(f"{'模式':<30} {'耗时(s)':<12} {'FPS':<10} {'加速比'}")
        print("-" * 65)
        baseline_time = results[0]["total_time"] if results else 1
        for r in results:
            frames = r.get("total_frames", 0)
            fps = frames / r["total_time"] if r["total_time"] > 0 and frames else 0
            speedup = baseline_time / r["total_time"] if r["total_time"] > 0 else 0
            print(f"{r['name']:<28} {r['total_time']:>8.1f}s   {fps:>7.2f}   {speedup:>5.2f}x")


def main():
    parser = argparse.ArgumentParser(description="历史视频速度基准测试")
    parser.add_argument(
        "--mode",
        type=str,
        default="1",
        help="测试模式: 1=旧模型, 2=新模型, 3=极速, all=全部(需每次切换配置重启)",
    )
    args = parser.parse_args()

    if args.mode == "all":
        print("[提示] 'all'模式需要在每次测试之间手动修改.env并重启服务")
        print("[提示] 建议分别运行 --mode 1, --mode 2, --mode 3")
        asyncio.run(run_all_tests())
    else:
        mode_id = int(args.mode)
        if mode_id not in MODES:
            print(f"无效模式: {mode_id}, 可选: 1, 2, 3, all")
            sys.exit(1)
        asyncio.run(run_single_test(mode_id))


if __name__ == "__main__":
    main()
