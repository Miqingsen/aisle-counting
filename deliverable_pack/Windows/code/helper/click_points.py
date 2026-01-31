#!/usr/bin/env python3
import cv2
import json
import os
import sys

# ========== 全局变量 ==========
points = []
orig_img = None
display_img = None
scale_x = scale_y = 1.0
window_name = "Click points (press ENTER to finish)"
aspect_ratio = None

# ========== 鼠标回调 ==========
def mouse_callback(event, x, y, flags, param):
    global points, scale_x, scale_y, display_img
    if event == cv2.EVENT_LBUTTONDOWN:
        # 将点击点坐标映射回原图坐标
        orig_x = int(x / scale_x)
        orig_y = int(y / scale_y)
        points.append((orig_x, orig_y))
        print(f"点击点: ({orig_x}, {orig_y})")

        # 在当前显示图像上绘制点
        cv2.circle(display_img, (x, y), 4, (0, 0, 255), -1)
        cv2.imshow(window_name, display_img)

# ========== 根据窗口大小更新显示 ==========
def update_display(img):
    global scale_x, scale_y, aspect_ratio, window_name, display_img, points

    rect = cv2.getWindowImageRect(window_name)
    win_x, win_y, win_w, win_h = rect
    if win_w <= 0 or win_h <= 0:
        return

    # 按原始宽高比修正窗口大小
    expected_h = int(win_w / aspect_ratio)
    expected_w = int(win_h * aspect_ratio)

    if abs(expected_h - win_h) < abs(expected_w - win_w):
        win_h = expected_h
    else:
        win_w = expected_w

    win_w = max(100, min(win_w, 2540))
    win_h = max(100, min(win_h, 1280))
    cv2.resizeWindow(window_name, win_w, win_h)

    h, w = img.shape[:2]
    scale = min(win_w / w, win_h / h)
    scale_x = scale_y = scale

    # 缩放图像
    display_img = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)

    # 重新绘制已有的点击点
    for (ox, oy) in points:
        px, py = int(ox * scale_x), int(oy * scale_y)
        cv2.circle(display_img, (px, py), 4, (0, 0, 255), -1)

# ========== 主函数 ==========
def main(image_path):
    global orig_img, aspect_ratio, display_img

    if not os.path.exists(image_path):
        print(f"错误：文件不存在: {image_path}")
        return

    orig_img = cv2.imread(image_path)
    if orig_img is None:
        print("错误：无法读取图像。")
        return

    h, w = orig_img.shape[:2]
    aspect_ratio = w / h

    cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)
    init_w = min(w, 1280)
    init_h = int(init_w / aspect_ratio)
    cv2.resizeWindow(window_name, init_w, init_h)

    cv2.setMouseCallback(window_name, mouse_callback)

    print("🖱️ 请用鼠标点击图像上的点。")
    print("↔️ 调整窗口大小时会自动保持原图比例。")
    print("按 Enter 键结束，Esc 键取消。")

    while True:
        update_display(orig_img)
        cv2.imshow(window_name, display_img)
        key = cv2.waitKey(50) & 0xFF
        if key == 13:  # Enter
            break
        elif key == 27:  # Esc
            print("已取消操作。")
            cv2.destroyAllWindows()
            return

    cv2.destroyAllWindows()

    json_path = os.path.splitext(image_path)[0] + "_points.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump({"points": points}, f, indent=4, ensure_ascii=False)
    print(f"✅ 已保存 {len(points)} 个点到文件：{json_path}")

# ========== 入口 ==========
if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("用法: python click_points.py <image_path>")
    else:
        main(sys.argv[1])
