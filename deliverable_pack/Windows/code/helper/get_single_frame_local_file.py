#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
本地视频文件单帧提取工具
读取本地视频文件并提取第一帧保存为图像文件，然后调用click_points.py进行交互式点选
"""

import os
import sys
import cv2
from pathlib import Path

def get_video_file_path():
    """
    获取视频文件路径
    
    Returns:
        str: 视频文件路径
    """
    print("🎬 本地视频文件单帧提取工具")
    print("=" * 50)
    
    # 检查命令行参数
    if len(sys.argv) > 1:
        video_path = sys.argv[1]
        print(f"从命令行参数获取视频路径: {video_path}")
    else:
        # 交互式输入
        video_path = input("请输入视频文件路径: ").strip().strip('"')
        
    # 验证文件存在性
    if not os.path.exists(video_path):
        raise FileNotFoundError(f"视频文件不存在: {video_path}")
    
    # 检查文件扩展名
    valid_extensions = ['.mp4', '.avi', '.mov', '.mkv', '.wmv', '.flv', '.webm']
    file_ext = Path(video_path).suffix.lower()
    
    if file_ext not in valid_extensions:
        print(f"警告: 文件扩展名 '{file_ext}' 可能不是支持的视频格式")
        confirm = input("是否继续? (y/n, 默认: y): ").strip().lower()
        if confirm == 'n':
            sys.exit(1)
    
    return video_path


def extract_first_frame(video_path, output_dir):
    """
    从视频文件中提取第一帧
    
    Args:
        video_path (str): 视频文件路径
        output_dir (str): 输出目录
        
    Returns:
        tuple: (图像文件路径, 帧信息字典)
    """
    print(f"🎥 正在打开视频文件: {video_path}")
    
    # 打开视频文件
    cap = cv2.VideoCapture(video_path)
    
    if not cap.isOpened():
        raise RuntimeError(f"无法打开视频文件: {video_path}")
    
    try:
        # 获取视频信息
        fps = cap.get(cv2.CAP_PROP_FPS)
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        duration = frame_count / fps if fps > 0 else 0
        
        print(f"📊 视频信息:")
        print(f"   分辨率: {width}x{height}")
        print(f"   帧率: {fps:.2f} fps")
        print(f"   总帧数: {frame_count}")
        print(f"   时长: {duration:.2f} 秒")
        
        # 读取第一帧
        ret, frame = cap.read()
        
        if not ret or frame is None:
            raise RuntimeError("无法读取视频的第一帧")
        
        # 生成输出文件名（按照用户要求命名规则）
        video_name = Path(video_path).stem
        image_filename = f"{video_name}_first_frame.jpg"
        image_path = os.path.join(output_dir, image_filename)
        
        # 保存第一帧
        print(f"💾 正在保存第一帧到: {image_path}")
        success = cv2.imwrite(image_path, frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
        
        if not success:
            raise RuntimeError(f"保存图像失败: {image_path}")
        
        print(f"✅ 第一帧已保存到: {image_path}")
        
        # 返回信息
        frame_info = {
            'width': width,
            'height': height,
            'fps': fps,
            'total_frames': frame_count,
            'duration': duration,
            'frame_shape': frame.shape,
            'video_name': video_name
        }
        
        return image_path, frame_info
        
    finally:
        # 确保释放资源
        cap.release()


def call_click_points(image_path):
    """
    调用click_points.py进行交互式点选，并移动JSON文件到指定目录
    
    Args:
        image_path (str): 图像文件路径
    """
    print("即将启动点选工具...")
    print("=" * 50)
    
    # 获取click_points.py的路径
    current_dir = Path(__file__).parent
    click_points_path = current_dir / "click_points.py"
    
    if not click_points_path.exists():
        raise FileNotFoundError(f"click_points.py 不存在于: {click_points_path}")
    
    print(f"调用点选工具: {click_points_path}")
    print(f"图像路径: {image_path}")
    print("-" * 50)
    
    try:
        # 将click_points.py的目录添加到sys.path
        sys.path.insert(0, str(current_dir))
        
        # 导入click_points模块
        import click_points
        
        # 调用main函数
        click_points.main(image_path)
        
        # 处理生成的JSON文件
        move_json_to_points_folder(image_path)
        
    except ImportError as e:
        raise ImportError(f"无法导入click_points模块: {e}")
    except Exception as e:
        raise RuntimeError(f"执行click_points时发生错误: {e}")


def move_json_to_points_folder(image_path):
    """
    将生成的JSON文件移动到指定目录
    
    Args:
        image_path (str): 图像文件路径
    """
    try:
        # 生成JSON文件名（按照用户要求）
        image_name = Path(image_path).stem  # 去掉.jpg后缀
        json_filename = f"{image_name}_points.json"
        
        # 源文件路径（image_path所在文件夹下的json_filename）
        source_json = Path(image_path).parent / json_filename
        # 目标路径
        target_dir = Path(__file__).parent / "points_json"
        target_dir.mkdir(exist_ok=True)
        target_json = target_dir / json_filename
        
        # 移动JSON文件
        if source_json.exists():
            source_json.rename(target_json)
            print(f"JSON文件已移动到: {target_json}")
        else:
            print(f"警告: JSON文件未找到: {source_json}")
            
    except Exception as e:
        print(f"警告: 移动JSON文件时出错: {e}")


def main():
    """
    主函数
    """
    try:
        # 创建输出目录（按照用户要求）
        base_dir = Path(__file__).parent
        output_dir = base_dir / "frame_output"
        output_dir.mkdir(exist_ok=True)
        
        # 获取视频文件路径
        video_path = get_video_file_path()
        
        print(f"\n视频文件: {video_path}")
        print(f"输出图像目录: {output_dir.absolute()}")
        print("=" * 50)
        
        # 提取第一帧
        image_path, frame_info = extract_first_frame(video_path, output_dir)
        
        print(f"\n提取完成:")
        print(f"   图像文件: {image_path}")
        print(f"   图像尺寸: {frame_info['width']}x{frame_info['height']}")
        print(f"   视频帧率: {frame_info['fps']:.2f} fps")
        
        # 调用click_points
        print("\n" + "=" * 50)
        call_click_points(image_path)
        
        print("\n🎉 任务完成!")
        
        # 显示生成的文件
        video_name = frame_info['video_name']
        json_file = base_dir / "points_json" / f"{video_name}_points.json"
        if json_file.exists():
            print(f"点选结果: {json_file}")
        
    except FileNotFoundError as e:
        print(f"\n❌ 文件错误: {e}")
        sys.exit(1)
    except RuntimeError as e:
        print(f"\n❌ 运行时错误: {e}")
        sys.exit(1)
    except KeyboardInterrupt:
        print("\n\n⚠️ 用户中断操作")
        sys.exit(1)
    except Exception as e:
        print(f"\n❌ 程序发生异常: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()