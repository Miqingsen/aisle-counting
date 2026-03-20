#!/usr/bin/env python3
"""
快速验证路由是否正确
"""
import httpx
import sys

def test_routes():
    """测试API路由"""
    base_url = "http://localhost:8000"
    
    tests = [
        ("GET", "/", "根路径"),
        ("GET", "/api/v1/health", "健康检查"),
        ("GET", "/api/v1/video/streams/capacity", "容量查询"),
        ("GET", "/api/v1/video/streams/active", "活跃流查询"),
    ]
    
    print("🔍 测试API路由...\n")
    
    success_count = 0
    fail_count = 0
    
    for method, path, desc in tests:
        url = f"{base_url}{path}"
        try:
            response = httpx.get(url, timeout=5.0)
            if response.status_code < 400:
                print(f"✅ [{response.status_code}] {desc}: {path}")
                success_count += 1
            else:
                print(f"❌ [{response.status_code}] {desc}: {path}")
                fail_count += 1
        except Exception as e:
            print(f"❌ [ERROR] {desc}: {path} - {e}")
            fail_count += 1
    
    print(f"\n{'='*60}")
    print(f"测试结果: ✅ {success_count} 成功, ❌ {fail_count} 失败")
    print(f"{'='*60}\n")
    
    if fail_count > 0:
        print("⚠️ 请确保服务已启动: python app.py")
        sys.exit(1)
    else:
        print("✅ 所有路由正常!")
        sys.exit(0)

if __name__ == "__main__":
    test_routes()
