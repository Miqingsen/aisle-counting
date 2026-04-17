# -*- coding: utf-8 -*-
"""
配置管理模块
使用Pydantic进行配置验证和环境变量管理
"""

import os
from pathlib import Path
from typing import List, Optional
from pydantic_settings import BaseSettings
from pydantic import Field


class Settings(BaseSettings):
    """应用配置类"""
    
    # ==================== 基础配置 ====================
    APP_NAME: str = "过道点数服务API"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = Field(default=False, description="调试模式")
    
    # ==================== 服务器配置 ====================
    HOST: str = Field(default="0.0.0.0", description="服务器监听地址")
    PORT: int = Field(default=8000, description="服务器端口")
    WORKERS: int = Field(default=1, description="工作进程数")
    PUBLIC_HOST: str = Field(default="192.168.3.159", description="公网访问地址(用于生成URL)")
    
    # ==================== CORS配置 ====================
    CORS_ORIGINS: List[str] = Field(
        default=["*"],
        description="允许的跨域来源"
    )
    CORS_CREDENTIALS: bool = Field(default=True, description="允许携带凭证")
    CORS_METHODS: List[str] = Field(default=["*"], description="允许的HTTP方法")
    CORS_HEADERS: List[str] = Field(default=["*"], description="允许的HTTP头")
    
    # ==================== WebSocket配置 ====================
    WS_HEARTBEAT_INTERVAL: int = Field(default=30, description="心跳间隔(秒)")
    WS_MESSAGE_QUEUE_SIZE: int = Field(default=100, description="消息队列大小")
    WS_MAX_CONNECTIONS: int = Field(default=50, description="最大连接数")
    
    # ==================== 视频处理配置 ====================
    VIDEO_FRAME_QUEUE_SIZE: int = Field(default=300, description="视频帧队列大小")
    VIDEO_MAX_FPS: int = Field(default=30, description="最大处理帧率")
    VIDEO_BUFFER_SIZE: int = Field(default=4096, description="视频缓冲区大小")
    
    # ==================== 检测器配置 ====================
    DETECTOR_CONFIG_PATH: str = Field(
        default="deliverable_pack/Linux/code/properties.yaml",
        description="检测器配置文件路径"
    )
    MODEL_PATH_640: str = Field(
        default="deliverable_pack/Linux/weights/best_640.onnx",
        description="YOLO 640模型路径"
    )
    MODEL_PATH_1280: str = Field(
        default="deliverable_pack/Linux/weights/best_1280.onnx",
        description="YOLO 1280模型路径"
    )
    CLASSES_PATH: str = Field(
        default="deliverable_pack/Linux/code/classes.txt",
        description="类别文件路径"
    )
    
    # ==================== 日志配置 ====================
    LOG_LEVEL: str = Field(default="INFO", description="日志级别")
    LOG_DIR: str = Field(default="service/logs", description="日志目录")
    LOG_FILE_MAX_BYTES: int = Field(default=10485760, description="单个日志文件最大大小(10MB)")
    LOG_FILE_BACKUP_COUNT: int = Field(default=5, description="日志文件备份数量")
    
    # ==================== 输出配置 ====================
    OUTPUT_DIR: str = Field(default="service/output", description="输出目录")
    SNAPSHOT_DIR: str = Field(default="service/snapshots", description="快照目录")
    CSV_LOG_DIR: str = Field(default="service/csv_logs", description="CSV日志目录")
    VIDEO_OUTPUT_DIR: str = Field(default="service/output/videos", description="视频输出目录")
    
    # ==================== 内存优化配置 ====================
    MAX_FRAMES_IN_MEMORY: int = Field(default=300, description="内存中最多保留的帧数（建议共享测试机使用较小值）")
    VIDEO_SEGMENT_DURATION: int = Field(default=600, description="视频分段时长（秒），0表示不分段")
    MAX_MEMORY_MB: int = Field(default=2048, description="最大内存占用（MB）")
    
    # ==================== 新检测器配置(中心裁剪适配) ====================
    USE_CROP_ONNX_DETECTOR: bool = Field(default=False, description="启用中心裁剪检测器(新模型)")
    CROP_MODEL_PATH_640: str = Field(default="/mnt/sdc/deepseek_vllm/算法开发/过道点数/weights/3_26_640.onnx", description="裁剪检测器640模型路径")
    CROP_MODEL_PATH_1280: str = Field(default="/mnt/sdc/deepseek_vllm/算法开发/过道点数/weights/3_26_1280.onnx", description="裁剪检测器1280模型路径")
    WARMUP_ENABLED: bool = Field(default=True, description="检测器初始化后是否做warmup")

    # ==================== 异步流水线配置 ====================
    HISTORY_FRAME_QUEUE_MAXSIZE: int = Field(default=128, description="历史任务读帧缓冲队列大小")
    HISTORY_WRITER_QUEUE_MAXSIZE: int = Field(default=128, description="历史任务写盘缓冲队列大小")
    HISTORY_OUTPUT_WIDTH: int = Field(default=1920, description="历史视频输出宽度(0=保持原始分辨率)")
    HISTORY_OUTPUT_HEIGHT: int = Field(default=1080, description="历史视频输出高度(0=保持原始分辨率)")
    HISTORY_INFERENCE_BATCH_SIZE: int = Field(default=4, description="历史任务批量推理批大小")
    HISTORY_READ_RETRY_TIMES: int = Field(default=5, description="读帧连续失败重试次数,超过判定EOF")
    HISTORY_EARLY_EOF_WARN_RATIO: float = Field(default=0.98, description="实际帧/预期帧低于此比例视为异常提前结束")
    HISTORY_VIDEO_PROBE_TIMEOUT: int = Field(default=30, description="ffprobe探测超时(秒)")

    # ==================== 并发控制配置 ====================
    MAX_CONCURRENT_STREAMS: int = Field(default=1, description="最大并发视频流数量（共享测试机建议为1）")
    MAX_SYSTEM_MEMORY_PERCENT: float = Field(default=60.0, description="系统最大内存使用百分比（超过则拒绝新连接）")
    STREAM_MEMORY_LIMIT_MB: int = Field(default=2048, description="单个流最大内存占用（MB）")
    MEMORY_SAFETY_BUFFER_PERCENT: float = Field(default=20.0, description="内存安全缓冲区（%），为已有流的增长预留空间")
    
    # ==================== 排队配置(仅历史视频) ====================
    MAX_HISTORY_QUEUE_SIZE: int = Field(default=20, description="历史视频队列容量")
    HISTORY_QUEUE_TIMEOUT: int = Field(default=60, description="历史视频排队超时(秒),默认1分钟")
    HISTORY_AVG_PROCESS_TIME: int = Field(default=180, description="历史视频平均处理时间(秒,用于预估等待时间)")

    # ==================== 紧急内存保护配置 ====================
    EMERGENCY_MEMORY_THRESHOLD: float = Field(default=75.0, description="紧急内存阈值（%），超过则立即停止所有处理任务")
    EMERGENCY_CHECK_INTERVAL: int = Field(default=1, description="紧急内存检查间隔（秒）")
    
    # ==================== WebSocket超时配置 ====================
    WEBSOCKET_IDLE_TIMEOUT: int = Field(default=43200, description="WebSocket空闲超时（秒），12小时")
    WEBSOCKET_MAX_CONNECTION_TIME: int = Field(default=43200, description="WebSocket最大连接时长（秒），12小时")
    WEBSOCKET_PING_INTERVAL: int = Field(default=120, description="WebSocket心跳ping间隔（秒），2分钟")
    WEBSOCKET_PING_TIMEOUT: int = Field(default=600, description="WebSocket心跳超时（秒），10分钟")
    REALTIME_RECEIVE_LOG_EVERY_N: int = Field(default=0, description="实时链路接收帧日志频率，0表示关闭")
    REALTIME_SEND_LOG_EVERY_N: int = Field(default=0, description="实时链路发送帧日志频率，0表示关闭")
    REALTIME_PERF_LOG_EVERY_N: int = Field(default=300, description="实时链路性能日志频率，0表示关闭")
    
    # ==================== 实时流水线配置 ====================
    REALTIME_RECV_QUEUE_SIZE: int = Field(default=32, description="实时接收队列大小")
    REALTIME_SEND_QUEUE_SIZE: int = Field(default=16, description="实时发送队列大小")
    REALTIME_BATCH_SIZE: int = Field(default=2, description="实时微批处理批大小")
    REALTIME_BATCH_TIMEOUT_MS: int = Field(default=50, description="微批处理超时(ms),凑不够batch也发车")
    REALTIME_OUTPUT_MODE: str = Field(default="standard", description="输出模式: standard/stats_only/low_freq")
    REALTIME_LOW_FREQ_INTERVAL: int = Field(default=5, description="低频模式每N帧回一帧画面")
    REALTIME_JPEG_QUALITY: int = Field(default=70, description="实时JPEG编码质量(降低可减少encode_ms)")
    REALTIME_NEED_VIDEO: bool = Field(default=True, description="实时是否回传视频帧(false=stats_only极速模式)")
    REALTIME_NEED_RECORD: bool = Field(default=True, description="实时是否本地录制视频(false=不缓存帧/不写盘/不转码)")
    
    # ==================== 回调配置 ====================
    CALLBACK_URL_BETA: str = Field(
        default="http://192.168.2.199/api/iot/iotVisionTask/taskFinishCallback",
        description="Beta环境回调URL"
    )
    CALLBACK_URL_ONLINE: str = Field(
        default="http://192.168.2.191/api/iot/iotVisionTask/taskFinishCallback",
        description="生产环境回调URL"
    )
    CALLBACK_ENV: str = Field(default="beta", description="回调环境: beta/online")
    VIDEO_BASE_URL: str = Field(
        default="http://192.168.3.159:8000/videos",
        description="视频访问基础URL"
    )
    
    # ==================== 路径配置 ====================
    @property
    def BASE_DIR(self) -> Path:
        """项目根目录"""
        return Path(__file__).resolve().parent.parent.parent
    
    @property
    def SERVICE_DIR(self) -> Path:
        """服务目录"""
        return self.BASE_DIR / "service"
    
    @property
    def DELIVERABLE_DIR(self) -> Path:
        """交付包目录"""
        return self.BASE_DIR / "deliverable_pack"
    
    @property
    def CODE_DIR(self) -> Path:
        """代码目录"""
        return self.DELIVERABLE_DIR / "Linux" / "code"
    
    def get_absolute_path(self, relative_path: str) -> Path:
        """获取绝对路径"""
        path = Path(relative_path)
        if path.is_absolute():
            return path
        return self.BASE_DIR / relative_path
    
    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = True


# 创建全局配置实例
settings = Settings()

# 确保必要的目录存在
for directory in [settings.LOG_DIR, settings.OUTPUT_DIR, 
                  settings.SNAPSHOT_DIR, settings.CSV_LOG_DIR]:
    os.makedirs(settings.get_absolute_path(directory), exist_ok=True)
