from typing import Tuple, Optional, List

import math
import numpy as np
import cv2

Point = Tuple[float, float]
BoundingBox = List[float]  # Format: [x, y, w, h]

def iou_tlwh_arr(a, b):
    """计算两个 tlwh 框的 IoU"""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    xx1 = max(ax, bx); yy1 = max(ay, by)
    xx2 = min(ax + aw, bx + bw); yy2 = min(ay + ah, by + bh)
    w = max(0., xx2 - xx1); h = max(0., yy2 - yy1)
    inter = w * h
    union = aw * ah + bw * bh - inter + 1e-6
    return inter / union

def center_dist(a, b):
    ax, ay, aw, ah = a; bx, by, bw, bh = b
    acx, acy = ax + aw/2.0, ay + ah/2.0
    bcx, bcy = bx + bw/2.0, by + bh/2.0
    return np.hypot(acx - bcx, acy - bcy)

def overlap_on_smaller_box(a, b):
    """计算 a 框在 b 框的重叠面积占在较小者中的比例"""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    xx1 = max(ax, bx); yy1 = max(ay, by)
    xx2 = min(ax + aw, bx + bw); yy2 = min(ay + ah, by + bh)
    w = max(0., xx2 - xx1); h = max(0., yy2 - yy1)
    inter = w * h
    smaller_area = min(aw * ah, bw * bh)
    return inter / smaller_area

def near_border(bbox, img_w, img_h, border_thresh=30):
    """至少一条边贴近边界即视为靠边"""
    x1, y1, x2, y2 = bbox
    if x1 < border_thresh: return True
    if y1 < border_thresh: return True
    if (img_w - x2) < border_thresh: return True
    if (img_h - y2) < border_thresh: return True
    return False

def boxes_mask_and_track_overlap(mask: np.ndarray, trk_tlwh):
    """
    mask: 非0即1的np数组，shape为 (h, w)
    trk_tlwh: (x, y, w, h) 轨迹框，可能为float
    返回：bool —— 是否存在重叠
    """
    img_h, img_w = mask.shape
    x, y, w, h = trk_tlwh

    # 转为整数并限制在图像边界内
    x1 = max(0, int(x))
    y1 = max(0, int(y))
    x2 = min(img_w, int(x + w))
    y2 = min(img_h, int(y + h))

    # 如果裁剪后坐标无效（轨迹框完全在图像外）
    if x1 >= x2 or y1 >= y2:
        return False

    # 获取轨迹框区域
    region = mask[y1:y2, x1:x2]

    # 判断该区域是否存在任意非0像素 且不在边界上
    return np.any(region) and (not near_border((x1, y1, x2, y2), img_w, img_h))

def is_point_between_two_parallel_lines(
    line1: Tuple[Point, Point],
    line2: Tuple[Point, Point],
    p: Point,
    eps: float = 1e-6
) -> bool:
    (x1, y1), (x2, y2) = line1
    (x3, y3), (x4, y4) = line2
    px, py = p

    # 1. 方向向量 & 平行性检查
    v1_x, v1_y = x2 - x1, y2 - y1
    v2_x, v2_y = x4 - x3, y4 - y3

    cross = v1_x * v2_y - v1_y * v2_x
    if abs(cross) > eps:
        return False  # 不平行，直接否定

    # 2. 构造 line1 的一般式 Ax + By + C = 0（未归一化即可）
    A = y2 - y1
    B = x1 - x2
    C = x2 * y1 - x1 * y2

    norm = math.hypot(A, B)
    if norm < eps:
        return False

    # 3. 点到 line1 的距离
    dist_p_l1 = abs(A * px + B * py + C) / norm

    # 4. 点到 line2 的距离
    # line2 与 line1 平行，只需代入 line1 的法向量即可
    # 等价于把 line2 上的点代入 line1 的距离公式
    dist_p_l2 = abs(A * px + B * py + (C + A * (x3 - x1) + B * (y3 - y1))) / norm

    # 5. 两条直线之间的距离（取 line2 上任意一点）
    dist_l1_l2 = abs(A * x3 + B * y3 + C) / norm

    # 6. 核心判定：
    # 点在两线之间 ⇔
    # dist(P,L1) + dist(P,L2) ≈ dist(L1,L2)
    return abs((dist_p_l1 + dist_p_l2) - dist_l1_l2) <= eps

def are_boxes_equal(box1: BoundingBox, box2: BoundingBox, eps: float = 1e-6) -> bool:
    """
    判断两个 TLWH 格式的检测框是否近似相等（允许浮点误差）。
    """
    if len(box1) != 4 or len(box2) != 4:
        raise ValueError("Bounding box must have 4 elements [x, y, w, h]")

    x1, y1, w1, h1 = box1
    x2, y2, w2, h2 = box2

    # 检查所有维度是否在容差范围内
    return (abs(x1 - x2) < eps and
            abs(y1 - y2) < eps and
            abs(w1 - w2) < eps and
            abs(h1 - h2) < eps)


