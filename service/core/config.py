# -*- coding: utf-8 -*-
"""
配置管理模块
使用Pydantic进行配置验证和环境变量管理
"""

import os
from pathlib import Path
from typing import List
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
    PUBLIC_BASE_URL: str = Field(default="", description="对外访问基础URL,例如 http://192.168.3.159:8000; 为空时由PUBLIC_HOST+PORT推导")
    
    # ==================== CORS配置 ====================
    CORS_ORIGINS: List[str] = Field(default=["*"], description="允许的跨域来源")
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
    VIDEO_RECORD_FPS: float = Field(default=25.0, description="输出/录制视频保存帧率")
    VIDEO_BUFFER_SIZE: int = Field(default=4096, description="视频缓冲区大小")
    DEFAULT_REF_LINE_Y_RATIO: float = Field(default=0.6, description="兼容旧配置; 默认计数线已改为居中竖线")
    DEFAULT_REF_LINE_WIDTH: int = Field(default=1280, description="默认计数线所在检测画面宽度")
    DEFAULT_REF_LINE_HEIGHT: int = Field(default=1280, description="默认计数线所在检测画面高度")
    REF_LINE_INPUT_WIDTH: int = Field(default=2560, description="平台下发参考线所在原始画面宽度")
    REF_LINE_INPUT_HEIGHT: int = Field(default=1440, description="平台下发参考线所在原始画面高度")
    REF_LINE_MAP_TO_INFER: bool = Field(default=True, description="是否将平台原图参考线映射到检测画面")
    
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
    OCR_ENABLED: bool = Field(default=False, description="是否启用遮挡场景OCR时间戳识别")

    # ==================== 异步流水线配置 ====================
    HISTORY_DECODE_WORKERS: int = Field(default=4, description="历史任务解码线程数")
    HISTORY_DECODE_BATCH_SIZE: int = Field(default=1, description="历史任务单次解码/读帧批大小")
    HISTORY_DECODE_QUEUE_MAXSIZE: int = Field(default=8, description="历史任务读帧/解码缓冲队列大小")
    HISTORY_PREPROCESS_QUEUE_MAXSIZE: int = Field(default=8, description="历史任务预处理缓冲队列大小")
    HISTORY_RESULT_QUEUE_MAXSIZE: int = Field(default=16, description="历史任务结果缓冲队列大小")
    HISTORY_WRITER_QUEUE_MAXSIZE: int = Field(default=32, description="历史任务写盘缓冲队列大小")
    HISTORY_PREPROCESS_WORKERS: int = Field(default=4, description="历史任务预处理worker数量")
    HISTORY_PREPROCESS_BATCH_SIZE: int = Field(default=1, description="历史任务预处理批大小")
    HISTORY_INFERENCE_BATCH_SIZE: int = Field(default=8, description="历史任务批量推理批大小")
    HISTORY_PARALLEL_INFER_ENGINES: int = Field(default=4, description="历史任务并行推理引擎数量")
    HISTORY_USE_CROP_ONNX_DETECTOR: bool = Field(default=True, description="历史任务默认使用中心裁剪检测器")
    HISTORY_FORCE_MODEL_SIZE: int = Field(default=1280, description="历史任务强制模型尺寸: 0/640/1280")    
    HISTORY_NEED_VIDEO: bool = Field(default=True, description="历史任务默认是否生成结果视频,false=仅计数不录制")
    HISTORY_FFMPEG_RECORD_WRITER: bool = Field(default=True, description="历史任务使用长驻录制writer")
    HISTORY_RECORD_DRAW_IN_WRITER: bool = Field(default=True, description="历史任务在录制writer线程绘制")
    HISTORY_RECORD_RENDER_WORKERS: int = Field(default=1, description="历史任务录制绘制worker数量")
    HISTORY_RECORD_CODEC: str = Field(default="libx264", description="历史任务录制编码器")
    HISTORY_RECORD_PRESET: str = Field(default="veryfast", description="历史任务录制编码preset")
    HISTORY_RECORD_CRF: int = Field(default=23, description="历史任务录制CRF/CQ")
    HISTORY_PROFILE_LOG_EVERY: int = Field(default=100, description="历史任务性能日志频率")
    HISTORY_EARLY_EOF_WARN_RATIO: float = Field(default=0.98, description="实际帧/预期帧低于此比例视为异常提前结束")
    HISTORY_VIDEO_PROBE_TIMEOUT: int = Field(default=30, description="ffprobe探测超时(秒)")

    # ==================== 并发控制配置 ====================
    MAX_CONCURRENT_STREAMS: int = Field(default=2, description="最大并发视频流数量（共享测试机建议为1）")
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
    WEBSOCKET_MAX_CONNECTION_TIME: int = Field(default=0, description="WebSocket最大连接时长（秒），0表示不限制")
    WEBSOCKET_PING_INTERVAL: int = Field(default=120, description="WebSocket心跳ping间隔（秒），2分钟")
    WEBSOCKET_PING_TIMEOUT: int = Field(default=600, description="WebSocket心跳超时（秒），10分钟")
    REALTIME_RECEIVE_LOG_EVERY_N: int = Field(default=0, description="实时链路接收帧日志频率，0表示关闭")
    REALTIME_SEND_LOG_EVERY_N: int = Field(default=0, description="实时链路发送帧日志频率，0表示关闭")
    REALTIME_PERF_LOG_EVERY_N: int = Field(default=300, description="实时链路性能日志频率，0表示关闭")
    
    # ==================== 实时流水线配置 ====================
    REALTIME_DECODER: str = Field(default="ffmpeg", description="实时解码器: ffmpeg/service")
    REALTIME_DECODE_WIDTH: int = Field(default=1280, description="实时ffmpeg解码输出宽度")
    REALTIME_DECODE_HEIGHT: int = Field(default=1280, description="实时ffmpeg解码输出高度")
    REALTIME_FFMPEG_VF: str = Field(default="crop=min(iw\\,ih):min(iw\\,ih):(iw-min(iw\\,ih))/2:(ih-min(iw\\,ih))/2,scale=1280:1280", description="实时ffmpeg解码滤镜")
    REALTIME_DECODE_TIMEOUT: float = Field(default=0.05, description="实时ffmpeg单帧解码等待秒数")
    REALTIME_DECODE_BATCH_SIZE: int = Field(default=1, description="实时任务单次解码批大小")
    REALTIME_RECV_QUEUE_SIZE: int = Field(default=16, description="实时接收/解码队列大小")
    REALTIME_PREPROCESS_QUEUE_SIZE: int = Field(default=32, description="实时预处理队列大小")
    REALTIME_RESULT_QUEUE_SIZE: int = Field(default=16, description="实时结果队列大小")
    REALTIME_BATCH_SIZE: int = Field(default=8, description="实时推理批大小")
    REALTIME_PREPROCESS_BATCH_SIZE: int = Field(default=1, description="实时预处理批大小")
    REALTIME_PREPROCESS_WORKERS: int = Field(default=1, description="实时预处理worker数量")
    REALTIME_PREPROCESS_EXECUTOR_WORKERS: int = Field(default=1, description="实时预处理线程池大小")
    REALTIME_PARALLEL_INFER_ENGINES: int = Field(default=2, description="实时并行推理引擎数量")
    REALTIME_OUTPUT_MODE: str = Field(default="stats_only", description="实时WebSocket输出模式固定为stats_only; 画面预览走HTTP-FLV")
    REALTIME_LOW_FREQ_INTERVAL: int = Field(default=5, description="兼容旧配置,实时流水线不再通过WebSocket回传JPEG画面")
    REALTIME_JPEG_QUALITY: int = Field(default=70, description="兼容旧配置,实时流水线不再通过WebSocket回传JPEG画面")
    REALTIME_NEED_VIDEO: bool = Field(default=False, description="兼容旧配置,实时流水线不再通过WebSocket回传JPEG画面")
    REALTIME_NEED_RECORD: bool = Field(default=True, description="实时是否本地录制视频(false=不缓存帧/不写盘/不转码)")
    REALTIME_USE_CROP_ONNX_DETECTOR: bool = Field(default=True, description="实时任务默认使用中心裁剪检测器")
    REALTIME_FORCE_MODEL_SIZE: int = Field(default=1280, description="实时任务强制模型尺寸: 0/640/1280")
    REALTIME_FFMPEG_RECORD_WRITER: bool = Field(default=True, description="实时任务使用长驻ffmpeg录制writer")
    REALTIME_RECORD_DRAW_IN_WRITER: bool = Field(default=True, description="实时任务在录制writer线程绘制")
    REALTIME_RECORD_QUEUE_SIZE: int = Field(default=32, description="实时录制队列大小")
    REALTIME_RECORD_CODEC: str = Field(default="libx264", description="实时录制编码器")
    REALTIME_RECORD_PRESET: str = Field(default="veryfast", description="实时录制编码preset")
    REALTIME_RECORD_CRF: int = Field(default=23, description="实时录制CRF/CQ")
    REALTIME_RECORD_STREAM_OUTPUT: str = Field(default="", description="实时录制可选推流地址; 为空时只写本地视频,不推直播流")
    REALTIME_RECORD_STREAM_FORMAT: str = Field(default="flv", description="实时录制推流封装格式")
    REALTIME_RECORD_STREAM_HTTP_PORT: int = Field(default=8080, description="RTMP转HTTP-FLV播放端口,用于自动生成playUrl/flvUrl")
    REALTIME_RECORD_STREAM_PLAY_BASE_URL: str = Field(default="", description="实时播放基础URL,例如 http://192.168.3.159:8080; 非空时由它拼接/live/task.flv")
    REALTIME_RECORD_STREAM_PLAY_URL: str = Field(default="", description="实时录制推流播放地址; 非空时优先作为playUrl/flvUrl回传")
    REALTIME_SAMPLE_WARMUP_FRAMES: int = Field(default=100, description="实时样本预热帧数")
    REALTIME_SAVE_RAW_PACKETS: bool = Field(default=False, description="是否保存实时WebSocket收到的原始二进制包")
    REALTIME_RAW_PACKET_SAMPLE_DIR: str = Field(default="tmp/platform_samples", description="实时原始二进制包保存目录")
    REALTIME_RAW_PACKET_SAMPLE_LIMIT: int = Field(default=0, description="实时原始二进制包最多保存数量,0表示不限制")
    
    # ==================== 回调配置 ====================
    CALLBACK_URL_BETA: str = Field(
        default="http://192.168.2.199/api/iot/iotVisionTask/taskFinishCallback",
        description="Beta环境回调URL"
    )
    CALLBACK_URL_ONLINE: str = Field(
        default="http://192.168.2.191/api/iot/iotVisionTask/taskFinishCallback",
        description="生产环境回调URL"
    )
    VIEW_URL_CALLBACK_URL_BETA: str = Field(
        default="http://192.168.2.199/api/iot/iotVisionTask/taskViewUrlCallback",
        description="Beta环境实时预览地址回调URL"
    )
    VIEW_URL_CALLBACK_URL_ONLINE: str = Field(
        default="http://192.168.2.191/api/iot/iotVisionTask/taskViewUrlCallback",
        description="生产环境实时预览地址回调URL"
    )
    CALLBACK_ENV: str = Field(default="beta", description="回调环境: beta/online")
    VIDEO_BASE_URL: str = Field(default="", description="视频访问基础URL; 为空时由PUBLIC_BASE_URL + /videos推导")
    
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
