#!/usr/bin/env python3
"""cv2.VideoWriter写盘速度基准测试: 不同分辨率/编码器/队列大小"""
import cv2
import numpy as np
import time
import os
import tempfile

FRAME_COUNT = 500
WIDTH, HEIGHT = 2560, 1440
FPS = 25


def bench_write(label: str, fourcc_str: str, w: int, h: int, n: int = FRAME_COUNT):
    path = os.path.join(tempfile.gettempdir(), f"bench_{label}.mp4")
    fourcc = cv2.VideoWriter_fourcc(*fourcc_str)
    out = cv2.VideoWriter(path, fourcc, FPS, (w, h))
    if not out.isOpened():
        print(f"  [{label}] FAILED: VideoWriter无法打开 (fourcc={fourcc_str})")
        return

    frame = np.random.randint(0, 255, (h, w, 3), dtype=np.uint8)

    t0 = time.perf_counter()
    for _ in range(n):
        out.write(frame)
    out.release()
    elapsed = time.perf_counter() - t0
    fps = n / elapsed
    size_mb = os.path.getsize(path) / 1024 / 1024
    print(f"  [{label}] {w}x{h} fourcc={fourcc_str}: {fps:.1f} FPS, "
          f"{elapsed:.2f}s, 文件={size_mb:.1f}MB")
    os.unlink(path)


def bench_write_resize(label: str, fourcc_str: str, src_w: int, src_h: int,
                       dst_w: int, dst_h: int, n: int = FRAME_COUNT):
    path = os.path.join(tempfile.gettempdir(), f"bench_{label}.mp4")
    fourcc = cv2.VideoWriter_fourcc(*fourcc_str)
    out = cv2.VideoWriter(path, fourcc, FPS, (dst_w, dst_h))
    if not out.isOpened():
        print(f"  [{label}] FAILED: VideoWriter无法打开")
        return

    frame = np.random.randint(0, 255, (src_h, src_w, 3), dtype=np.uint8)

    t0 = time.perf_counter()
    for _ in range(n):
        small = cv2.resize(frame, (dst_w, dst_h), interpolation=cv2.INTER_LINEAR)
        out.write(small)
    out.release()
    elapsed = time.perf_counter() - t0
    fps = n / elapsed
    size_mb = os.path.getsize(path) / 1024 / 1024
    print(f"  [{label}] {src_w}x{src_h}→{dst_w}x{dst_h} fourcc={fourcc_str}: "
          f"{fps:.1f} FPS, {elapsed:.2f}s, 文件={size_mb:.1f}MB")
    os.unlink(path)


if __name__ == "__main__":
    print("=" * 60)
    print("VideoWriter写盘速度基准测试")
    print(f"帧数={FRAME_COUNT}, 原始分辨率={WIDTH}x{HEIGHT}")
    print("=" * 60)

    print("\n--- 测试1: 原始分辨率, 不同编码器 ---")
    for codec in ["mp4v", "XVID", "MJPG"]:
        bench_write(f"orig_{codec}", codec, WIDTH, HEIGHT)

    print("\n--- 测试2: 缩小分辨率(mp4v), resize + write ---")
    scales = [
        ("1920x1080", 1920, 1080),
        ("1280x720", 1280, 720),
    ]
    for label, dw, dh in scales:
        bench_write_resize(f"resize_{label}", "mp4v", WIDTH, HEIGHT, dw, dh)

    print("\n--- 测试3: 缩小分辨率(MJPG), resize + write ---")
    for label, dw, dh in scales:
        bench_write_resize(f"resize_mjpg_{label}", "MJPG", WIDTH, HEIGHT, dw, dh)

    print("\n--- 测试4: 原始分辨率, 不同编码器写avi ---")
    for codec in ["MJPG", "XVID"]:
        path = os.path.join(tempfile.gettempdir(), f"bench_avi_{codec}.avi")
        fourcc = cv2.VideoWriter_fourcc(*codec)
        out = cv2.VideoWriter(path, fourcc, FPS, (WIDTH, HEIGHT))
        if not out.isOpened():
            print(f"  [avi_{codec}] FAILED")
            continue
        frame = np.random.randint(0, 255, (HEIGHT, WIDTH, 3), dtype=np.uint8)
        t0 = time.perf_counter()
        for _ in range(FRAME_COUNT):
            out.write(frame)
        out.release()
        elapsed = time.perf_counter() - t0
        fps_val = FRAME_COUNT / elapsed
        size_mb = os.path.getsize(path) / 1024 / 1024
        print(f"  [avi_{codec}] {WIDTH}x{HEIGHT}: {fps_val:.1f} FPS, "
              f"{elapsed:.2f}s, 文件={size_mb:.1f}MB")
        os.unlink(path)

    print("\n--- 测试5: 纯内存开销(不写盘, 只resize) ---")
    frame = np.random.randint(0, 255, (HEIGHT, WIDTH, 3), dtype=np.uint8)
    for label, dw, dh in scales:
        t0 = time.perf_counter()
        for _ in range(FRAME_COUNT):
            _ = cv2.resize(frame, (dw, dh), interpolation=cv2.INTER_LINEAR)
        elapsed = time.perf_counter() - t0
        fps_val = FRAME_COUNT / elapsed
        print(f"  [resize_only_{label}] {WIDTH}x{HEIGHT}→{dw}x{dh}: {fps_val:.1f} FPS, {elapsed:.2f}s")

    print("\n完成")