def set_difference_tlwh(
    tlwh_list_1: List[BoundingBox],
    tlwh_list_2: List[BoundingBox],
    eps: float = 1e-6
) -> List[BoundingBox]:
    """
    计算集合 tlwh_list_2 - tlwh_list_1。

    参数:
    - tlwh_list_1: 第一个检测框列表 (格式: [[x, y, w, h], ...])
    - tlwh_list_2: 第二个检测框列表 (格式: [[x, y, w, h, score, cls_id], ...])
    - eps: 用于比较浮点数时的容差

    返回:
    - 结果列表，包含 tlwh_list_2 中存在但不在 tlwh_list_1 中的框。
    """

    # 标记 tlwh_list_1 中的框是否已经被匹配
    matched_in_list1 = [False] * len(tlwh_list_1)
    result_list = []

    # 遍历 tlwh_list_2 中的每个框
    for x, y, w, h, score, cls_id in tlwh_list_2:
        box2 = [x,y,w,h]
        found_match_in_list1 = False
        # 尝试在 tlwh_list_1 中找到一个匹配的框
        for i, box1 in enumerate(tlwh_list_1):
            # 如果 box1 已经被匹配过，则跳过
            if matched_in_list1[i]:
                continue

            # 如果 box2 和 box1 是近似相等的
            if are_boxes_equal(box1, box2, eps):
                # 标记 box1 已被匹配
                matched_in_list1[i] = True
                found_match_in_list1 = True
                break  # 找到一个匹配就够了，继续下一个 box2

        # 如果在 tlwh_list_1 中没有找到匹配的框
        if not found_match_in_list1:
            result_list.append([x,y,w,h,score,cls_id])

    return result_list


def line_image_intersections(
    line: Tuple[Point, Point],
    img_size: Tuple[int, int],
    eps: float = 1e-6
) -> Optional[Tuple[Point, Point]]:
    """
    计算由 line 确定的直线与图像边界的两个交点

    参数:
        line: 图像坐标系下的两个点 ((x1, y1), (x2, y2))
        img_size: (W, H)
        eps: 数值容差

    返回:
        (pt_a, pt_b) 两个交点 (x, y)，或 None
    """
    x1, y1 = line[0]
    x2, y2 = line[1]
    W, H = img_size

    dx = x2 - x1
    dy = y2 - y1

    if abs(dx) < eps and abs(dy) < eps:
        return None  # 两点重合，无法确定直线

    intersections: List[Point] = []

    def add_if_valid(t: float):
        x = x1 + t * dx
        y = y1 + t * dy
        if -eps <= x <= W - 1 + eps and -eps <= y <= H - 1 + eps:
            intersections.append((x, y))

    # x = 0
    if abs(dx) > eps:
        t = (0 - x1) / dx
        add_if_valid(t)

        # x = W-1
        t = (W - 1 - x1) / dx
        add_if_valid(t)

    # y = 0
    if abs(dy) > eps:
        t = (0 - y1) / dy
        add_if_valid(t)

        # y = H-1
        t = (H - 1 - y1) / dy
        add_if_valid(t)

    # 去重
    unique = []
    for p in intersections:
        if not any(abs(p[0] - q[0]) < eps and abs(p[1] - q[1]) < eps for q in unique):
            unique.append(p)

    if len(unique) < 2:
        return None

    # 若多于两个（极少数情况），取最远的两个
    if len(unique) > 2:
        max_dist = -1
        a = b = None
        for i in range(len(unique)):
            for j in range(i + 1, len(unique)):
                dx = unique[i][0] - unique[j][0]
                dy = unique[i][1] - unique[j][1]
                d = dx * dx + dy * dy
                if d > max_dist:
                    max_dist = d
                    a, b = unique[i], unique[j]
        return a, b

    return unique[0], unique[1]


def draw_line_on_canvas(
    canvas: np.ndarray,
    line: Tuple[Point, Point],
    color: Tuple[int, int, int] = (0, 0, 255),
    thickness: int = 2
) -> np.ndarray:
    """
    在 canvas 上绘制由两个点确定的直线（贯穿整个图像）

    参数:
        canvas: 已读取的图像 (numpy.ndarray)
        line: ((x1, y1), (x2, y2))
        color: BGR 颜色（默认红色）
        thickness: 线宽

    返回:
        绘制好直线的新图像
    """
    img = canvas.copy()
    h, w = img.shape[:2]
    (x1, y1), (x2, y2) = line

    dx = x2 - x1
    dy = y2 - y1
    eps = 1e-6

    points = []

    # 与 x=0 相交
    if abs(dx) > eps:
        t = (0 - x1) / dx
        y = y1 + t * dy
        if 0 <= y <= h - 1:
            points.append((0, int(round(y))))

        # 与 x=w-1 相交
        t = (w - 1 - x1) / dx
        y = y1 + t * dy
        if 0 <= y <= h - 1:
            points.append((w - 1, int(round(y))))

    # 与 y=0 相交
    if abs(dy) > eps:
        t = (0 - y1) / dy
        x = x1 + t * dx
        if 0 <= x <= w - 1:
            points.append((int(round(x)), 0))

        # 与 y=h-1 相交
        t = (h - 1 - y1) / dy
        x = x1 + t * dx
        if 0 <= x <= w - 1:
            points.append((int(round(x)), h - 1))

    # 去重
    points = list(dict.fromkeys(points))

    if len(points) >= 2:
        cv2.line(img, points[0], points[1], color, thickness)

    return img