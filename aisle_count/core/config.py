from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Service
    app_name: str = Field(default="过道点数服务API", alias="APP_NAME")
    app_version: str = Field(default="1.0.0", alias="APP_VERSION")
    debug: bool | str = Field(default=False, alias="DEBUG")
    host: str = Field(default="0.0.0.0", alias="HOST")
    port: int = Field(default=8000, alias="PORT")
    workers: int = Field(default=1, alias="WORKERS")
    public_host: str = Field(default="192.168.3.159", alias="PUBLIC_HOST")
    public_base_url: str = Field(default="", alias="PUBLIC_BASE_URL")

    # CORS
    cors_origins: list[str] = Field(default=["*"], alias="CORS_ORIGINS")
    cors_credentials: bool = Field(default=True, alias="CORS_CREDENTIALS")
    cors_methods: list[str] = Field(default=["*"], alias="CORS_METHODS")
    cors_headers: list[str] = Field(default=["*"], alias="CORS_HEADERS")

    # Logging and outputs
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    log_dir: str = Field(default="outputs/logs", alias="LOG_DIR")
    log_file_max_bytes: int = Field(default=10 * 1024 * 1024, alias="LOG_FILE_MAX_BYTES")
    log_file_backup_count: int = Field(default=5, alias="LOG_FILE_BACKUP_COUNT")
    video_output_dir: str = Field(default="outputs/videos", alias="VIDEO_OUTPUT_DIR")
    history_output_dir: str = Field(default="outputs/history_tasks", alias="HISTORY_OUTPUT_DIR")
    realtime_output_dir: str = Field(default="outputs/realtime_tasks", alias="REALTIME_OUTPUT_DIR")
    video_base_url: str = Field(default="", alias="VIDEO_BASE_URL")
    api_token: str = Field(default="", alias="API_TOKEN")

    # Detection and counting
    detector_config_path: str = Field(default="assets/config/properties.yaml", alias="DETECTOR_CONFIG_PATH")
    classes_path: str = Field(default="assets/config/classes.txt", alias="CLASSES_PATH")
    onnx_model_path_1280: str = Field(default="assets/weights/best_1280_720.onnx", alias="ONNX_MODEL_PATH_1280")
    video_record_fps: float = Field(default=25.0, alias="VIDEO_RECORD_FPS")

    # Tracker thresholds, aligned with the optimized tmp scripts.
    track_low_thresh: float = Field(default=0.1, alias="TRACK_LOW_THRESH")
    track_high_thresh: float = Field(default=0.45, alias="TRACK_HIGH_THRESH")
    new_track_thresh: float = Field(default=0.6, alias="NEW_TRACK_THRESH")

    # History video tasks
    history_need_video: bool = Field(default=True, alias="HISTORY_NEED_VIDEO")
    history_decode_workers: int = Field(default=4, alias="HISTORY_DECODE_WORKERS")
    history_decode_queue_size: int = Field(default=8, alias="HISTORY_DECODE_QUEUE_SIZE")
    history_preprocess_workers: int = Field(default=4, alias="HISTORY_PREPROCESS_WORKERS")
    history_preprocess_queue_size: int = Field(default=8, alias="HISTORY_PREPROCESS_QUEUE_SIZE")
    history_result_queue_size: int = Field(default=16, alias="HISTORY_RESULT_QUEUE_SIZE")
    history_writer_queue_size: int = Field(default=32, alias="HISTORY_WRITER_QUEUE_SIZE")
    history_infer_batch_size: int = Field(default=8, alias="HISTORY_INFER_BATCH_SIZE")
    history_parallel_infer_engines: int = Field(default=4, alias="HISTORY_PARALLEL_INFER_ENGINES")
    history_record_render_workers: int = Field(default=2, alias="HISTORY_RECORD_RENDER_WORKERS")
    max_history_queue_size: int = Field(default=20, alias="MAX_HISTORY_QUEUE_SIZE")
    history_queue_timeout: int = Field(default=60, alias="HISTORY_QUEUE_TIMEOUT")
    history_avg_process_time: int = Field(default=180, alias="HISTORY_AVG_PROCESS_TIME")
    abnormal_frame_max_count: int = Field(default=10, alias="ABNORMAL_FRAME_MAX_COUNT")
    abnormal_frame_interval_seconds: float = Field(default=2.0, alias="ABNORMAL_FRAME_INTERVAL_SECONDS")
    abnormal_frame_jpeg_quality: int = Field(default=85, alias="ABNORMAL_FRAME_JPEG_QUALITY")

    # 实时流任务配置。当前主链路为服务端主动拉取 RTSP，WebSocket 推帧仅作为兼容入口。
    realtime_need_record: bool = Field(default=True, alias="REALTIME_NEED_RECORD")
    realtime_decode_width: int = Field(default=1280, alias="REALTIME_DECODE_WIDTH")
    realtime_decode_height: int = Field(default=720, alias="REALTIME_DECODE_HEIGHT")
    realtime_ffmpeg_vf: str = Field(
        default="scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2",
        alias="REALTIME_FFMPEG_VF",
    )
    realtime_decode_timeout: float = Field(default=0.05, alias="REALTIME_DECODE_TIMEOUT")
    realtime_frame_queue_size: int = Field(default=16, alias="REALTIME_FRAME_QUEUE_SIZE")
    realtime_writer_queue_size: int = Field(default=32, alias="REALTIME_WRITER_QUEUE_SIZE")
    realtime_record_stream_output: str = Field(default="rtmp://192.168.3.159/live/replay", alias="REALTIME_RECORD_STREAM_OUTPUT")
    realtime_record_stream_format: str = Field(default="flv", alias="REALTIME_RECORD_STREAM_FORMAT")
    realtime_record_stream_http_port: int = Field(default=8080, alias="REALTIME_RECORD_STREAM_HTTP_PORT")
    realtime_record_stream_play_base_url: str = Field(default="http://192.168.3.159:8080", alias="REALTIME_RECORD_STREAM_PLAY_BASE_URL")
    realtime_record_stream_play_url: str = Field(default="", alias="REALTIME_RECORD_STREAM_PLAY_URL")
    realtime_record_codec: str = Field(default="libx264", alias="REALTIME_RECORD_CODEC")
    realtime_record_preset: str = Field(default="veryfast", alias="REALTIME_RECORD_PRESET")
    realtime_record_crf: int = Field(default=23, alias="REALTIME_RECORD_CRF")
    realtime_record_only_on_detection: bool = Field(default=False, alias="REALTIME_RECORD_ONLY_ON_DETECTION")
    realtime_record_detection_grace_frames: int = Field(default=75, alias="REALTIME_RECORD_DETECTION_GRACE_FRAMES")
    realtime_perf_log_every_n: int = Field(default=300, alias="REALTIME_PERF_LOG_EVERY_N")

    # Admission control and memory guard
    max_concurrent_streams: int = Field(default=2, alias="MAX_CONCURRENT_STREAMS")
    max_system_memory_percent: float = Field(default=75.0, alias="MAX_SYSTEM_MEMORY_PERCENT")
    stream_memory_limit_mb: int = Field(default=2048, alias="STREAM_MEMORY_LIMIT_MB")
    memory_safety_buffer_percent: float = Field(default=20.0, alias="MEMORY_SAFETY_BUFFER_PERCENT")
    emergency_memory_threshold: float = Field(default=85.0, alias="EMERGENCY_MEMORY_THRESHOLD")
    emergency_check_interval: int = Field(default=1, alias="EMERGENCY_CHECK_INTERVAL")

    # Platform callbacks
    callback_url_beta: str = Field(
        default="http://192.168.2.199/api/iot/iotVisionTask/taskFinishCallback",
        alias="CALLBACK_URL_BETA",
    )
    callback_url_online: str = Field(
        default="http://192.168.2.191/api/iot/iotVisionTask/taskFinishCallback",
        alias="CALLBACK_URL_ONLINE",
    )
    view_url_callback_url_beta: str = Field(
        default="http://192.168.2.199/api/iot/iotVisionTask/taskViewUrlCallback",
        alias="VIEW_URL_CALLBACK_URL_BETA",
    )
    view_url_callback_url_online: str = Field(
        default="http://192.168.2.191/api/iot/iotVisionTask/taskViewUrlCallback",
        alias="VIEW_URL_CALLBACK_URL_ONLINE",
    )
    callback_env: str = Field(default="beta", alias="CALLBACK_ENV")

    @property
    def project_root(self) -> Path:
        return Path(__file__).resolve().parents[2]

    @property
    def base_dir(self) -> Path:
        return self.project_root

    @property
    def service_dir(self) -> Path:
        return self.project_root / "service"

    def path(self, value: str | Path) -> Path:
        path = Path(value)
        return path if path.is_absolute() else self.project_root / path

    def get_absolute_path(self, value: str | Path) -> Path:
        return self.path(value)

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        populate_by_name = True
        case_sensitive = True
        extra = "ignore"


settings = Settings()
