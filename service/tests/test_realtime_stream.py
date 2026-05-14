#!/usr/bin/env python3
"""
实时点数服务测试脚本
测试WebSocket连接、帧发送、处理速度等
"""

import asyncio
import cv2
import numpy as np
import time
import argparse
from pathlib import Path
import json
import websockets


class RealtimeStreamTester:
    def __init__(self, server_url="ws://localhost:8000", stream_id="test_stream"):
        self.server_url = f"{server_url}/api/v1/video/ws/video/{stream_id}"
        self.stream_id = stream_id
        self.task_id = None
        self.ws = None
        self.stats_received = []
        self.frames_sent = 0
        self.frames_received = 0
        self.start_time = None
        self.send_phase_start = None
        self.send_phase_end = None

    @staticmethod
    def _stat_value(stats, snake_name, camel_name=None, default=0):
        """兼容服务端 snake_case 字段和旧测试脚本 camelCase 字段。"""
        if snake_name in stats:
            return stats.get(snake_name, default)
        if camel_name and camel_name in stats:
            return stats.get(camel_name, default)
        return default
        
    async def connect(self):
        """连接到WebSocket服务"""
        print(f"🔗 正在连接: {self.server_url}")
        try:
            self.ws = await websockets.connect(
                self.server_url,
                ping_interval=60,
                ping_timeout=300,
                max_size=10*1024*1024  # 10MB
            )
            print("✅ 连接成功!")
            
            # 等待并接收初始的connected消息
            try:
                initial_msg = await asyncio.wait_for(self.ws.recv(), timeout=5.0)
                msg_data = json.loads(initial_msg)
                if msg_data.get("type") == "connected":
                    print(f"📥 收到连接确认: {msg_data.get('data', {}).get('message', '')}")
            except asyncio.TimeoutError:
                print("⚠️ 未收到连接确认消息(可能正常)")
            
            return True
        except Exception as e:
            print(f"❌ 连接失败: {e}")
            return False
    
    async def send_start_message(self, config=None, task_id=None):
        """发送启动消息"""
        if config is None:
            config = {
                "video_format": "jpeg",
                "enable_tracking": True,
                "confidence_threshold": 0.5,
                "decoder": "service",
                "need_realtime_video": False,
                "need_record_video": True,
                "output_mode": "standard",
            }
        
        message = {
            "type": "start",
            "config": config
        }
        if task_id is not None:
            message["taskId"] = task_id
        
        print(f"📤 发送启动消息: {message}")
        await self.ws.send(json.dumps(message))
        
        # 等待响应
        response = await self.ws.recv()
        resp_data = json.loads(response)
        print(f"📥 收到响应: {resp_data}")
        
        if resp_data.get("type") == "status" and resp_data.get("data", {}).get("status") == "started":
            print("✅ 服务已启动")
            data = resp_data.get("data", {})
            play_url = data.get("playUrl") or data.get("flvUrl") or ""
            rtmp_url = data.get("rtmpUrl") or data.get("streamOutput") or ""
            if play_url:
                print(f"🎞️ HTTP-FLV播放地址: {play_url}")
            if rtmp_url:
                print(f"📡 RTMP推流地址: {rtmp_url}")
            if task_id is not None:
                print(f"📨 已请求服务端开始回调预览地址: taskId={task_id}, viewUrl={play_url}")
            else:
                print("ℹ️ 未传--task-id，本地压测不会向平台回调预览地址")
            self.start_time = time.time()
            return True
        else:
            print(f"⚠️ 启动失败: {resp_data}")
            return False
    
    async def send_frame(self, frame):
        """发送一帧图像"""
        # 编码为JPEG
        _, buffer = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
        frame_bytes = buffer.tobytes()
        
        # 发送二进制帧
        await self.ws.send(frame_bytes)
        self.frames_sent += 1

    async def send_packet(self, packet: bytes):
        """发送一包平台H.264/H.265 Annex-B数据。"""
        await self.ws.send(packet)
        self.frames_sent += 1

    def _make_receive_task(self):
        async def receive_loop():
            while True:
                frame_data, stats = await self.receive_frame(timeout=10.0)
                if frame_data is None and stats is None:
                    break
                if stats:
                    print(f"📊 统计: 帧号={self._stat_value(stats, 'frame_count', 'frameCount')}, "
                          f"前向={self._stat_value(stats, 'forward_count', 'forwardCount')}, "
                          f"后向={self._stat_value(stats, 'backward_count', 'backwardCount')}, "
                          f"净={self._stat_value(stats, 'net_count', 'netCount')}, "
                          f"task_id={self._stat_value(stats, 'taskId', 'task_id', 'N/A')}")
        return asyncio.create_task(receive_loop())

    async def request_stats_once(self, timeout=3.0):
        """主动请求一次当前统计，返回收到的stats。"""
        await self.ws.send(json.dumps({"type": "get_stats", "data": {}}))
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline:
            remaining = max(0.1, deadline - time.perf_counter())
            frame_data, stats = await self.receive_frame(timeout=min(remaining, 1.0))
            if stats is not None:
                return stats
            if frame_data is not None:
                continue
            break
        return None

    async def wait_for_processed_frames(self, target_frames, timeout=15.0, poll_interval=0.5):
        """等待服务端处理帧数追上发送数，并补齐最终统计快照。"""
        if target_frames <= 0:
            return None
        deadline = time.perf_counter() + timeout
        latest_stats = None
        last_frame_count = -1
        stable_polls = 0
        while time.perf_counter() < deadline:
            stats = await self.request_stats_once(timeout=2.0)
            if stats:
                latest_stats = stats
                frame_count = int(self._stat_value(stats, "frame_count", "frameCount") or 0)
                if frame_count >= target_frames:
                    return latest_stats
                if frame_count == last_frame_count:
                    stable_polls += 1
                    if stable_polls >= 3:
                        return latest_stats
                else:
                    last_frame_count = frame_count
                    stable_polls = 0
            await asyncio.sleep(poll_interval)
        return latest_stats
    
    async def receive_frame(self, timeout=5.0):
        """接收处理后的帧"""
        try:
            # 设置超时
            response = await asyncio.wait_for(self.ws.recv(), timeout=timeout)
            
            # 判断是二进制帧还是JSON消息
            if isinstance(response, bytes):
                # 二进制帧
                self.frames_received += 1
                return response, None
            else:
                # JSON消息(stats/status/error)
                data = json.loads(response)
                msg_type = data.get("type")
                
                if msg_type == "stats":
                    stats = data.get("data", {})
                    self.stats_received.append(stats)
                    return None, stats
                elif msg_type == "error":
                    print(f"❌ 收到错误: {data.get('data', {}).get('message', 'Unknown')}")
                    return None, None
                else:
                    return None, data
        
        except asyncio.TimeoutError:
            print(f"⚠️ 接收超时({timeout}秒)")
            return None, None
        except websockets.exceptions.ConnectionClosed:
            print("⚠️ 连接已关闭")
            return None, None
    
    async def send_stop_message(self):
        """发送停止消息"""
        message = {"type": "stop", "data": {}}
        print("📤 发送停止消息")
        await self.ws.send(json.dumps(message))
        
        # 等待响应
        response = await self.ws.recv()
        resp_data = json.loads(response)
        print(f"📥 收到响应: {resp_data}")
    
    async def close(self):
        """关闭连接"""
        if self.ws:
            await self.ws.close()
            print("🔌 连接已关闭")
    
    async def test_with_video(self, video_path, max_frames=None, send_interval=0.04, task_id=None):
        """
        使用视频文件测试
        
        Args:
            video_path: 视频文件路径
            max_frames: 最大发送帧数(None表示全部)
            send_interval: 发送帧间隔(秒)
        """
        # 打开视频
        cap = cv2.VideoCapture(video_path)
        if not cap.isOpened():
            print(f"❌ 无法打开视频: {video_path}")
            return
        
        fps = cap.get(cv2.CAP_PROP_FPS)
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        
        print(f"\n📹 视频信息:")
        print(f"  路径: {video_path}")
        print(f"  FPS: {fps}")
        print(f"  总帧数: {total_frames}")
        print(f"  发送间隔: {send_interval}秒 (模拟{1/send_interval:.1f} FPS)")
        print(f"  最大发送帧数: {max_frames or '全部'}")
        print()
        
        # 连接
        if not await self.connect():
            return
        
        # 启动服务
        if not await self.send_start_message(task_id=task_id):
            await self.close()
            return
        
        receive_task = self._make_receive_task()
        
        # 发送帧
        frame_count = 0
        try:
            while True:
                ret, frame = cap.read()
                if not ret:
                    break
                
                # 发送帧
                await self.send_frame(frame)
                frame_count += 1
                
                if frame_count % 50 == 0:
                    elapsed = time.time() - self.start_time
                    fps_actual = frame_count / elapsed if elapsed > 0 else 0
                    print(f"⏱️  已发送: {frame_count}帧, "
                          f"已接收: {self.frames_received}帧, "
                          f"实际FPS: {fps_actual:.1f}, "
                          f"耗时: {elapsed:.1f}秒")
                
                # 达到最大帧数
                if max_frames and frame_count >= max_frames:
                    print(f"✅ 达到最大帧数: {max_frames}")
                    break
                
                # 控制发送速率
                await asyncio.sleep(send_interval)
        
        except Exception as e:
            print(f"❌ 发送过程出错: {e}")
        
        finally:
            cap.release()
        
        # 等待接收完成(最多等5秒)
        print("\n⏳ 等待接收剩余帧...")
        try:
            await asyncio.wait_for(receive_task, timeout=5.0)
        except asyncio.TimeoutError:
            receive_task.cancel()
        
        # 发送停止消息
        try:
            await self.send_stop_message()
            await asyncio.sleep(1)  # 等待服务器处理
        except:
            pass
        
        # 关闭连接
        await self.close()
        
        # 打印总结
        self.print_summary()
    
    async def test_with_synthetic_frames(self, num_frames=300, width=1920, height=1080, send_interval=0.04, task_id=None):
        """
        使用合成帧测试
        
        Args:
            num_frames: 发送帧数
            width: 帧宽度
            height: 帧高度
            send_interval: 发送间隔(秒)
        """
        print(f"\n🎨 合成帧测试:")
        print(f"  分辨率: {width}x{height}")
        print(f"  帧数: {num_frames}")
        print(f"  发送间隔: {send_interval}秒 (模拟{1/send_interval:.1f} FPS)")
        print()
        
        # 连接
        if not await self.connect():
            return
        
        # 启动服务
        if not await self.send_start_message(task_id=task_id):
            await self.close()
            return
        
        receive_task = self._make_receive_task()
        
        # 发送合成帧
        try:
            for i in range(num_frames):
                # 创建随机彩色图像
                frame = np.random.randint(0, 255, (height, width, 3), dtype=np.uint8)
                
                # 添加文本标识
                cv2.putText(frame, f"Frame {i+1}", (50, 50), 
                           cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
                
                # 发送
                await self.send_frame(frame)
                
                if (i + 1) % 50 == 0:
                    elapsed = time.time() - self.start_time
                    fps_actual = (i + 1) / elapsed if elapsed > 0 else 0
                    print(f"⏱️  已发送: {i+1}帧, "
                          f"已接收: {self.frames_received}帧, "
                          f"实际FPS: {fps_actual:.1f}, "
                          f"耗时: {elapsed:.1f}秒")
                
                await asyncio.sleep(send_interval)
        
        except Exception as e:
            print(f"❌ 发送过程出错: {e}")
        
        # 等待接收完成
        print("\n⏳ 等待接收剩余帧...")
        try:
            await asyncio.wait_for(receive_task, timeout=5.0)
        except asyncio.TimeoutError:
            receive_task.cancel()
        
        # 发送停止消息
        try:
            await self.send_stop_message()
            await asyncio.sleep(1)
        except:
            pass
        
        # 关闭连接
        await self.close()
        
        # 打印总结
        self.print_summary()

    async def test_with_platform_samples(self, samples_dir, max_frames=None, send_interval=0.04, task_id=None):
        """使用平台采集的H.264/H.265 Annex-B包测试生产实时链路。"""
        samples_path = Path(samples_dir)
        files = sorted(samples_path.glob("platform_frame_*_h264_or_h265_annexb.bin"))
        if max_frames:
            files = files[:max_frames]
        if not files:
            print(f"❌ 没有找到平台样本: {samples_path}/platform_frame_*_h264_or_h265_annexb.bin")
            return

        print(f"\n📦 平台样本实时测试:")
        print(f"  样本目录: {samples_path}")
        print(f"  样本数: {len(files)}")
        print(f"  发送间隔: {send_interval}秒 (模拟{1/send_interval:.1f} FPS)")
        print()

        if not await self.connect():
            return

        config = {
            "decoder": "ffmpeg",
            "need_realtime_video": False,
            "need_record_video": True,
            "output_mode": "standard",
        }
        if not await self.send_start_message(config=config, task_id=task_id):
            await self.close()
            return

        receive_task = self._make_receive_task()
        try:
            send_started = time.perf_counter()
            self.send_phase_start = send_started
            for idx, path in enumerate(files, start=1):
                await self.send_packet(path.read_bytes())
                if idx % 50 == 0:
                    elapsed = time.time() - self.start_time
                    fps_actual = idx / elapsed if elapsed > 0 else 0
                    print(f"⏱️  已发送: {idx}包, "
                          f"已接收JPEG: {self.frames_received}帧, "
                          f"实际发送FPS: {fps_actual:.1f}, "
                          f"耗时: {elapsed:.1f}秒")
                next_send_at = send_started + idx * send_interval
                sleep_s = next_send_at - time.perf_counter()
                if sleep_s > 0:
                    await asyncio.sleep(sleep_s)
            self.send_phase_end = time.perf_counter()
        except Exception as e:
            self.send_phase_end = time.perf_counter()
            print(f"❌ 发送过程出错: {e}")

        print("\n⏳ 等待接收剩余统计...")
        try:
            await asyncio.wait_for(receive_task, timeout=5.0)
        except asyncio.TimeoutError:
            receive_task.cancel()
            await asyncio.gather(receive_task, return_exceptions=True)

        print("🔎 主动请求最终统计...")
        latest_stats = await self.wait_for_processed_frames(len(files), timeout=15.0)
        if latest_stats:
            frame_count = self._stat_value(latest_stats, "frame_count", "frameCount")
            print(f"📌 最终快照: 帧号={frame_count}, "
                  f"前向={self._stat_value(latest_stats, 'forward_count', 'forwardCount')}, "
                  f"后向={self._stat_value(latest_stats, 'backward_count', 'backwardCount')}, "
                  f"净={self._stat_value(latest_stats, 'net_count', 'netCount')}")

        try:
            await self.send_stop_message()
            await asyncio.sleep(1)
        except Exception:
            pass

        await self.close()
        self.print_summary()
    
    def print_summary(self):
        """打印测试总结"""
        elapsed = time.time() - self.start_time if self.start_time else 0
        
        print("\n" + "=" * 60)
        print("测试总结")
        print("=" * 60)
        print(f"总耗时: {elapsed:.2f}秒")
        print(f"发送帧数: {self.frames_sent}")
        print(f"接收帧数(WebSocket JPEG): {self.frames_received}")
        print(f"未回传JPEG帧数: {self.frames_sent - self.frames_received}")
        send_elapsed = 0.0
        if self.send_phase_start is not None and self.send_phase_end is not None:
            send_elapsed = self.send_phase_end - self.send_phase_start
        if send_elapsed > 0:
            print(f"发送阶段耗时: {send_elapsed:.2f}秒")
            print(f"平均发送FPS(发送阶段): {self.frames_sent / send_elapsed:.2f}")
        else:
            print(f"平均发送FPS: {self.frames_sent / elapsed if elapsed > 0 else 0:.2f}")
        print(f"平均接收FPS: {self.frames_received / elapsed if elapsed > 0 else 0:.2f}")
        print(f"收到统计信息次数: {len(self.stats_received)}")
        
        if self.stats_received:
            last_stats = self.stats_received[-1]
            net_count = self._stat_value(last_stats, 'net_count', 'netCount')
            print(f"\n最终统计:")
            print(f"  帧数: {self._stat_value(last_stats, 'frame_count', 'frameCount')}")
            print(f"  前向计数: {self._stat_value(last_stats, 'forward_count', 'forwardCount')}")
            print(f"  后向计数: {self._stat_value(last_stats, 'backward_count', 'backwardCount')}")
            print(f"  净计数: {net_count}")
            print(f"  平台回调countActual: {net_count}")
            print(f"  task_id: {self._stat_value(last_stats, 'taskId', 'task_id', 'N/A')}")
        
        print("=" * 60)


async def main():
    parser = argparse.ArgumentParser(description="实时点数服务测试")
    parser.add_argument("--server", default="ws://localhost:8000", help="服务器地址")
    parser.add_argument("--stream-id", default="test_stream", help="流ID")
    parser.add_argument("--task-id", help="平台任务ID；传数字时会用于预览地址和完成回调")
    parser.add_argument("--mode", choices=["video", "synthetic", "samples"], default="synthetic",
                       help="测试模式: video(JPEG视频帧), synthetic(合成JPEG帧), samples(平台H264/H265包)")
    parser.add_argument("--video", help="视频文件路径(mode=video时必需)")
    parser.add_argument("--samples-dir", help="平台样本目录(mode=samples时必需)")
    parser.add_argument("--frames", type=int, default=300, help="最大帧数")
    parser.add_argument("--fps", type=float, default=25.0, help="模拟FPS")
    parser.add_argument("--width", type=int, default=1920, help="合成帧宽度")
    parser.add_argument("--height", type=int, default=1080, help="合成帧高度")
    
    args = parser.parse_args()
    
    tester = RealtimeStreamTester(server_url=args.server, stream_id=args.stream_id)
    
    send_interval = 1.0 / args.fps
    
    if args.mode == "video":
        if not args.video:
            print("❌ mode=video时必须指定--video参数")
            return
        
        if not Path(args.video).exists():
            print(f"❌ 视频文件不存在: {args.video}")
            return
        
        await tester.test_with_video(
            args.video,
            max_frames=args.frames,
            send_interval=send_interval,
            task_id=args.task_id,
        )
    elif args.mode == "samples":
        if not args.samples_dir:
            print("❌ mode=samples时必须指定--samples-dir参数")
            return
        await tester.test_with_platform_samples(
            args.samples_dir,
            max_frames=args.frames,
            send_interval=send_interval,
            task_id=args.task_id,
        )
    
    else:  # synthetic
        await tester.test_with_synthetic_frames(
            num_frames=args.frames,
            width=args.width,
            height=args.height,
            send_interval=send_interval,
            task_id=args.task_id,
        )


if __name__ == "__main__":
    asyncio.run(main())
