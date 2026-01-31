#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
海康威视摄像头Linux平台SDK封装类
专门用于Linux平台的RTSP视频流登录、预览和帧获取功能

适用平台：Linux
"""

import os
import ctypes
import time
import platform
from datetime import datetime
from typing import Optional, Callable, Any

# 尝试导入必要的模块
try:
    from HCNetSDK import *
    from PlayCtrl import *
except ImportError as e:
    print(f"警告：无法导入海康威视SDK模块，请确保已正确安装HCNetSDK.py和PlayCtrl.py: {e}")


class LinuxHikvisionCamera:
    """
    海康威视摄像头Linux平台SDK类
    专门处理RTSP视频流的登录、预览和帧获取
    """
    
    def __init__(self, lib_path: str = "./lib/linux"):
        """
        初始化SDK类
        
        Args:
            lib_path: 海康威视SDK库文件的路径
        """
        self.lib_path = lib_path
        self.Objdll = None  # 网络库
        self.Playctrldll = None  # 播放库
        self.PlayCtrl_Port = ctypes.c_long(-1)  # 播放句柄
        self.lUserId = -1  # 用户ID
        self.lRealPlayHandle = -1  # 实时播放句柄
        
        # 回调函数
        self.funcRealDataCallBack_V30 = None
        self.FuncDecCB = None
        self.frame_callback: Optional[Callable] = None
        
        # 检查是否在Linux平台
        if platform.system() != "Linux":
            raise OSError("此SDK类仅支持Linux平台")
        
        # 初始化回调计数和时间管理
        self.callback_count = 0
        self.last_frame_time = time.time()
        self.frame_times = []  # 存储最近的时间戳用于滑动窗口计算
        
        print(f"Linux海康威视SDK类初始化，库路径: {lib_path}")
    
    def load_libraries(self) -> bool:
        """
        加载海康威视SDK动态库
        
        Returns:
            bool: 加载成功返回True，否则返回False
        """
        try:
            # 切换到库文件目录
            original_cwd = os.getcwd()
            os.chdir(self.lib_path)
            
            # 加载网络库和播放库
            self.Objdll = ctypes.cdll.LoadLibrary(r'./libhcnetsdk.so')
            self.Playctrldll = ctypes.cdll.LoadLibrary(r'./libPlayCtrl.so')
            
            # 恢复原工作目录
            os.chdir(original_cwd)
            
            print("动态库加载成功")
            return True
            
        except Exception as e:
            print(f"动态库加载失败: {str(e)}")
            return False
    
    def set_sdk_config(self) -> bool:
        """
        设置SDK初始化配置
        
        Returns:
            bool: 设置成功返回True，否则返回False
        """
        try:
            # 设置SDK库路径
            sdk_ComPath = NET_DVR_LOCAL_SDK_PATH()
            sdk_ComPath.sPath = self.lib_path.encode('utf-8')
            self.Objdll.NET_DVR_SetSDKInitCfg(2, ctypes.byref(sdk_ComPath))
            
            # 设置加密库路径
            crypto_path = os.path.join(self.lib_path, 'libcrypto.so.1.1').encode('utf-8')
            ssl_path = os.path.join(self.lib_path, 'libssl.so.1.1').encode('utf-8')
            
            self.Objdll.NET_DVR_SetSDKInitCfg(3, ctypes.create_string_buffer(crypto_path))
            self.Objdll.NET_DVR_SetSDKInitCfg(4, ctypes.create_string_buffer(ssl_path))
            
            print("SDK配置设置成功")
            return True
            
        except Exception as e:
            print(f"SDK配置设置失败: {str(e)}")
            return False
    
    def initialize_sdk(self) -> bool:
        """
        初始化SDK
        
        Returns:
            bool: 初始化成功返回True，否则返回False
        """
        try:
            # 初始化SDK
            self.Objdll.NET_DVR_Init()
            self.Objdll.NET_DVR_SetLogToFile(3, bytes('./SdkLog_Python/', encoding="utf-8"), False)
            
            # 获取播放句柄
            if not self.Playctrldll.PlayM4_GetPort(ctypes.byref(self.PlayCtrl_Port)):
                print('获取播放库句柄失败')
                return False
            
            print("SDK初始化成功")
            return True
            
        except Exception as e:
            print(f"SDK初始化失败: {str(e)}")
            return False
    
    def login(self, device_ip: str, device_port: int, username: str, password: str) -> bool:
        """
        登录设备
        
        Args:
            device_ip: 设备IP地址
            device_port: 设备端口
            username: 用户名
            password: 密码
            
        Returns:
            bool: 登录成功返回True，否则返回False
        """
        try:
            # 创建设备信息结构体
            device_info = NET_DVR_DEVICEINFO_V30()
            
            # 转换参数
            dev_ip_buffer = ctypes.create_string_buffer(device_ip.encode('utf-8'))
            user_name_buffer = ctypes.create_string_buffer(username.encode('utf-8'))
            password_buffer = ctypes.create_string_buffer(password.encode('utf-8'))
            
            # 登录设备
            self.lUserId = self.Objdll.NET_DVR_Login_V30(
                dev_ip_buffer, 
                device_port, 
                user_name_buffer, 
                password_buffer, 
                ctypes.byref(device_info)
            )
            
            if self.lUserId < 0:
                error_code = self.Objdll.NET_DVR_GetLastError()
                print(f'登录设备失败, 错误代码: {error_code}')
                return False
            else:
                print("设备登录成功！")
                return True
                
        except Exception as e:
            print(f"登录异常: {str(e)}")
            return False
    
    def _real_data_callback(self, lPlayHandle: int, dwDataType: int, 
                           pBuffer: ctypes.c_void_p, dwBufSize: int, pUser: Any) -> None:
        """
        实时数据回调函数 - 内部使用
        """
        self.callback_count += 1
        
        # 更新帧时间戳记录
        current_time = time.time()
        self.frame_times.append(current_time)
        
        # 保持最近3秒的时间戳记录（用于计算实际帧率）
        time_window = 3.0  # 3秒时间窗口
        while self.frame_times and (current_time - self.frame_times[0]) > time_window:
            self.frame_times.pop(0)
        
        if self.callback_count % 100 == 0:
            print("进入预览码流回调")
        
        # 处理系统头数据
        if dwDataType == NET_DVR_SYSHEAD:
            # 设置流播放模式
            self.Playctrldll.PlayM4_SetStreamOpenMode(self.PlayCtrl_Port, 0)
            
            # 打开码流，送入40字节系统头数据
            if self.Playctrldll.PlayM4_OpenStream(self.PlayCtrl_Port, pBuffer, dwBufSize, 1024 * 1024):
                print('播放库打开流成功')
            else:
                print('播放库打开流失败')
                return
            
            # 设置软解码 - 捕获可能的函数不存在异常
            try:
                if hasattr(self.Playctrldll, 'PlayM4_SetDecodeEngine'):
                    if self.Playctrldll.PlayM4_SetDecodeEngine(self.PlayCtrl_Port, 0):
                        print("PlayM4_SetDecodeEngine设置软解码成功")
                    else:
                        print("PlayM4_SetDecodeEngine设置软解码失败")
                else:
                    print("警告: PlayM4_SetDecodeEngine函数不可用，跳过软解码设置")
            except Exception as e:
                print(f"设置软解码时出错: {str(e)}")
            
            # 设置解码回调函数
            self.FuncDecCB = DECCBFUNWIN(self._dec_callback)
            self.Playctrldll.PlayM4_SetDecCallBackExMend(
                self.PlayCtrl_Port, self.FuncDecCB, None, 0, None
            )
            
            # 开始解码播放
            if self.Playctrldll.PlayM4_Play(self.PlayCtrl_Port, None):
                print('播放库播放成功')
            else:
                print('播放库播放失败')
        
        # 处理流数据
        elif dwDataType == NET_DVR_STREAMDATA:
            self.Playctrldll.PlayM4_InputData(self.PlayCtrl_Port, pBuffer, dwBufSize)
        else:
            print(f'其他数据,长度: {dwBufSize}')
    
    def _dec_callback(self, nPort: int, pBuf: ctypes.c_void_p, nSize: int, 
                     pFrameInfo: Any, nUser: Any, nReserved2: Any) -> None:
        """
        解码回调函数 - 内部使用
        """
        if self.frame_callback and pFrameInfo:
            try:
                # 获取帧信息
                frame_info = pFrameInfo.contents
                
                # 转换为Python字节数据
                frame_data = bytes((ctypes.c_ubyte * nSize).from_address(pBuf)) if pBuf else None
                
                # 调用用户提供的回调函数
                self.frame_callback({
                    'data': frame_data,
                    'width': frame_info.nWidth,
                    'height': frame_info.nHeight,
                    'type': frame_info.nType,
                    'timestamp': frame_info.nStamp,
                    'frame_number': frame_info.dwFrameNum
                })
                
            except Exception as e:
                print(f"帧回调处理异常: {str(e)}")
    
    def start_preview(self, channel: int = 1, frame_callback: Optional[Callable] = None) -> bool:
        """
        开始实时预览
        
        Args:
            channel: 通道号，默认为1
            frame_callback: 帧数据回调函数，接收包含帧数据的字典
            
        Returns:
            bool: 启动成功返回True，否则返回False
        """
        try:
            # 设置帧回调
            self.frame_callback = frame_callback
            
            # 配置预览信息
            preview_info = NET_DVR_PREVIEWINFO()
            preview_info.hPlayWnd = 0  # 无窗口显示
            preview_info.lChannel = channel
            preview_info.dwStreamType = 0  # 主码流
            preview_info.dwLinkMode = 0
            preview_info.bBlocked = 1
            
            # 创建回调函数
            self.funcRealDataCallBack_V30 = REALDATACALLBACK(self._real_data_callback)
            
            # 开始预览
            self.lRealPlayHandle = self.Objdll.NET_DVR_RealPlay_V40(
                self.lUserId, 
                ctypes.byref(preview_info), 
                self.funcRealDataCallBack_V30, 
                None
            )
            
            if self.lRealPlayHandle < 0:
                error_code = self.Objdll.NET_DVR_GetLastError()
                print(f'开始预览失败, 错误代码: {error_code}')
                return False
            else:
                print("实时预览启动成功！")
                return True
                
        except Exception as e:
            print(f"预览启动异常: {str(e)}")
            return False
    
    def capture_frame(self) -> Optional[dict]:
        """
        捕获当前帧（单次获取）
        
        Returns:
            dict: 包含帧数据的字典，失败返回None
        """
        if self.PlayCtrl_Port.value <= -1:
            print("播放库句柄无效")
            return None
        
        try:
            # 获取图像尺寸
            pWidth = c_int(0)
            pHeight = c_int(0)
            
            if not self.Playctrldll.PlayM4_GetPictureSize(self.PlayCtrl_Port, ctypes.byref(pWidth), ctypes.byref(pHeight)):
                error = self.Playctrldll.PlayM4_GetLastError(self.PlayCtrl_Port)
                print(f"获取图像尺寸失败: {error}")
                return None
            
            # 分配缓冲区
            pic_size = pWidth.value * pHeight.value * 3  # 3字节每个像素(BGR)
            pic_buffer = create_string_buffer(pic_size)
            real_size = c_int(0)
            
            # 抓取BMP图像
            if not self.Playctrldll.PlayM4_GetBMP(self.PlayCtrl_Port, ctypes.byref(pic_buffer), pic_size, ctypes.byref(real_size)):
                error = self.Playctrldll.PlayM4_GetLastError(self.PlayCtrl_Port)
                print(f"抓图失败: {error}")
                return None
            
            # 返回帧数据
            frame_data = bytes(ctypes.string_at(ctypes.byref(pic_buffer), real_size.value))
            return {
                'data': frame_data,
                'width': pWidth.value,
                'height': pHeight.value,
                'size': real_size.value,
                'timestamp': datetime.now().timestamp()
            }
            
        except Exception as e:
            print(f"抓图异常: {str(e)}")
            return None
    
    def stop_preview(self) -> bool:
        """
        停止实时预览
        
        Returns:
            bool: 停止成功返回True，否则返回False
        """
        try:
            if self.lRealPlayHandle >= 0:
                self.Objdll.NET_DVR_StopRealPlay(self.lRealPlayHandle)
                self.lRealPlayHandle = -1
            
            if self.PlayCtrl_Port.value > -1:
                self.Playctrldll.PlayM4_Stop(self.PlayCtrl_Port)
                self.Playctrldll.PlayM4_CloseStream(self.PlayCtrl_Port)
                self.Playctrldll.PlayM4_FreePort(self.PlayCtrl_Port)
                self.PlayCtrl_Port = ctypes.c_long(-1)
            
            print("预览已停止")
            return True
            
        except Exception as e:
            print(f"停止预览异常: {str(e)}")
            return False
    
    def logout(self) -> bool:
        """
        登出设备
        
        Returns:
            bool: 登出成功返回True，否则返回False
        """
        try:
            if self.lUserId >= 0:
                self.Objdll.NET_DVR_Logout(self.lUserId)
                self.lUserId = -1
            
            print("设备已登出")
            return True
            
        except Exception as e:
            print(f"登出异常: {str(e)}")
            return False
    
    def cleanup(self) -> bool:
        """
        清理SDK资源
        
        Returns:
            bool: 清理成功返回True，否则返回False
        """
        try:
            self.stop_preview()
            self.logout()
            
            if self.Objdll:
                self.Objdll.NET_DVR_Cleanup()
            
            print("SDK资源清理完成")
            return True
            
        except Exception as e:
            print(f"清理异常: {str(e)}")
            return False
    
    def is_connected(self) -> bool:
        """
        检查是否已连接
        
        Returns:
            bool: 已连接返回True，否则返回False
        """
        return self.lUserId >= 0
    
    def is_previewing(self) -> bool:
        """
        检查是否正在预览
        
        Returns:
            bool: 正在预览返回True，否则返回False
        """
        return self.lRealPlayHandle >= 0
    
    def get_frame_rate(self) -> Optional[float]:
        """
        获取当前视频流的帧率
        
        Returns:
            float: 返回帧率值（帧/秒），失败返回None
        """
        if self.PlayCtrl_Port.value <= -1:
            print("播放库句柄无效，无法获取帧率")
            return None
        
        try:
            # 方法1: 使用PlayM4_GetCurrentFrameRate API获取帧率
            frame_rate = c_float(0.0)
            
            # 检查是否存在GetCurrentFrameRateEx函数（更精确的版本）
            if hasattr(self.Playctrldll, 'PlayM4_GetCurrentFrameRateEx'):
                if self.Playctrldll.PlayM4_GetCurrentFrameRateEx(self.PlayCtrl_Port, ctypes.byref(frame_rate)):
                    return frame_rate.value
            
            # 使用标准PlayM4_GetCurrentFrameRate函数
            if hasattr(self.Playctrldll, 'PlayM4_GetCurrentFrameRate'):
                rate_value = self.Playctrldll.PlayM4_GetCurrentFrameRate(self.PlayCtrl_Port)
                if rate_value > 0:
                    return float(rate_value)
            
            # 方法2: 尝试从帧信息结构体获取
            pFrameInfo = FRAME_INFO()
            if hasattr(self.Playctrldll, 'PlayM4_GetFrameInfo'):
                if self.Playctrldll.PlayM4_GetFrameInfo(self.PlayCtrl_Port, ctypes.byref(pFrameInfo)):
                    return float(pFrameInfo.nFrameRate)
            
            print("无法获取帧率信息")
            return None
            
        except Exception as e:
            print(f"获取帧率异常: {str(e)}")
            return None
    
    def get_actual_frame_rate(self) -> Optional[float]:
        """
        计算实际接收到的帧率（基于滑动时间窗口的回调计数）
        
        Returns:
            float: 返回实际帧率值（帧/秒），失败返回None
        """
        try:
            # 需要至少2个时间戳来计算帧率
            if len(self.frame_times) < 2:
                print("时间戳数据不足，无法计算实际帧率")
                return None
            
            current_time = time.time()
            
            # 清理过期的时间戳（超过5秒的老数据）
            cutoff_time = current_time - 5.0
            while self.frame_times and self.frame_times[0] < cutoff_time:
                self.frame_times.pop(0)
            
            # 再次检查是否有足够的时间戳
            if len(self.frame_times) < 2:
                return None
            
            # 计算时间窗口内的帧率
            frame_count = len(self.frame_times)
            time_span = self.frame_times[-1] - self.frame_times[0]
            
            if time_span > 0:
                frame_rate = frame_count / time_span
                
                # 添加合理性检查：帧率应该在合理范围内（1-100fps）
                if 1.0 <= frame_rate <= 100.0:
                    return frame_rate
                else:
                    print(f"计算得到的帧率超出合理范围: {frame_rate:.2f} fps")
                    return None
            
            return None
            
        except Exception as e:
            print(f"计算实际帧率异常: {str(e)}")
            return None
    
    def get_detailed_frame_info(self) -> Optional[dict]:
        """
        获取详细的帧信息
        
        Returns:
            dict: 包含帧信息的字典，失败返回None
        """
        if self.PlayCtrl_Port.value <= -1:
            print("播放库句柄无效，无法获取帧信息")
            return None
        
        try:
            current_time = time.time()
            latest_frame_time = self.frame_times[-1] if self.frame_times else None
            
            frame_info = {
                'port': self.PlayCtrl_Port.value,
                'frame_rate': self.get_frame_rate(),
                'actual_frame_rate': self.get_actual_frame_rate(),
                'callback_count': self.callback_count,
                'frame_times_count': len(self.frame_times),
                'latest_frame_time': latest_frame_time,
                'time_since_latest_frame': current_time - latest_frame_time if latest_frame_time else None
            }
            
            # 尝试获取更多帧详细信息
            try:
                pWidth = c_int(0)
                pHeight = c_int(0)
                
                if self.Playctrldll.PlayM4_GetPictureSize(self.PlayCtrl_Port, ctypes.byref(pWidth), ctypes.byref(pHeight)):
                    frame_info['width'] = pWidth.value
                    frame_info['height'] = pHeight.value
                    
            except Exception as e:
                pass  # 忽略尺寸获取错误
            
            return frame_info
            
        except Exception as e:
            print(f"获取帧信息异常: {str(e)}")
            return None


# 使用示例
if __name__ == "__main__":
    # 示例用法
    def frame_handler(frame_data):
        """帧数据处理回调函数"""
        print(f"收到帧: 尺寸 {frame_data['width']}x{frame_data['height']}, 类型 {frame_data['type']}")
        # 在这里可以添加自定义的帧处理逻辑
        # 例如：保存图像、进行AI推理等
    
    try:
        # 创建SDK实例
        camera = LinuxHikvisionCamera("./lib/linux")
        
        # 加载库文件
        if not camera.load_libraries():
            print("库文件加载失败")
            exit(1)
        
        # 设置SDK配置
        if not camera.set_sdk_config():
            print("SDK配置失败")
            exit(1)
        
        # 初始化SDK
        if not camera.initialize_sdk():
            print("SDK初始化失败")
            exit(1)
        
        # 登录设备
        if not camera.login("192.168.1.100", 8000, "admin", "password"):
            print("设备登录失败")
            exit(1)
        
        # 开始预览（设置帧回调）
        if camera.start_preview(channel=1, frame_callback=frame_handler):
            print("开始预览，按Ctrl+C停止...")
            
            try:
                # 保持预览运行
                while True:
                    time.sleep(1)
                    
                    # 定期捕获单帧
                    if camera.callback_count % 300 == 0:  # 每5秒（假设30fps）
                        frame = camera.capture_frame()
                        if frame:
                            print(f"捕获单帧: {frame['width']}x{frame['height']}")
                    
            except KeyboardInterrupt:
                print("用户中断")
        
        # 清理资源
        camera.cleanup()
        
    except Exception as e:
        print(f"程序异常: {str(e)}")