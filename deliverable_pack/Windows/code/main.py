# -*- coding: utf-8 -*-
import cv2
import time
import os
import sys
import yaml
from datetime import datetime

from sdk import HikVision
from detection_modules.yolo_onnx_detector import YOLOONNXDetector
from detection_modules.bytetrack_advanced import ByteTrackAdvanced
from detection_modules.detection_filter import DetectionFilter
from detection_modules.rtsp_stream_reader import RTSPVideoStream
from detection_modules.csv_logger import CSVLogger
from detection_modules.hikvision_logger import setup_logger, comprehensive_exception_cb
from detection_modules.OCR_detector import OCRTextRecognizer

# ---------------- 工具函数 ----------------
# 调整显示尺寸
def fit_display(frame, max_display_width=1280, max_display_height=720):
    h,w=frame.shape[:2]
    s=min(max_display_width/w if w>max_display_width else 1.0, max_display_height/h if h>max_display_height else 1.0)
    if s<1.0:
        frame=cv2.resize(frame,(int(w*s),int(h*s)))
    return frame,s

def point_side(x1, y1, x2, y2, px, py):
    """判断点(px,py)在直线哪一侧"""
    return (x2 - x1) * (py - y1) - (y2 - y1) * (px - x1)

# ---------------- 主程序 -----------------
def main():
    # 从同级目录加载配置文件 properties.yaml
    cfg_path = os.path.join(os.path.dirname(__file__), "properties.yaml")
    with open(cfg_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    # 从配置读取参数（若缺省则使用合理默认）
    MAX_DISPLAY_WIDTH = cfg.get("display", {}).get("max_width", 1280)
    MAX_DISPLAY_HEIGHT = cfg.get("display", {}).get("max_height", 720)
    text_color = cfg.get("display", {}).get("text_color", [0, 0, 255])

    CONF_THR = cfg.get("detector", {}).get("conf_thr", 0.7)
    MODEL_PATH_640 = cfg["detector"]["model_path_640"]
    MODEL_PATH_1280 = cfg["detector"]["model_path_1280"]
    CLASSES_PATH = cfg["detector"]["classes_path"]

    IOU_WEIGHT = cfg.get("tracker", {}).get("iou_weight", 0.7)
    DIST_WEIGHT = cfg.get("tracker", {}).get("dist_weight", 0.3)
    IOU_ASSIGN_THRESH = cfg.get("tracker", {}).get("iou_assign_thresh", 0.4)
    MAX_MISSING_FRAMES = cfg.get("tracker", {}).get("max_missing_frames", 15)
    SMOOTH_ALPHA = cfg.get("tracker", {}).get("smooth_alpha", 0.8)
    MIN_NEW_TRACK_SCORE = cfg.get("tracker", {}).get("min_new_track_score", 0.6)
    OVERLAP_OBJECTS_UPDATE_THRESHOLD = cfg.get("tracker", {}).get("overlap_objects_update_threshold", 50)

    MIN_CENTER_DIST = cfg.get("filter", {}).get("min_center_dist", 15)
    MAX_AREA_FACTOR = cfg.get("filter", {}).get("max_area_factor", 10.0)
    MAX_ALLOWED_AREA_OVERLAP_CENTER_FACTOR = cfg.get("filter", {}).get("max_allowed_area_overlap_center_factor", 0.99)
    NMS_IOU_THRESH = cfg.get("filter", {}).get("nms_iou_thresh", 0.5) 
    OVERLAP_OBJECTS_FILTER_THRESHOLD = cfg.get("filter", {}).get("overlap_objects_filter_threshold", 25)
    
    REF_POINT_A = tuple(cfg.get("ref_line", {}).get("point_a", (0,0)))
    REF_POINT_B = tuple(cfg.get("ref_line", {}).get("point_b", (0,0)))
    POSITIVE_CROSS_DIR = cfg.get("ref_line", {}).get("positive_cross_direction", None)

    STREAM_READ_TIMEOUT = cfg.get("stream", {}).get("read_timeout", 2.0)

    FOLDER_TO_SAVE_LOGS = cfg.get("logging", {}).get("csv_save_folder", "./logs")
    os.makedirs(FOLDER_TO_SAVE_LOGS, exist_ok=True)
    LOGS_MAX_ROWS_PER_FILE = cfg.get("logging", {}).get("max_rows_per_file", 1000)
    LOGS_SAVE_INTERVAL_FRAMES = cfg.get("logging", {}).get("save_interval_frames", 30)

    # RTSP stream 配置（直接传入 RTSPVideoStream 构造函数）
    rtsp_cfg = cfg.get("rtsp_reader", {})
    # 输出分段配置
    segment_seconds = cfg.get("output", {}).get("segment_seconds", 60)
    output_dir = cfg.get("output", {}).get("output_dir", "./output_segments")
    os.makedirs(output_dir, exist_ok=True)

    # 初始化检测器/跟踪/过滤器
    yolo_detector = YOLOONNXDetector(model_path_640=MODEL_PATH_640, model_path_1280=MODEL_PATH_1280, conf_thr=CONF_THR, class_path=CLASSES_PATH)
    class_names = yolo_detector.load_classes(CLASSES_PATH)
    try:
        pig_class_id = class_names.index("pig")
    except ValueError:
        raise RuntimeError('classes.txt 中未找到 "pig" 类别')

    tracker = ByteTrackAdvanced(IOU_WEIGHT, DIST_WEIGHT, IOU_ASSIGN_THRESH, MAX_MISSING_FRAMES, SMOOTH_ALPHA, MIN_NEW_TRACK_SCORE, OVERLAP_OBJECTS_UPDATE_THRESHOLD)
    detection_filter = DetectionFilter(MIN_CENTER_DIST, MAX_AREA_FACTOR, MAX_ALLOWED_AREA_OVERLAP_CENTER_FACTOR, NMS_IOU_THRESH, OVERLAP_OBJECTS_FILTER_THRESHOLD)
    
    OCR_text_det_model_dir = cfg.get("OCR_detector", {}).get("text_detection_model_dir", "../paddle_digits_recognition_models/PP-OCRv5_server_det")
    OCR_recog_model_dir = cfg.get("OCR_detector", {}).get("text_recognition_model_dir", "../paddle_digits_recognition_models/en_PP-OCRv5_mobile_rec")
    OCR_crop_region = cfg.get("OCR_detector", {}).get("crop_region", (760, 69, 271, 72))
    
    # 将相对路径转换为绝对路径
    OCR_text_det_model_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), OCR_text_det_model_dir))
    OCR_recog_model_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), OCR_recog_model_dir))
    
    ocr_recognizer = OCRTextRecognizer(
        text_detection_model_dir=OCR_text_det_model_dir,
        text_recognition_model_dir=OCR_recog_model_dir
    )

    csv_logger = CSVLogger(output_dir=FOLDER_TO_SAVE_LOGS, max_rows_per_file=LOGS_MAX_ROWS_PER_FILE)

    status_update_interval = cfg.get("logging", {}).get("status_update_interval", 1)

    input_cfg = cfg.get("input", {})
    input_type = input_cfg.get("type", "rtsp").lower()
    is_file_stream = False
    stream = None
    cap = None
    total_frames = -1
    if input_type == "file":
        video_path = input_cfg.get("path")
        if not video_path:
            raise RuntimeError("input.type=file 时必须在 config.input.path 中指定视频文件路径")
        cap = cv2.VideoCapture(video_path)
        total_frames=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if not cap.isOpened():
            raise RuntimeError(f"无法打开视频文件: {video_path}")# 统一接口，read 返回 (ret, frame)
        is_file_stream = True
    elif input_type == "rtsp":
        hikvision_log_file = cfg.get("logging", {}).get("hikvision_log_file", "./hikvision.log")
        hikvision_log_level = cfg.get("logging", {}).get("hikvision_log_level", "INFO")
        setup_logger(hikvision_log_file, hikvision_log_level)
        # RTSP 流：使用 RTSPVideoStream 类
        login_cfg = cfg.get("login", {})
        cam = HikVision()
        cam.set_exception_callback(comprehensive_exception_cb)
        if not cam.login(**login_cfg):
            raise RuntimeError("登录失败")
        stream = RTSPVideoStream(cam, **rtsp_cfg)
        if not stream.start():
            raise RuntimeError("RTSP 流启动失败")
    else:
        print("参数配置出错!请检查输入文件类型填写是否正确!")
        return

    # 用第一帧确定显示缩放及输出视频尺寸
    ok = False 
    first_frame = None 
    if not is_file_stream:
        ok, first_frame = stream.read(timeout=STREAM_READ_TIMEOUT)
    else:
        ok, first_frame = cap.read()

    if not ok or first_frame is None:
        raise RuntimeError("无法从输入流读取到第一帧")
    
    original_height, original_width = first_frame.shape[:2]
    tracker.set_image_size((original_width, original_height))
    yolo_detector.set_img_area((original_height, original_width))

    frame_out, s0 = fit_display(first_frame, MAX_DISPLAY_WIDTH, MAX_DISPLAY_HEIGHT)
    ho, wo = frame_out.shape[:2]

    # 视频写入：按 segment_seconds 生成分段文件，使用 h.264 编码
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    current_writer = None
    processed_frames = 0
    pig_cross_state = {}
    
    if POSITIVE_CROSS_DIR == None:
        positive_direction = 0
    else:
        if POSITIVE_CROSS_DIR not in [1, -1]:
            raise RuntimeError("ref_line.positive_cross_direction 参数配置错误！只能为 '1' 或 '-1'。")
        positive_direction = POSITIVE_CROSS_DIR
    pos_count = 0
    back_count = 0
    line_painted_green_frames = 1

    (ref_x1, ref_y1) = REF_POINT_A
    (ref_x2, ref_y2) = REF_POINT_B
    ref_x1 = int(ref_x1 * s0)
    ref_x2 = int(ref_x2 * s0)
    ref_y1 = int(ref_y1 * s0)
    ref_y2 = int(ref_y2 * s0)

    default_fps = cfg.get("output", {}).get("fps", 25.0)
    if not is_file_stream:
        default_fps = stream.get_frame_rate() or 25.0
        print(f"RTSP 流帧率: {default_fps}")
        cv2.namedWindow("Processed", cv2.WINDOW_NORMAL)
    else:
        default_fps = cap.get(cv2.CAP_PROP_FPS) or 25.0

    single_segment_total_frames = segment_seconds * default_fps
    latest_segment_total_frames = 0
    def red_print(text):
        print(f"\033[31m{text}\033[0m")
    try:

        last_update_time = time.time()
        while True:
            ok = False
            frame = None
            if not is_file_stream:
                ok, frame = stream.read(timeout=STREAM_READ_TIMEOUT)
                if not ok or frame is None:
                    # 没读到帧就短暂休眠，窗口显示最后一帧
                    time.sleep(0.01)
                    if cv2.waitKey(1) & 0xFF == ord('q'):
                        break
                    continue  # 未读到有效帧，继续下一次循环
            else:
                ok, frame = cap.read()
                if not ok or frame is None:
                    # 视频文件读取完毕，退出循环
                    print("\n视频文件读取完毕")
                    break

            # 单帧推理
            is_crowded = yolo_detector.is_using_1280()
            boxes_xyxy, scores, cls_ids, other_boxes_mask = yolo_detector.run_inference(frame)
            detections, xywh_original_dets = detection_filter.filter_boxes_nms(boxes_xyxy, scores, cls_ids)
            tracker.update_raw_detections(xywh_original_dets)
            tracked = tracker.update(detections, other_boxes_mask, processed_frames + 1)
            yolo_detector.update_selected_sess(tracked)
            filtered_result = detection_filter.filter_tracked_and_cleanup(tracked, tracker)
            
            if tracker.get_occlusion_det():
                ocr_text = ocr_recognizer.extract_text_from_region(frame, OCR_crop_region)
                red_print(f"\n Warning: Occlusion detected at {ocr_text}!!!")
            
            canvas, s = fit_display(frame.copy(), MAX_DISPLAY_WIDTH, MAX_DISPLAY_HEIGHT)

            if line_painted_green_frames > 0:
                line_painted_green_frames -= 1

            for tid, trk_box, trk_score, trk_cls_id in filtered_result:
                x1, y1, w, h = trk_box
                x2 = x1 + w
                y2 = y1 + h
                cls_name = class_names[trk_cls_id] if (0 <= trk_cls_id < len(class_names)) else "unknown"
                cx = x1 + w/2
                cy = y1 + h/2
                if trk_cls_id == pig_class_id:
                    cv2.rectangle(canvas, (int(x1*s), int(y1*s)), (int(x2*s), int(y2*s)), (0,255,0), 1)
                    text_x = int(x1 * s + 2)
                    text_y = int(y1 * s + 20)
                    cv2.putText(canvas,
                                f"ID {tid} {cls_name} {trk_score:.2f}",
                                (text_x, text_y),
                                cv2.FONT_HERSHEY_SIMPLEX,
                                0.7,
                                (0, 0, 255),
                                2)
                    prev_side = pig_cross_state.get(tid, None)
                    cur_side = point_side(ref_x1, ref_y1, ref_x2, ref_y2, cx * s, cy * s)
                    if prev_side is None:
                        pig_cross_state[tid] = cur_side
                    else:
                        if prev_side == 0 or cur_side == 0:
                            pig_cross_state[tid] = cur_side
                        elif prev_side * cur_side < 0:
                            direction = 1 if (prev_side > 0 and cur_side < 0) else -1
                            if positive_direction == 0:
                                positive_direction = direction
                            if direction == positive_direction:
                                pos_count += 1
                            else:
                                back_count += 1
                            pig_cross_state[tid] = cur_side
                            line_painted_green_frames = 5

            # 绘制直线与计数
            if line_painted_green_frames == 0:
                cv2.line(canvas, (ref_x1, ref_y1), (ref_x2, ref_y2), (0,0,255), 2)
            else:
                cv2.line(canvas, (ref_x1, ref_y1), (ref_x2, ref_y2), (0,255,0), 2)

            cv2.putText(canvas, f"Forward pass: {pos_count}", (20,40), cv2.FONT_HERSHEY_SIMPLEX, 1.0, text_color, 2)
            cv2.putText(canvas, f"Back Pass: {back_count}", (20,80), cv2.FONT_HERSHEY_SIMPLEX, 1.0, text_color, 2)
            cv2.putText(canvas, f"Crossed pigs: {pos_count - back_count}", (20,120), cv2.FONT_HERSHEY_SIMPLEX, 1.0, text_color, 2)
            cv2.putText(canvas, f"Crowded: {is_crowded}", (20,160), cv2.FONT_HERSHEY_SIMPLEX, 1.0, text_color, 2)

            if (processed_frames % LOGS_SAVE_INTERVAL_FRAMES) == 0:
                csv_logger.log(pos_count, back_count)

            # 显示窗口（如果处理慢，会停在最后处理帧） 只有当传回RTSP流时才使用
            if not is_file_stream:
                cv2.imshow("Processed", canvas)
                if cv2.waitKey(1) & 0xFF == ord('q'):
                    break

            # 初始化 segment writer
            if current_writer is None:
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                out_path = os.path.join(output_dir, f"{timestamp}.mp4")
                current_writer = cv2.VideoWriter(out_path, fourcc, default_fps, (wo, ho))
                latest_segment_total_frames = 0

            # 写入当前帧到文件（保证尺寸与 writer 一致）
            frame_to_write = cv2.resize(canvas, (wo, ho)) if (canvas.shape[1], canvas.shape[0]) != (wo, ho) else canvas
            current_writer.write(frame_to_write)

            processed_frames += 1
            latest_segment_total_frames += 1

            current_time = time.time()
            if (current_time - last_update_time >= status_update_interval) or processed_frames == 1:
                now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                if not is_file_stream:
                    sys.stdout.write(f'\r{now} 已处理帧数: {processed_frames}')
                else:
                    if total_frames > 0:
                        progress = processed_frames / float(total_frames) * 100.0
                        sys.stdout.write(f'\r{now} 已处理帧数: {processed_frames}, 总帧数: {total_frames}, 当前进度: {progress:.2f}%')
                    else:
                        sys.stdout.write(f'\r{now} 已处理帧数: {processed_frames}, 总帧数: {total_frames}, 当前进度: N/A')
                sys.stdout.flush()
                last_update_time = current_time  # 更新最后更新时间

            # 如果达到分段时长，关闭当前 writer 并开启新文件
            if latest_segment_total_frames >= single_segment_total_frames:
                if current_writer is not None:
                    current_writer.release()
                    current_writer = None

    finally:
        # 清理资源
        if current_writer is not None:
            current_writer.release()
        if is_file_stream:
            if cap is not None:
                cap.release()
        else:
            stream.stop()
            cv2.destroyAllWindows()


if __name__=="__main__":
    main()
