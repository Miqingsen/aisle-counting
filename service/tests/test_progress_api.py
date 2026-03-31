#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
进度查询API测试脚本
"""

import asyncio
import httpx
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


async def test_progress_api():
    """测试进度查询API"""
    
    base_url = "http://localhost:8000/api/v1/progress"
    
    print("=" * 60)
    print("进度查询API测试")
    print("=" * 60)
    
    async with httpx.AsyncClient(timeout=30.0) as client:
        
        # 测试1: 查询不存在的任务
        print("\n[测试1] 查询不存在的任务")
        print("-" * 60)
        try:
            response = await client.get(f"{base_url}/tasks/nonexistent_task/progress")
            result = response.json()
            print(f"状态码: {response.status_code}")
            print(f"响应: {result}")
            
            if result['code'] == 404:
                print("✅ 正确返回404")
            else:
                print("❌ 应该返回404")
        except Exception as e:
            print(f"❌ 请求失败: {e}")
        
        # 测试2: 查询所有任务
        print("\n[测试2] 查询所有任务")
        print("-" * 60)
        try:
            response = await client.get(f"{base_url}/tasks/progress/all")
            result = response.json()
            print(f"状态码: {response.status_code}")
            print(f"任务总数: {result['data']['total']}")
            
            if result['data']['total'] > 0:
                print("\n当前活动任务:")
                for task in result['data']['tasks']:
                    if task['task_type'] == 'history':
                        print(f"  - {task['task_id']}: {task['task_type']} | "
                              f"阶段={task.get('stage', 'N/A')} | "
                              f"总进度={task.get('overall_progress', 0):.1f}% | "
                              f"{task['status']} | {task['message']}")
                    else:
                        print(f"  - {task['task_id']}: {task['task_type']} | "
                              f"已处理={task.get('processed_frames', 0)}帧 | "
                              f"{task['status']} | {task['message']}")
            else:
                print("  (暂无活动任务)")
        except Exception as e:
            print(f"❌ 请求失败: {e}")
        
        # 测试3: 如果有任务,查询第一个任务的进度
        if result['data']['total'] > 0:
            first_task_id = result['data']['tasks'][0]['task_id']
            print(f"\n[测试3] 查询任务进度: {first_task_id}")
            print("-" * 60)
            try:
                response = await client.get(f"{base_url}/tasks/{first_task_id}/progress")
                result = response.json()
                print(f"状态码: {response.status_code}")
                
                if result['code'] == 200:
                    task = result['data']
                    print(f"✅ 查询成功:")
                    print(f"  任务ID: {task['task_id']}")
                    print(f"  任务类型: {task['task_type']}")
                    print(f"  状态: {task['status']}")
                    
                    if task['task_type'] == 'history':
                        print(f"  当前阶段: {task.get('stage', 'N/A')}")
                        print(f"  阶段进度: {task.get('stage_progress', 0):.1f}%")
                        print(f"  总进度: {task.get('overall_progress', 0):.1f}%")
                        print(f"  总帧数: {task.get('total_frames', 'N/A')}")
                        print(f"  已处理帧数: {task.get('processed_frames', 0)}")
                    else:
                        print(f"  已处理帧数: {task.get('processed_frames', 0)}")
                    
                    print(f"  说明: {task['message']}")
                    if task.get('start_time'):
                        print(f"  开始时间: {task['start_time']}")
                else:
                    print(f"❌ 查询失败: {result['message']}")
            except Exception as e:
                print(f"❌ 请求失败: {e}")
    
    print("\n" + "=" * 60)
    print("测试完成")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(test_progress_api())
