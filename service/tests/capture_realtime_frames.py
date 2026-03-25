# -*- coding: utf-8 -*-
"""
捕获实时WebSocket视频帧并分析
用于分析后端发送的原始视频帧的帧率和清晰度
"""

import asyncio
import websockets
import json
import cv2
import numpy as np
from datetime import datetime
from pathlib import Path
from typing import List, Tuple
import time


class FrameCapture:
    """视频帧捕获和分析工具"""
    
    def __init__(self, stream_id: str, output_dir: str = "frame_analysis"):
        self.stream_id = stream_id
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(exist_ok=True)
        
        self.frames: List[np.ndarray] = []
        self.frame_timestamps: List[float] = []
        self.frame_sizes: List[int] = []
        self.start_time = None
        
    async def capture(self, max_frames: int = 300, duration_seconds: int = 10):
        """
        捕获实时视频帧
        
        Args:
            max_frames: 最多捕获帧数
            duration_seconds: 最长捕获时长(秒)
        """
        ws_url = f"ws://localhost:8000/api/v1/video/ws/video/{self.stream_id}"
        
        print(f"🔗 正在连接: {ws_url}")
        
        async with websockets.connect(
            ws_url,
            max_size=20*1024*1024  # 20MB
        ) as websocket:
            # 1. 等待connected消息
            msg = await websocket.recv()
            print(f"✅ 连接成功: {msg}")
            
            # 2. 发送start消息
            start_msg = {
                "type": "start",
                "config": {
                    "ref_line": {
                        "point_a": [480, 819],
                        "point_b": [1740, 766]
                    },
                    "positive_cross_direction": 1
                }
            }
            await websocket.send(json.dumps(start_msg))
            print("📤 已发送start消息")
            
            # 3. 开始捕获帧
            self.start_time = time.time()
            frame_count = 0
            
            print(f"📹 开始捕获视频帧 (最多{max_frames}帧或{duration_seconds}秒)")
            print("=" * 60)
            
            try:
                while frame_count < max_frames:
                    # 检查超时
                    elapsed = time.time() - self.start_time
                    if elapsed > duration_seconds:
                        print(f"\n⏱️ 达到时长限制({duration_seconds}秒),停止捕获")
                        break
                    
                    # 接收消息
                    msg = await asyncio.wait_for(websocket.recv(), timeout=5.0)
                    
                    # 只处理二进制视频帧
                    if isinstance(msg, bytes):
                        frame_count += 1
                        timestamp = time.time() - self.start_time
                        
                        # 解码视频帧
                        frame = self._decode_frame(msg)
                        if frame is not None:
                            self.frames.append(frame)
                            self.frame_timestamps.append(timestamp)
                            self.frame_sizes.append(len(msg))
                            
                            if frame_count % 50 == 0:
                                print(f"  已捕获 {frame_count} 帧, 耗时={timestamp:.2f}秒, "
                                      f"平均帧率={frame_count/timestamp:.2f}fps")
                    
                    elif isinstance(msg, str):
                        # 跳过JSON控制消息
                        try:
                            data = json.loads(msg)
                            if data.get("type") == "stats":
                                # 每隔100帧打印一次stats
                                if frame_count % 100 == 0:
                                    print(f"  📊 统计: {data.get('data', {})}")
                        except:
                            pass
            
            except asyncio.TimeoutError:
                print("\n⏱️ 接收超时,停止捕获")
            except Exception as e:
                print(f"\n❌ 捕获过程出错: {e}")
            
            # 4. 发送stop消息
            try:
                stop_msg = {"type": "stop"}
                await websocket.send(json.dumps(stop_msg))
                print("\n🛑 已发送stop消息")
            except:
                pass
        
        print("=" * 60)
        print(f"✅ 捕获完成: 共{len(self.frames)}帧")
    
    def _decode_frame(self, frame_data: bytes) -> Optional[np.ndarray]:
        """解码视频帧"""
        try:
            nparr = np.frombuffer(frame_data, np.uint8)
            frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
            return frame
        except Exception as e:
            print(f"⚠️ 解码失败: {e}")
            return None
    
    def analyze(self):
        """分析捕获的帧数据"""
        if not self.frames:
            print("❌ 没有捕获到视频帧")
            return
        
        print("\n" + "=" * 60)
        print("📊 视频帧分析报告")
        print("=" * 60)
        
        # 1. 帧数统计
        total_frames = len(self.frames)
        total_duration = self.frame_timestamps[-1] if self.frame_timestamps else 0
        avg_fps = total_frames / total_duration if total_duration > 0 else 0
        
        print(f"\n【帧数统计】")
        print(f"  总帧数: {total_frames}")
        print(f"  总时长: {total_duration:.2f} 秒")
        print(f"  平均帧率: {avg_fps:.2f} fps")
        
        # 2. 分辨率分析
        first_frame = self.frames[0]
        height, width = first_frame.shape[:2]
        print(f"\n【分辨率】")
        print(f"  宽度: {width}px")
        print(f"  高度: {height}px")
        print(f"  宽高比: {width/height:.2f}")
        
        # 3. 数据大小分析
        avg_size = np.mean(self.frame_sizes)
        min_size = np.min(self.frame_sizes)
        max_size = np.max(self.frame_sizes)
        total_size = sum(self.frame_sizes)
        
        print(f"\n【数据大小】")
        print(f"  平均每帧: {avg_size/1024:.2f} KB")
        print(f"  最小帧: {min_size/1024:.2f} KB")
        print(f"  最大帧: {max_size/1024:.2f} KB")
        print(f"  总数据量: {total_size/1024/1024:.2f} MB")
        print(f"  平均码率: {(total_size*8/total_duration/1024/1024):.2f} Mbps")
        
        # 4. 帧间隔分析
        if len(self.frame_timestamps) > 1:
            intervals = [
                self.frame_timestamps[i+1] - self.frame_timestamps[i]
                for i in range(len(self.frame_timestamps)-1)
            ]
            avg_interval = np.mean(intervals)
            min_interval = np.min(intervals)
            max_interval = np.max(intervals)
            std_interval = np.std(intervals)
            
            print(f"\n【帧间隔分析】")
            print(f"  平均间隔: {avg_interval*1000:.2f} ms")
            print(f"  最小间隔: {min_interval*1000:.2f} ms")
            print(f"  最大间隔: {max_interval*1000:.2f} ms")
            print(f"  间隔标准差: {std_interval*1000:.2f} ms")
            print(f"  间隔稳定性: {'✅ 稳定' if std_interval < 0.05 else '⚠️ 波动较大'}")
        
        # 5. 清晰度评估(基于拉普拉斯方差)
        print(f"\n【清晰度评估】")
        print("  正在计算图像清晰度...")
        
        # 取样分析(每10帧分析一次)
        sample_indices = range(0, len(self.frames), max(1, len(self.frames)//10))
        sharpness_scores = []
        
        for idx in sample_indices:
            frame = self.frames[idx]
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            laplacian = cv2.Laplacian(gray, cv2.CV_64F)
            sharpness = laplacian.var()
            sharpness_scores.append(sharpness)
        
        avg_sharpness = np.mean(sharpness_scores)
        
        print(f"  拉普拉斯方差: {avg_sharpness:.2f}")
        if avg_sharpness > 500:
            print(f"  清晰度等级: ⭐⭐⭐⭐⭐ 优秀")
        elif avg_sharpness > 200:
            print(f"  清晰度等级: ⭐⭐⭐⭐ 良好")
        elif avg_sharpness > 100:
            print(f"  清晰度等级: ⭐⭐⭐ 一般")
        else:
            print(f"  清晰度等级: ⭐⭐ 较差(可能模糊)")
        
        print("=" * 60)
    
    def save_video(self, output_filename: str = None):
        """保存捕获的帧为视频文件"""
        if not self.frames:
            print("❌ 没有帧数据可保存")
            return None
        
        if output_filename is None:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            output_filename = f"captured_{self.stream_id}_{timestamp}.mp4"
        
        output_path = self.output_dir / output_filename
        
        print(f"\n💾 正在保存视频: {output_path}")
        
        # 获取第一帧的尺寸
        height, width = self.frames[0].shape[:2]
        
        # 计算实际帧率
        total_duration = self.frame_timestamps[-1] if self.frame_timestamps else 1
        fps = len(self.frames) / total_duration
        
        print(f"  分辨率: {width}x{height}")
        print(f"  帧率: {fps:.2f} fps")
        print(f"  总帧数: {len(self.frames)}")
        
        # 创建视频写入器
        fourcc = cv2.VideoWriter_fourcc(*'mp4v')
        video_writer = cv2.VideoWriter(
            str(output_path),
            fourcc,
            fps,
            (width, height)
        )
        
        if not video_writer.isOpened():
            print("❌ 无法创建视频写入器")
            return None
        
        # 写入所有帧
        for i, frame in enumerate(self.frames):
            video_writer.write(frame)
            if (i+1) % 100 == 0:
                print(f"  写入进度: {i+1}/{len(self.frames)}")
        
        video_writer.release()
        print(f"✅ 视频保存成功: {output_path}")
        
        # 文件大小
        file_size = output_path.stat().st_size
        print(f"  文件大小: {file_size/1024/1024:.2f} MB")
        
        return output_path
    
    def save_sample_frames(self, count: int = 10):
        """保存采样帧为图片"""
        if not self.frames:
            print("❌ 没有帧数据可保存")
            return
        
        print(f"\n🖼️ 保存 {count} 个采样帧...")
        
        # 均匀采样
        indices = np.linspace(0, len(self.frames)-1, count, dtype=int)
        
        for i, idx in enumerate(indices):
            frame = self.frames[idx]
            timestamp = self.frame_timestamps[idx]
            
            output_filename = f"frame_{self.stream_id}_{i+1:02d}_t{timestamp:.2f}s.jpg"
            output_path = self.output_dir / output_filename
            
            cv2.imwrite(str(output_path), frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
            print(f"  保存帧 {i+1}/{count}: {output_filename}")
        
        print(f"✅ 采样帧保存完成,保存在: {self.output_dir}")


async def main():
    """主函数"""
    print("=" * 60)
    print("📹 实时视频帧捕获和分析工具")
    print("=" * 60)
    
    # 配置
    stream_id = input("请输入stream_id(默认: test_capture): ").strip() or "test_capture"
    max_frames = int(input("捕获帧数(默认300): ").strip() or "300")
    duration = int(input("捕获时长/秒(默认10): ").strip() or "10")
    
    print(f"\n📋 配置:")
    print(f"  Stream ID: {stream_id}")
    print(f"  最大帧数: {max_frames}")
    print(f"  最长时长: {duration}秒")
    print()
    
    # 创建捕获器
    capturer = FrameCapture(stream_id)
    
    # 捕获帧
    try:
        await capturer.capture(max_frames=max_frames, duration_seconds=duration)
    except KeyboardInterrupt:
        print("\n\n⚠️ 用户中断捕获")
    except Exception as e:
        print(f"\n❌ 捕获失败: {e}")
        import traceback
        traceback.print_exc()
        return
    
    # 分析帧数据
    capturer.analyze()
    
    # 保存选项
    print("\n" + "=" * 60)
    print("💾 保存选项")
    print("=" * 60)
    
    save_video = input("是否保存为视频文件? (y/n, 默认y): ").strip().lower()
    if save_video != 'n':
        capturer.save_video()
    
    save_frames = input("是否保存采样帧为图片? (y/n, 默认y): ").strip().lower()
    if save_frames != 'n':
        frame_count = int(input("保存多少张(默认10): ").strip() or "10")
        capturer.save_sample_frames(count=frame_count)
    
    print("\n✅ 任务完成!")


if __name__ == "__main__":
    asyncio.run(main())
