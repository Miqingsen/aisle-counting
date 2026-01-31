# sdk/HikVision.py
import os
import sys
import ctypes
import threading
import numpy as np
import cv2
from ctypes import *
from .HCNetSDK import *
from .PlayCtrl import *

class HikVision:
    """海康威视SDK封装类"""
    
    def __init__(self):
        self.sdk = None
        self.play_ctrl = None
        self.play_port = c_long(-1)
        self.user_id = -1
        self.preview_handle = -1
        self.exception_callback_func = None
        self.real_data_callback_func = None
        self.dec_callback_func = None
        self.current_frame = None
        self.frame_ready = False
        self.frame_rate = 0  # 视频帧率
        self._frame_counter = 0  # 帧计数器
        self._counter_lock = threading.Lock()  # 线程锁，保证计数器操作的安全性
        self._frame_available = threading.Condition(self._counter_lock)  # 条件变量，用于帧可用时通知
        self._load_sdk()
        self._init_sdk()
        self._load_playctrl()
    
    def _load_sdk(self):
        """加载SDK动态库"""
        try:
            # 获取当前文件所在目录的父目录（项目根目录）
            current_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            
            # 添加DLL搜索路径
            dll_path = os.path.join(current_dir, 'core')
            if os.path.exists(dll_path):
                os.add_dll_directory(dll_path)
            
            # 加载主DLL
            self.sdk = ctypes.CDLL(os.path.join(dll_path, 'HCNetSDK.dll'))
            print(f"SDK加载成功: {dll_path}")
        except Exception as e:
            print(f"SDK加载失败: {e}")
            raise
    
    def _init_sdk(self):
        """初始化SDK"""
        if self.sdk:
            result = self.sdk.NET_DVR_Init()
            if result:
                print("SDK初始化成功")
            else:
                print("SDK初始化失败")
    
    def _load_playctrl(self):
        """加载PlayCtrl解码库"""
        try:
            current_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            dll_path = os.path.join(current_dir, 'core')
            self.play_ctrl = ctypes.CDLL(os.path.join(dll_path, 'PlayCtrl.dll'))
            
            # 获取播放句柄
            if self.play_ctrl.PlayM4_GetPort(byref(self.play_port)):
                print(f"PlayCtrl加载成功，播放端口: {self.play_port.value}")
            else:
                print("获取播放端口失败")
        except Exception as e:
            print(f"PlayCtrl加载失败: {e}")
    
    def set_exception_callback(self, callback_func):
        """设置异常回调函数"""
        if self.sdk:
            # 创建ctypes回调函数
            self.exception_callback_func = ExceptionCallBack(callback_func)
            self.sdk.NET_DVR_SetExceptionCallBack_V30(
                0, None, self.exception_callback_func, None
            )
            print("异常回调函数设置成功")
    
    def login(self, ip, port, username, password):
        """登录设备"""
        if not self.sdk:
            print("SDK未加载")
            return False
        
        # 准备登录参数
        login_info = NET_DVR_USER_LOGIN_INFO()
        login_info.sDeviceAddress = ip.encode('utf-8')
        login_info.wPort = port
        login_info.sUserName = username.encode('utf-8')
        login_info.sPassword = password.encode('utf-8')
        login_info.bUseAsynLogin = 0  # 同步登录
        
        # 设备信息
        device_info = NET_DVR_DEVICEINFO_V40()
        
        # 登录
        self.user_id = self.sdk.NET_DVR_Login_V40(
            byref(login_info), 
            byref(device_info)
        )
        
        if self.user_id < 0:
            error_code = self.sdk.NET_DVR_GetLastError()
            print(f"登录失败，错误码: {error_code}")
            return False
        else:
            print(f"登录成功，UserID: {self.user_id}")
            return True
    
    def _decode_callback(self, nPort, pBuf, nSize, pFrameInfo, nUser, nReserved2):
        """解码回调函数 - 获取YUV数据并转换为BGR"""
        try:
            frame_info = pFrameInfo.contents
            width = frame_info.nWidth
            height = frame_info.nHeight
            
            # 更新帧率信息
            if hasattr(frame_info, 'nFrameRate') and frame_info.nFrameRate > 0:
                self.frame_rate = frame_info.nFrameRate
            
            if frame_info.nType == 3:  # T_YV12
                # 从指针读取YUV数据
                yuv_data = string_at(pBuf, nSize)
                
                # 转换YV12到BGR
                yuv_array = np.frombuffer(yuv_data, dtype=np.uint8)
                
                # YV12格式: Y平面 + V平面 + U平面
                y_size = width * height
                uv_size = y_size // 4
                
                y = yuv_array[:y_size].reshape((height, width))
                v = yuv_array[y_size:y_size + uv_size].reshape((height // 2, width // 2))
                u = yuv_array[y_size + uv_size:y_size + uv_size * 2].reshape((height // 2, width // 2))
                
                # 上采样U和V
                u = cv2.resize(u, (width, height), interpolation=cv2.INTER_LINEAR)
                v = cv2.resize(v, (width, height), interpolation=cv2.INTER_LINEAR)
                
                # 合并YUV通道
                yuv = np.stack([y, u, v], axis=2)
                
                # 转换为BGR
                bgr = cv2.cvtColor(yuv, cv2.COLOR_YUV2BGR)
                
                self.current_frame = bgr
                self.frame_ready = True
                # 增加帧计数器，记录新解码的帧并通知等待的线程
                with self._frame_available:
                    self._frame_counter += 1
                    self._frame_available.notify_all()  # 通知所有等待的线程
        except Exception as e:
            print(f"解码错误: {e}")
    
    def _real_data_callback(self, lRealHandle, dwDataType, pBuffer, dwBufSize, pUser):
        """实时预览数据回调函数"""
        try:
            if dwDataType == NET_DVR_SYSHEAD:  # 系统头
                # 设置流播放模式
                self.play_ctrl.PlayM4_SetStreamOpenMode(self.play_port, 0)
                
                # 打开码流
                if self.play_ctrl.PlayM4_OpenStream(self.play_port, pBuffer, dwBufSize, 1024 * 1024):
                    print('播放库打开流成功')
                    
                    # 设置解码回调
                    self.dec_callback_func = DECCBFUNWIN(self._decode_callback)
                    self.play_ctrl.PlayM4_SetDecCallBackExMend(self.play_port, self.dec_callback_func, None, 0, None)
                    
                    # 开始播放
                    if self.play_ctrl.PlayM4_Play(self.play_port, None):
                        print('播放库播放成功')
                    else:
                        print('播放库播放失败')
                else:
                    print('播放库打开流失败')
                    
            elif dwDataType == NET_DVR_STREAMDATA:  # 视频流数据
                if self.play_port.value >= 0:
                    self.play_ctrl.PlayM4_InputData(self.play_port, pBuffer, dwBufSize)
        except Exception as e:
            print(f"回调错误: {e}")
        return
    
    def start_preview(self, channel=1, stream_type=0):
        """
        开始预览
        :param channel: 通道号，从1开始
        :param stream_type: 码流类型，0-主码流，1-子码流
        """
        if not self.sdk or self.user_id < 0:
            print("未登录设备")
            return False
        
        # 设置预览参数
        preview_info = NET_DVR_PREVIEWINFO()
        preview_info.lChannel = channel
        preview_info.dwStreamType = stream_type  # 0-主码流，1-子码流
        preview_info.dwLinkMode = 0  # 0-TCP方式，1-UDP方式
        preview_info.hPlayWnd = None  # 不显示窗口
        preview_info.bBlocked = 1  # 阻塞取流
        
        # 创建回调函数
        self.real_data_callback_func = RealDataCallBack(self._real_data_callback)
        
        # 开始预览
        self.preview_handle = self.sdk.NET_DVR_RealPlay_V40(
            self.user_id,
            byref(preview_info),
            self.real_data_callback_func,
            None
        )
        
        if self.preview_handle < 0:
            error_code = self.sdk.NET_DVR_GetLastError()
            print(f"开始预览失败，错误码: {error_code}")
            return False
        else:
            print(f"开始预览成功，预览句柄: {self.preview_handle}")
            return True
    
    def get_frame(self):
        """获取当前视频帧，如果_frame_counter为0则阻塞等待直到有新帧可用"""
        # 等待直到有帧可用
        with self._frame_available:
            while self._frame_counter == 0:
                # 当没有帧时，等待条件变量通知
                self._frame_available.wait()
            
            # 有帧可用时，减少计数器
            self._frame_counter -= 1
        
        # 返回当前帧的副本
        if self.frame_ready and self.current_frame is not None:
            return self.current_frame.copy()
        return None
    
    def get_frame_rate(self):
        """获取视频帧率
        
        Returns:
            float: 视频帧率，如果未获取到则返回0
        """
        return self.frame_rate
    
    def stop_preview(self):
        """停止预览"""
        if self.sdk and self.preview_handle >= 0:
            result = self.sdk.NET_DVR_StopRealPlay(self.preview_handle)
            if result:
                print("停止预览成功")
            else:
                error_code = self.sdk.NET_DVR_GetLastError()
                print(f"停止预览失败，错误码: {error_code}")
            self.preview_handle = -1
        
        # 停止播放库
        if self.play_ctrl and self.play_port.value >= 0:
            self.play_ctrl.PlayM4_Stop(self.play_port)
            self.play_ctrl.PlayM4_CloseStream(self.play_port)
            print("播放库已停止")
    
    def logout(self):
        """登出设备"""
        if self.sdk and self.user_id >= 0:
            self.stop_preview()
            result = self.sdk.NET_DVR_Logout(self.user_id)
            if result:
                print("登出成功")
            else:
                error_code = self.sdk.NET_DVR_GetLastError()
                print(f"登出失败，错误码: {error_code}")
            self.user_id = -1
    
    def cleanup(self):
        """清理SDK资源"""
        if self.sdk:
            self.logout()
            self.sdk.NET_DVR_Cleanup()
            print("SDK资源清理完成")
        
        # 释放播放端口
        if self.play_ctrl and self.play_port.value >= 0:
            self.play_ctrl.PlayM4_FreePort(self.play_port)
            print("播放端口已释放")
    
    def __del__(self):
        """析构函数"""
        self.cleanup()
    
    # ==================== 录像相关功能 ====================
    
    def find_files(self, channel, start_time, end_time, file_type=0xFF):
        """
        查找录像文件
        :param channel: 通道号
        :param start_time: 开始时间 (year, month, day, hour, minute, second)
        :param end_time: 结束时间 (year, month, day, hour, minute, second)
        :param file_type: 文件类型，0xFF表示所有类型
        :return: 文件列表
        """
        if not self.sdk or self.user_id < 0:
            print("未登录设备")
            return []
        
        # 设置查找条件
        find_cond = NET_DVR_FILECOND_V50()
        find_cond.lChannel = channel
        find_cond.dwFileType = file_type
        find_cond.byIsLocked = 0xFF  # 所有文件
        find_cond.byNeedCard = 0
        
        # 设置开始时间
        find_cond.struStartTime.dwYear = start_time[0]
        find_cond.struStartTime.dwMonth = start_time[1]
        find_cond.struStartTime.dwDay = start_time[2]
        find_cond.struStartTime.dwHour = start_time[3]
        find_cond.struStartTime.dwMinute = start_time[4]
        find_cond.struStartTime.dwSecond = start_time[5]
        
        # 设置结束时间
        find_cond.struStopTime.dwYear = end_time[0]
        find_cond.struStopTime.dwMonth = end_time[1]
        find_cond.struStopTime.dwDay = end_time[2]
        find_cond.struStopTime.dwHour = end_time[3]
        find_cond.struStopTime.dwMinute = end_time[4]
        find_cond.struStopTime.dwSecond = end_time[5]
        
        # 设置流ID
        find_cond.struStreamID.dwSize = sizeof(NET_DVR_STREAM_INFO)
        find_cond.struStreamID.dwChannel = channel
        
        # 开始查找
        find_handle = self.sdk.NET_DVR_FindFile_V50(self.user_id, byref(find_cond))
        if find_handle < 0:
            error_code = self.sdk.NET_DVR_GetLastError()
            print(f"查找文件失败，错误码: {error_code}")
            return []
        
        print("正在查找录像文件...")
        files = []
        
        try:
            while True:
                file_data = NET_DVR_FINDDATA_V50()
                result = self.sdk.NET_DVR_FindNextFile_V50(find_handle, byref(file_data))
                
                if result == NET_DVR_ISFINDING:
                    continue
                elif result == NET_DVR_FILE_SUCCESS:
                    # 解析文件信息
                    file_info = {
                        'filename': file_data.sFileName.decode('utf-8'),
                        'start_time': (
                            file_data.struStartTime.dwYear,
                            file_data.struStartTime.dwMonth,
                            file_data.struStartTime.dwDay,
                            file_data.struStartTime.dwHour,
                            file_data.struStartTime.dwMinute,
                            file_data.struStartTime.dwSecond
                        ),
                        'end_time': (
                            file_data.struStopTime.dwYear,
                            file_data.struStopTime.dwMonth,
                            file_data.struStopTime.dwDay,
                            file_data.struStopTime.dwHour,
                            file_data.struStopTime.dwMinute,
                            file_data.struStopTime.dwSecond
                        ),
                        'size': file_data.dwFileSize,
                        'locked': file_data.byLocked
                    }
                    files.append(file_info)
                    print(f"找到文件: {file_info['filename']}")
                elif result == NET_DVR_FILE_NOFIND or result == NET_DVR_NOMOREFILE:
                    break
                else:
                    print(f"查找文件异常，状态码: {result}")
                    break
        finally:
            # 停止查找
            self.sdk.NET_DVR_FindClose_V30(find_handle)
        
        print(f"共找到 {len(files)} 个录像文件")
        return files
    
    def download_file_by_time(self, channel, start_time, end_time, save_path, 
                             progress_callback=None):
        """
        按时间下载录像文件
        :param channel: 通道号
        :param start_time: 开始时间 (year, month, day, hour, minute, second)
        :param end_time: 结束时间 (year, month, day, hour, minute, second)
        :param save_path: 保存路径
        :param progress_callback: 进度回调函数 callback(progress)
        :return: True/False
        """
        if not self.sdk or self.user_id < 0:
            print("未登录设备")
            return False
        
        # 设置下载参数
        download_cond = NET_DVR_PLAYCOND()
        download_cond.dwChannel = channel
        
        # 设置开始时间
        download_cond.struStartTime.dwYear = start_time[0]
        download_cond.struStartTime.dwMonth = start_time[1]
        download_cond.struStartTime.dwDay = start_time[2]
        download_cond.struStartTime.dwHour = start_time[3]
        download_cond.struStartTime.dwMinute = start_time[4]
        download_cond.struStartTime.dwSecond = start_time[5]
        
        # 设置结束时间
        download_cond.struStopTime.dwYear = end_time[0]
        download_cond.struStopTime.dwMonth = end_time[1]
        download_cond.struStopTime.dwDay = end_time[2]
        download_cond.struStopTime.dwHour = end_time[3]
        download_cond.struStopTime.dwMinute = end_time[4]
        download_cond.struStopTime.dwSecond = end_time[5]
        
        # 开始下载
        download_handle = self.sdk.NET_DVR_GetFileByTime_V40(
            self.user_id,
            save_path.encode('gbk'),
            byref(download_cond)
        )
        
        if download_handle < 0:
            error_code = self.sdk.NET_DVR_GetLastError()
            print(f"开始下载失败，错误码: {error_code}")
            return False
        
        # 开始下载控制
        if not self.sdk.NET_DVR_PlayBackControl_V40(
            download_handle, NET_DVR_PLAYSTART, None, 0, None, None
        ):
            error_code = self.sdk.NET_DVR_GetLastError()
            print(f"启动下载失败，错误码: {error_code}")
            self.sdk.NET_DVR_StopGetFile(download_handle)
            return False
        
        print("开始下载录像...")
        
        # 获取下载进度
        import time
        while True:
            progress = self.sdk.NET_DVR_GetDownloadPos(download_handle)
            
            if progress < 0 or progress > 100:
                error_code = self.sdk.NET_DVR_GetLastError()
                print(f"下载失败，错误码: {error_code}")
                self.sdk.NET_DVR_StopGetFile(download_handle)
                return False
            
            if progress_callback:
                progress_callback(progress)
            else:
                print(f"下载进度: {progress}%")
            
            if progress >= 100:
                break
            
            time.sleep(1)
        
        # 停止下载
        if not self.sdk.NET_DVR_StopGetFile(download_handle):
            error_code = self.sdk.NET_DVR_GetLastError()
            print(f"停止下载失败，错误码: {error_code}")
            return False
        
        print("下载完成！")
        return True
    
    def download_file_by_name(self, filename, save_path, progress_callback=None):
        """
        按文件名下载录像
        :param filename: 文件名
        :param save_path: 保存路径
        :param progress_callback: 进度回调函数
        :return: True/False
        """
        if not self.sdk or self.user_id < 0:
            print("未登录设备")
            return False
        
        # 开始下载
        download_handle = self.sdk.NET_DVR_GetFileByName(
            self.user_id,
            filename.encode('utf-8'),
            save_path.encode('gbk')
        )
        
        if download_handle < 0:
            error_code = self.sdk.NET_DVR_GetLastError()
            print(f"开始下载失败，错误码: {error_code}")
            return False
        
        # 开始下载控制
        if not self.sdk.NET_DVR_PlayBackControl_V40(
            download_handle, NET_DVR_PLAYSTART, None, 0, None, None
        ):
            error_code = self.sdk.NET_DVR_GetLastError()
            print(f"启动下载失败，错误码: {error_code}")
            self.sdk.NET_DVR_StopGetFile(download_handle)
            return False
        
        print(f"开始下载文件: {filename}")
        
        # 获取下载进度
        import time
        while True:
            progress = self.sdk.NET_DVR_GetDownloadPos(download_handle)
            
            if progress < 0 or progress > 100:
                error_code = self.sdk.NET_DVR_GetLastError()
                print(f"下载失败，错误码: {error_code}")
                self.sdk.NET_DVR_StopGetFile(download_handle)
                return False
            
            if progress_callback:
                progress_callback(progress)
            else:
                print(f"下载进度: {progress}%")
            
            if progress >= 100:
                break
            
            time.sleep(1)
        
        # 停止下载
        if not self.sdk.NET_DVR_StopGetFile(download_handle):
            error_code = self.sdk.NET_DVR_GetLastError()
            print(f"停止下载失败，错误码: {error_code}")
            return False
        
        print("下载完成！")
        return True
    
    def playback_by_time(self, channel, start_time, end_time, window_handle=None):
        """
        按时间回放录像
        :param channel: 通道号
        :param start_time: 开始时间 (year, month, day, hour, minute, second)
        :param end_time: 结束时间 (year, month, day, hour, minute, second)
        :param window_handle: 窗口句柄，None表示不显示
        :return: 回放句柄，失败返回-1
        """
        if not self.sdk or self.user_id < 0:
            print("未登录设备")
            return -1
        
        # 设置回放参数
        playback_para = NET_DVR_VOD_PARA_V50()
        playback_para.dwSize = sizeof(NET_DVR_VOD_PARA_V50)
        playback_para.struIDInfo.dwSize = sizeof(NET_DVR_STREAM_INFO)
        playback_para.struIDInfo.dwChannel = channel
        playback_para.hWnd = window_handle
        
        # 设置开始时间
        playback_para.struBeginTime.dwYear = start_time[0]
        playback_para.struBeginTime.dwMonth = start_time[1]
        playback_para.struBeginTime.dwDay = start_time[2]
        playback_para.struBeginTime.dwHour = start_time[3]
        playback_para.struBeginTime.dwMinute = start_time[4]
        playback_para.struBeginTime.dwSecond = start_time[5]
        
        # 设置结束时间
        playback_para.struEndTime.dwYear = end_time[0]
        playback_para.struEndTime.dwMonth = end_time[1]
        playback_para.struEndTime.dwDay = end_time[2]
        playback_para.struEndTime.dwHour = end_time[3]
        playback_para.struEndTime.dwMinute = end_time[4]
        playback_para.struEndTime.dwSecond = end_time[5]
        
        # 开始回放
        playback_handle = self.sdk.NET_DVR_PlayBackByTime_V50(
            self.user_id,
            byref(playback_para)
        )
        
        if playback_handle < 0:
            error_code = self.sdk.NET_DVR_GetLastError()
            print(f"开始回放失败，错误码: {error_code}")
            return -1
        
        # 开始播放控制
        if not self.sdk.NET_DVR_PlayBackControl_V40(
            playback_handle, NET_DVR_PLAYSTART, None, 0, None, None
        ):
            error_code = self.sdk.NET_DVR_GetLastError()
            print(f"启动回放失败，错误码: {error_code}")
            self.sdk.NET_DVR_StopPlayBack(playback_handle)
            return -1
        
        print("回放已启动")
        return playback_handle
    
    def stop_playback(self, playback_handle):
        """
        停止回放
        :param playback_handle: 回放句柄
        :return: True/False
        """
        if not self.sdk or playback_handle < 0:
            return False
        
        if self.sdk.NET_DVR_StopPlayBack(playback_handle):
            print("回放已停止")
            return True
        else:
            error_code = self.sdk.NET_DVR_GetLastError()
            print(f"停止回放失败，错误码: {error_code}")
            return False

