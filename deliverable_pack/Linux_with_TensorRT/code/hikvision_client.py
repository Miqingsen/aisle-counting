# coding=utf-8
import os
import sys
import time
import ctypes
import queue
import logging
from datetime import datetime

import cv2
import numpy as np

from sdk.HCNetSDK import *
from sdk.PlayCtrl import *


class HikvisionLogger:
    """海康威视SDK客户端日志类"""
    def __init__(self, log_file='hikvision_client.log', log_level=logging.INFO):
        """
        初始化日志类
        
        Args:
            log_file: 日志文件路径
        """
        self.logger = logging.getLogger('HikvisionStreamClient')
        self.logger.setLevel(log_level)
        
        # 创建目录（如果不存在）
        log_dir = os.path.dirname(log_file)
        if log_dir and not os.path.exists(log_dir):
            os.makedirs(log_dir)
        
        # 创建文件处理器
        file_handler = logging.FileHandler(log_file, encoding='utf-8')
        file_handler.setLevel(logging.DEBUG)
        
        # 设置日志格式
        formatter = logging.Formatter(
            '%(asctime)s - %(name)s - %(levelname)s - %(message)s')
        file_handler.setFormatter(formatter)
        
        # 避免重复添加处理器
        if not self.logger.handlers:
            self.logger.addHandler(file_handler)
    
    def debug(self, message):
        """记录调试信息"""
        self.logger.debug(message)
    
    def info(self, message):
        """记录普通信息"""
        self.logger.info(message)
    
    def warning(self, message):
        """记录警告信息"""
        self.logger.warning(message)
    
    def error(self, message):
        """记录错误信息"""
        self.logger.error(message)
    
    def critical(self, message):
        """记录严重错误信息"""
        self.logger.critical(message)
    
    def log_exception(self, exception, method_name):
        """记录异常信息"""
        self.logger.error(f"方法 {method_name} 发生异常: {str(exception)}")


