"""
WebSocket Stop消息测试端点
用于诊断后端发送的stop消息是否能被正确接收
"""
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from datetime import datetime
import json
import logging

router = APIRouter()
logger = logging.getLogger(__name__)


@router.websocket("/test/stop/{test_id}")
async def test_stop_endpoint(websocket: WebSocket, test_id: str):
    """
    测试stop消息接收的专用端点
    
    用法:
    1. 后端连接: ws://192.168.3.159:8000/api/v1/video/test/stop/test123
    2. 后端发送任意消息
    3. 观察服务器日志
    """
    await websocket.accept()
    
    logger.info("=" * 80)
    logger.info(f"🧪 测试连接已建立: test_id={test_id}, client={websocket.client}")
    logger.info("=" * 80)
    
    message_count = 0
    
    try:
        while True:
            message = await websocket.receive()
            message_count += 1
            
            timestamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
            
            # 详细记录所有消息类型
            logger.info("=" * 80)
            logger.info(f"📨 [{timestamp}] 收到消息 #{message_count}")
            logger.info(f"   test_id: {test_id}")
            logger.info(f"   message keys: {list(message.keys())}")
            logger.info(f"   message type: {message.get('type')}")
            
            # 检查文本消息
            if "text" in message:
                text = message["text"]
                logger.info(f"   ✅ 这是文本消息!")
                logger.info(f"   原始文本: {text}")
                
                try:
                    data = json.loads(text)
                    logger.info(f"   ✅ JSON解析成功!")
                    logger.info(f"   解析结果: {data}")
                    
                    # 检查是否为stop消息
                    if data.get("status") == "stop" or data.get("type") == "stop":
                        logger.info(f"   🎯 检测到stop消息!")
                        
                        # 发送确认
                        response = {
                            "type": "test_result",
                            "message": "✅ stop消息接收成功!",
                            "received_data": data,
                            "timestamp": timestamp
                        }
                        await websocket.send_json(response)
                        logger.info(f"   ✅ 已发送确认消息")
                        
                except json.JSONDecodeError as e:
                    logger.warning(f"   ⚠️ JSON解析失败: {e}")
            
            # 检查二进制消息
            elif "bytes" in message:
                data = message["bytes"]
                logger.info(f"   📦 这是二进制消息!")
                logger.info(f"   大小: {len(data)} 字节")
                logger.info(f"   前100字节: {data[:100]}")
                
                # 尝试解码为文本
                try:
                    text = data.decode('utf-8')
                    logger.info(f"   ✅ 可以解码为文本: {text[:200]}")
                    
                    try:
                        json_data = json.loads(text)
                        logger.info(f"   ✅ 可以解析为JSON!")
                        logger.info(f"   解析结果: {json_data}")
                        
                        # 检查是否为stop消息
                        if json_data.get("status") == "stop" or json_data.get("type") == "stop":
                            logger.info(f"   🎯 检测到stop消息(但它被错误地当作二进制发送了)!")
                            
                            # 发送确认
                            response = {
                                "type": "test_result",
                                "message": "⚠️ stop消息接收成功,但格式错误(应为文本,实际为二进制)",
                                "received_data": json_data,
                                "timestamp": timestamp,
                                "warning": "请使用sendText()而不是send()发送控制消息"
                            }
                            await websocket.send_json(response)
                            logger.info(f"   ✅ 已发送确认消息(包含警告)")
                            
                    except json.JSONDecodeError:
                        logger.info(f"   ℹ️ 不是JSON格式,可能是视频帧数据")
                        
                except UnicodeDecodeError:
                    logger.info(f"   ℹ️ 无法解码为文本,确定是二进制数据(视频帧)")
            
            # 其他类型
            else:
                logger.warning(f"   ⚠️ 未知消息类型!")
                logger.warning(f"   完整消息: {message}")
            
            logger.info("=" * 80)
            
    except WebSocketDisconnect:
        logger.info("=" * 80)
        logger.info(f"🔌 测试连接已断开: test_id={test_id}, 共收到{message_count}条消息")
        logger.info("=" * 80)
    
    except Exception as e:
        logger.error("=" * 80)
        logger.error(f"❌ 测试过程中出错: test_id={test_id}, error={e}", exc_info=True)
        logger.error("=" * 80)
