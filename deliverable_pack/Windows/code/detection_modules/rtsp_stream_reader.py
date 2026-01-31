import threading
import queue
import time
from sdk.HikVision import HikVision

class HikVisionStreamWrapper:
    """
    HikVision SDK 视频流包装类，提供多线程帧缓冲队列和自动重连机制。
    将 HikVision 对象的 get_frame() 方法包装成带缓冲的多线程模式。
    适用于AI检测的实时场景。
    """

    def __init__(self, hik_camera : HikVision,
                 queue_size=30,
                 drop_old_frame=True,
                 reconnect_interval=5,
                 max_retries=5,
                 name="HikVisionReader", 
                 channel=1,
                 stream_type=0):
        """
        参数说明：
        hik_camera: HikVision 实例对象
        queue_size: 缓冲队列最大帧数
        drop_old_frame: 若为 True，队列满时丢弃旧帧（保持实时性）；False 则等待（保证不丢帧）
        reconnect_interval: 断开后重连的时间间隔（秒）
        max_retries: 连续重连失败次数上限
        name: 线程名
        """
        self.hik_camera = hik_camera  # 传入的 HikVision 实例
        self.queue_size = queue_size
        self.drop_old_frame = drop_old_frame
        self.reconnect_interval = reconnect_interval
        self.max_retries = max_retries
        self.name = name
        self.is_previewing = False
        self.channel = channel
        self.stream_type = stream_type
        
        self.frame_queue = queue.Queue(maxsize=queue_size)
        self.stop_flag = threading.Event()
        self.thread = threading.Thread(target=self._update, name=name, daemon=True)
        self.lock = threading.Lock()

    def start(self):
        """启动拉流线程，开始预览视频流"""
        print(f"启动 HikVision 读取线程")
        # 确保已经开始预览
        with self.lock:
            if not self.is_previewing:
                # 假设 hik_camera 已经登录，这里直接开始预览
                # 实际使用时，用户需要确保 hik_camera 已登录
                self.is_previewing = self.hik_camera.start_preview(channel=self.channel, stream_type=self.stream_type)
                if not self.is_previewing:
                    print("无法启动 HikVision 预览")
                    return None
                print("HikVision 预览已启动")
        
        self.thread.start()
        return self

    def _connect(self):
        """尝试重新连接 HikVision 预览流"""
        with self.lock:
            if self.is_previewing:
                self.hik_camera.stop_preview()
                self.is_previewing = False
            
            # 尝试重新开始预览
            self.is_previewing = self.hik_camera.start_preview()

        if not self.is_previewing:
            print("无法重新启动 HikVision 预览")
            return False

        print("HikVision 预览已重新连接")
        return True

    def _update(self):
        """后台线程：持续从 HikVision 获取帧并放入队列"""
        retry_count = 0
        while not self.stop_flag.is_set():
            # 若未连接或连接失败，尝试重连
            if not self.is_previewing:
                if retry_count >= self.max_retries:
                    print("达到最大重连次数，停止拉流线程。")
                    break
                print(f"尝试第 {retry_count+1} 次重连...")
                if self._connect():
                    retry_count = 0
                else:
                    retry_count += 1
                    time.sleep(self.reconnect_interval)
                    continue

            # 从 HikVision 获取帧
            frame = self.hik_camera.get_frame()
            if frame is None:
                print("读取帧失败，尝试重连...")
                retry_count += 1
                self._connect()
                time.sleep(self.reconnect_interval)
                continue

            retry_count = 0

            # 放入队列
            if self.drop_old_frame and self.frame_queue.full():
                _ = self.frame_queue.get()  # 丢弃旧帧
            try:
                self.frame_queue.put(frame.copy(), timeout=0.1)  # 复制帧以避免潜在问题
            except queue.Full:
                pass  # 队列满时忽略，等待下一帧

    def read(self, timeout=None):
        """
        从队列中取出一帧。
        timeout: 可选超时时间（秒）。若为 None，则阻塞等待。
        返回 (success, frame)
        """
        try:
            frame = self.frame_queue.get(timeout=timeout)
            return True, frame
        except queue.Empty:
            return False, None

    def get_frame_rate(self):
        """
        获取视频流帧率
        
        Returns:
            float: 视频帧率
        """
        # 尝试从SDK直接获取帧率
        sdk_fps = self.hik_camera.get_frame_rate()
        if sdk_fps > 0:
            print(f"SDK 报告帧率: {sdk_fps}")
            return sdk_fps
        
        # SDK无法获取帧率时，使用备用方案
        print("正在初始化", end="", flush=True)
        
        # 保存原始线程状态
        original_stop_flag = self.stop_flag.is_set()
        
        # 临时暂停更新线程，避免帧被放入队列
        self.stop_flag.set()
        if self.thread.is_alive():
            self.thread.join(timeout=1)
        
        # 统计一段时间内的帧数
        sample_duration = 5  # 采样时间设为5秒
        frame_count = 0
        start_time = time.time()
        
        try:
            # 动态显示进度
            dots = 0
            while time.time() - start_time < sample_duration:
                # 每0.5秒更新一次进度显示
                current_time = time.time()
                if current_time - start_time - dots * 0.5 > 0:
                    print(".", end="", flush=True)
                    dots += 1
                
                # 直接从HikVision获取帧，但不放入队列
                frame = self.hik_camera.get_frame()
                if frame is not None:
                    frame_count += 1
            
            print()  # 完成后换行
            
            # 计算实际帧率
            actual_duration = time.time() - start_time
            actual_fps = frame_count / actual_duration if actual_duration > 0 else 0
            return actual_fps
        
        finally:
            # 恢复原始线程状态
            if not original_stop_flag:
                self.stop_flag.clear()
                # 重新启动更新线程
                self.thread = threading.Thread(target=self._update, name=self.name, daemon=True)
                self.thread.start()

    def stop(self):
        """停止线程并释放资源"""
        print("停止 HikVision 流...")
        self.stop_flag.set()
        if self.thread.is_alive():
            self.thread.join(timeout=2)
        with self.lock:
            if self.is_previewing:
                self.hik_camera.stop_preview()
                self.hik_camera.cleanup()
                self.is_previewing = False
        print("HikVision 流已关闭")

    def __del__(self):
        self.stop()

# 为了兼容性，保留原类名作为别名
RTSPVideoStream = HikVisionStreamWrapper