class HikvisionStreamClient:
    def __init__(self, ip, port, username, password, lib_base_dir, log_file='hikvision_client.log',
                 log_level=logging.INFO,
                max_queue_size=300, max_retry=3):
        """初始化：加载 SDK，加载播放库，进行基础设置"""
        # 初始化日志
        self.logger = HikvisionLogger(log_file, log_level)
        self.logger.info(f"初始化 HikvisionStreamClient，设备IP: {ip}:{port}")
        
        self.ip = ctypes.create_string_buffer(ip.encode())
        self.port = port
        self.username = ctypes.create_string_buffer(username.encode())
        self.password = ctypes.create_string_buffer(password.encode())
        
        try:
            # 自动处理 str / bytes，并确保保存为绝对路径
            # 先转换为字符串处理路径
            path_str = lib_base_dir.decode() if isinstance(lib_base_dir, bytes) else lib_base_dir
            # 获取绝对路径
            abs_path_str = os.path.abspath(path_str)
            # 转换为bytes类型保存
            self.lib_base_dir = abs_path_str.encode()
            self.logger.info(f"库基础路径设置为: {abs_path_str}")
        except Exception as e:
            self.logger.log_exception(e, "__init__")
            raise

        self.Objdll = None
        self.Playctrldll = None
        self.PlayCtrl_Port = ctypes.c_long(-1)
        self.user_id = -1
        self.real_handle = -1

        # 帧队列（生产者-消费者模型）
        self.frame_queue = queue.Queue(maxsize=max_queue_size)
        self.last_frame = None
        self.max_retry = max_retry

        # 回调引用需要保存，否则会被 Python GC 回收
        self.funcRealDataCallBack = None
        self.funcDecCB = None
        self.init_dir = os.getcwd()
        # 初始化完成标志
        self.initialized = False

        try:
            self._load_libs()
            self._init_sdk()
            self.initialized = True
            self.logger.info("SDK 初始化完成")
        except Exception as e:
            self.logger.log_exception(e, "__init__")
            raise

    class FRAME_SIZE(Structure):
        _fields_ = [
            ('nWidth', c_uint32),
            ('nHeight', c_uint32),
        ]

    # -------------------------------------------------------------
    # 加载库
    # -------------------------------------------------------------
    def _load_libs(self):
        try:
            self.logger.info(f"切换工作目录到: {self.lib_base_dir.decode()}")
            os.chdir(self.lib_base_dir.decode())

            self.logger.info("加载 libhcnetsdk.so 库")
            self.Objdll = ctypes.cdll.LoadLibrary('./libhcnetsdk.so')
            
            self.logger.info("加载 libPlayCtrl.so 库")
            self.Playctrldll = ctypes.cdll.LoadLibrary('./libPlayCtrl.so')
            
            self.logger.info("库加载完成")
        except Exception as e:
            self.logger.log_exception(e, "_load_libs")
            raise

    # -------------------------------------------------------------
    # SDK 初始化
    # -------------------------------------------------------------
    def _init_sdk(self):
        try:
            # 设置 SDK 组件路径
            self.logger.info("设置 SDK 组件路径")
            sdk_path_cfg = NET_DVR_LOCAL_SDK_PATH()
            sdk_path_cfg.sPath = self.lib_base_dir
            self.Objdll.NET_DVR_SetSDKInitCfg(2, ctypes.byref(sdk_path_cfg))

            # 设置 SSL
            self.logger.info("设置 SSL")
            ssl_lib_path = self.lib_base_dir + b'/libcrypto.so.1.1'
            self.Objdll.NET_DVR_SetSDKInitCfg(
                3, ctypes.create_string_buffer(ssl_lib_path))
            
            ssl_lib_path = self.lib_base_dir + b'/libssl.so.1.1'
            self.Objdll.NET_DVR_SetSDKInitCfg(
                4, ctypes.create_string_buffer(ssl_lib_path))

            self.logger.info("初始化 SDK")
            self.Objdll.NET_DVR_Init()

            # 播放库端口
            self.logger.info("获取播放库端口")
            if not self.Playctrldll.PlayM4_GetPort(ctypes.byref(self.PlayCtrl_Port)):
                error_msg = "PlayM4_GetPort failed"
                self.logger.error(error_msg)
                raise RuntimeError(error_msg)
            
            self.logger.info(f"获取到播放库端口: {self.PlayCtrl_Port.value}")
        except Exception as e:
            self.logger.log_exception(e, "_init_sdk")
            raise

    # -------------------------------------------------------------
    # 解码回调：生产者，将帧放入队列
    # -------------------------------------------------------------
    def _dec_cb(self, nPort, pBuf, nSize, pFrameInfo, nUser, nReserved):
        try:
            if not pBuf or nSize <= 0:
                self.logger.debug("无效的帧数据")
                return

            frame_data = ctypes.string_at(pBuf, nSize)
            frame_info = pFrameInfo.contents if pFrameInfo else None
            
            if frame_info:
                # 更新最新帧
                self.last_frame = (frame_data, frame_info)

                # 放队列（若满则丢弃旧帧）
                if self.frame_queue.full():
                    try:
                        self.frame_queue.get_nowait()
                        self.frame_queue.task_done()
                        self.logger.debug("帧队列已满，丢弃旧帧")
                    except queue.Empty:
                        pass

                try:
                    self.frame_queue.put_nowait((frame_data, self.FRAME_SIZE(frame_info.nWidth, frame_info.nHeight)))
                    self.logger.debug(f"成功将帧放入队列，大小: {nSize} 字节, 宽: {frame_info.nWidth}, 高: {frame_info.nHeight}")
                except queue.Full:
                    self.logger.warning("帧队列已满，无法放入新帧")
        except Exception as e:
            self.logger.log_exception(e, "_dec_cb")

    # -------------------------------------------------------------
    # 实时流回调
    # -------------------------------------------------------------
    def _real_data_callback(self, handle, data_type, pBuffer, buf_size, user):
        try:
            if data_type == NET_DVR_SYSHEAD:
                self.logger.debug("接收到系统头数据")
                # 设置播放流模式
                self.logger.debug("设置播放流模式")
                self.Playctrldll.PlayM4_SetStreamOpenMode(self.PlayCtrl_Port, 0)

                # 打开流
                self.logger.debug("打开流")
                if not self.Playctrldll.PlayM4_OpenStream(
                        self.PlayCtrl_Port, pBuffer, buf_size, 1024*1024):
                    error_msg = "PlayM4_OpenStream failed"
                    self.logger.error(error_msg)
                    return
                self.logger.info("流打开成功")

                # 设置解码回调
                self.logger.debug("设置解码回调")
                self.funcDecCB = DECCBFUNWIN(self._dec_cb)
                self.Playctrldll.PlayM4_SetDecCallBackExMend(
                    self.PlayCtrl_Port, self.funcDecCB, None, 0, None)

                # 开始播放
                self.logger.debug("开始播放")
                if not self.Playctrldll.PlayM4_Play(self.PlayCtrl_Port, None):
                    self.logger.error("PlayM4_Play failed")
                else:
                    self.logger.info("播放开始成功")
            elif data_type == NET_DVR_STREAMDATA:
                # 输入流数据
                self.Playctrldll.PlayM4_InputData(self.PlayCtrl_Port, pBuffer, buf_size)
        except Exception as e:
            self.logger.log_exception(e, "_real_data_callback")

    # -------------------------------------------------------------
    # 登录 + 预览
    # -------------------------------------------------------------
    def start(self, channel=1, stream_type=1):
        try:
            if not self.initialized:
                error_msg = "SDK not initialized"
                self.logger.error(error_msg)
                raise RuntimeError(error_msg)
            
            self.logger.info(f"切换回初始目录: {self.init_dir}")
            os.chdir(self.init_dir)
            
            # 登录
            self.logger.info(f"登录设备，通道: {channel}, 码流类型: {stream_type}")
            device_info = NET_DVR_DEVICEINFO_V30()
            
            # 使用max_retry实现登录重试
            retry_count = 0
            while retry_count <= self.max_retry:
                self.user_id = self.Objdll.NET_DVR_Login_V30(
                    self.ip, self.port,
                    self.username, self.password,
                    ctypes.byref(device_info)
                )
                
                if self.user_id >= 0:
                    break
                    
                retry_count += 1
                err = self.Objdll.NET_DVR_GetLastError()
                error_msg = f"Login failed (attempt {retry_count}/{self.max_retry}): {err}"
                self.logger.error(error_msg)
                
                if retry_count <= self.max_retry:
                    wait_time = min(2 * retry_count, 10)  # 指数退避，但不超过10秒
                    self.logger.info(f"{wait_time}秒后重试登录...")
                    time.sleep(wait_time)
            
            if self.user_id < 0:
                error_msg = f"登录失败，已达到最大重试次数: {self.max_retry}"
                self.logger.error(error_msg)
                raise RuntimeError(error_msg)
            
            self.logger.info(f"登录成功，user_id: {self.user_id}")

            # 注册回调
            self.logger.info("注册实时数据回调")
            self.funcRealDataCallBack = REALDATACALLBACK(self._real_data_callback)

            preview_info = NET_DVR_PREVIEWINFO()
            preview_info.hPlayWnd = 0
            preview_info.lChannel = channel
            preview_info.dwStreamType = stream_type  # 0 主码流, 1 子码流
            preview_info.dwLinkMode = 0  # TCP
            preview_info.bBlocked = 0
            preview_info.dwDisplayBufNum = 15

            self.logger.info("开始实时预览")
            self.real_handle = self.Objdll.NET_DVR_RealPlay_V40(
                self.user_id, ctypes.byref(preview_info),
                self.funcRealDataCallBack, None
            )

            if self.real_handle < 0:
                err_code = self.Objdll.NET_DVR_GetLastError()
                error_msg = f"RealPlay failed: {err_code}"
                self.logger.error(error_msg)
                raise RuntimeError(error_msg)
            
            self.logger.info(f"实时预览成功，real_handle: {self.real_handle}")
        except Exception as e:
            self.logger.log_exception(e, "start")
            raise

    # -------------------------------------------------------------
    # 获取一帧（消费者）
    # -------------------------------------------------------------
    def get_frame(self, timeout=0.5):
        try:
            data, info = self.frame_queue.get(timeout=timeout)
            self.logger.debug(f"从队列获取帧，宽: {info.nWidth}, 高: {info.nHeight}, 超时: {timeout}秒")
            img = self.yv12_to_bgr(data, info.nWidth, info.nHeight)
            self.logger.debug("帧转换成功")
            return img
        except queue.Empty:
            self.logger.debug("队列为空，未获取到帧")
            return None
        except Exception as e:
            self.logger.log_exception(e, "get_frame")
            return None

    # -------------------------------------------------------------
    # 获取底层 SDK 报告的帧率
    # -------------------------------------------------------------
    def get_frame_rate(self):
        try:
            fps = ctypes.c_float()
            if hasattr(self.Playctrldll, "PlayM4_GetCurrentFrameRateEx"):
                self.logger.debug("调用 PlayM4_GetCurrentFrameRateEx 获取帧率")
                if self.Playctrldll.PlayM4_GetCurrentFrameRateEx(self.PlayCtrl_Port, ctypes.byref(fps)):
                    self.logger.debug(f"获取帧率成功: {fps.value}")
                    return fps.value
                else:
                    self.logger.warning("获取帧率失败")
            else:
                self.logger.warning("SDK 不支持 PlayM4_GetCurrentFrameRateEx 方法")
            return 0.0
        except Exception as e:
            self.logger.log_exception(e, "get_frame_rate")
            return 0.0

    def yv12_to_bgr(self, data, width, height):
        try:
            self.logger.debug(f"开始 YV12 到 BGR 转换，宽: {width}, 高: {height}")
            frame_size = width * height
            uv_size = frame_size // 4

            y = np.frombuffer(data, dtype=np.uint8, count=frame_size)
            v = np.frombuffer(data, dtype=np.uint8, count=uv_size, offset=frame_size)
            u = np.frombuffer(data, dtype=np.uint8, count=uv_size, offset=frame_size + uv_size)

            y = y.reshape((height, width))
            u = u.reshape((height // 2, width // 2))
            v = v.reshape((height // 2, width // 2))

            # 合成 YUV420P (I420) 顺序：Y + U + V
            yuv420p = np.concatenate([y.flatten(), u.flatten(), v.flatten()])

            img = cv2.cvtColor(
                yuv420p.reshape((height * 3 // 2, width)),
                cv2.COLOR_YUV2BGR_I420
            )
            self.logger.debug("YV12 到 BGR 转换完成")
            return img
        except Exception as e:
            self.logger.log_exception(e, "yv12_to_bgr")
            raise


    # -------------------------------------------------------------
    # 停止并释放资源
    # -------------------------------------------------------------
    def stop(self):
        try:
            self.logger.info("开始释放资源")
            
            if self.real_handle >= 0:
                self.logger.info(f"停止实时预览，real_handle: {self.real_handle}")
                self.Objdll.NET_DVR_StopRealPlay(self.real_handle)
                self.real_handle = -1

            if self.PlayCtrl_Port.value >= 0:
                self.logger.info(f"停止播放，端口: {self.PlayCtrl_Port.value}")
                self.Playctrldll.PlayM4_Stop(self.PlayCtrl_Port)
                
                self.logger.info("关闭流")
                self.Playctrldll.PlayM4_CloseStream(self.PlayCtrl_Port)
                
                self.logger.info("释放播放端口")
                self.Playctrldll.PlayM4_FreePort(self.PlayCtrl_Port)
                self.PlayCtrl_Port = ctypes.c_long(-1)

            if self.user_id >= 0:
                self.logger.info(f"注销登录，user_id: {self.user_id}")
                self.Objdll.NET_DVR_Logout(self.user_id)
                self.user_id = -1

            self.logger.info("清理 SDK 资源")
            self.Objdll.NET_DVR_Cleanup()
            
            self.logger.info("资源释放完成")
        except Exception as e:
            self.logger.log_exception(e, "stop")


# -------------------------------------------------------------
# 直接运行本文件将启动一个海康威视视频流客户端
# 连接到指定的IP地址、端口、用户名和密码
# 并将获取到的视频帧保存到 ./captured_frames 目录下
# -------------------------------------------------------------
if __name__ == "__main__":
    client = HikvisionStreamClient(
        ip="58.63.33.174",
        port=92,
        username="admin1",
        password="Dt123!!!",
        lib_base_dir=b"/workspace/linux-dev-demo/lib/linux",
        log_file="./logs/hikvision_client.log",
        log_level=logging.DEBUG,
        max_queue_size=300,
        max_retry=3,
    )

    client.start()

    try:
        while True:
            frame = client.get_frame()
            if frame:
                # 确保保存目录存在
                os.makedirs("./captured_frames", exist_ok=True)
                cv2.imwrite(f"./captured_frames/{time.time()}_frame.jpg", frame)
                print("Got frame successfully")
            else:
                print("No frame received")

            print(f"FPS: {client.get_frame_rate():.2f}")
            time.sleep(0.5)

    except KeyboardInterrupt:
        print("Stopping...")
    finally:
        client.stop()
