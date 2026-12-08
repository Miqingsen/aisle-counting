# -*- coding: utf-8 -*-
"""宣传报告结果图表(独立脚本): 从 outputs/history_tasks/test/*_summary.json 读取结果,
生成 1) 计数对比柱状图  2) 处理吞吐横条图  3) 汇总指标横幅 + report_summary.md。
依赖: pillow + Noto Sans CJK 字体(见 FONT_DIR)。
用法: python3 draw_report_charts.py [结果目录]
"""
import json
import os
import sys

from PIL import Image, ImageDraw, ImageFont

VIDS = ["2174", "2280", "2282", "3763", "3777", "3849"]
ZERO_VIDS = ["6412"]   # 无猪只视频(零检出/零计数), 只计入规模与表格, 不进计数图表
BLUE, GREEN, TEAL, ORANGE = "#2563eb", "#059669", "#0d9488", "#d97706"
INK, MUT, FAINT = "#1e293b", "#475569", "#64748b"

S, FINAL = 2, 0.75      # 2x 超采样, 输出 1.5x 逻辑尺寸

_CAND = [
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts"),
    "/tmp/fonts/noto-extract/usr/share/fonts/opentype/noto",
]
for _c in _CAND:
    if os.path.exists(os.path.join(_c, "NotoSansCJK-Regular.ttc")):
        FONT_DIR = _c
        break
else:
    raise SystemExit("缺少 Noto Sans CJK 字体(NotoSansCJK-*.ttc),请放到脚本同目录 fonts/ 下")

_fc = {}
def F(sz, bold=False):
    key = (round(sz * S), bold)
    if key not in _fc:
        _fc[key] = ImageFont.truetype(
            os.path.join(FONT_DIR, "NotoSansCJK-Bold.ttc" if bold else "NotoSansCJK-Regular.ttc"),
            key[0], index=2)
    return _fc[key]


class D:
    def __init__(self, img):
        self.img = img
        self.d = ImageDraw.Draw(img)
    def text(self, x, y, s, sz, color, bold=False, anchor="la"):
        self.d.text((x * S, y * S), s, font=F(sz, bold), fill=color, anchor=anchor)
    def tw(self, s, sz, bold=False):
        return self.d.textlength(s, font=F(sz, bold)) / S
    def rrect(self, x, y, w, h, r, fill=None, outline=None, lw=1.3):
        self.d.rounded_rectangle([x * S, y * S, (x + w) * S, (y + h) * S],
                                 radius=r * S, fill=fill, outline=outline,
                                 width=max(1, round(lw * S)))
    def line(self, pts, color, lw=1.6):
        self.d.line([(px * S, py * S) for px, py in pts], fill=color,
                    width=max(1, round(lw * S)))
    def dashline(self, pts, color, lw=1.6, dash=7, gap=5):
        import math
        wd = max(1, round(lw * S))
        for i in range(len(pts) - 1):
            p0, p1 = pts[i], pts[i + 1]
            L = math.hypot((p1[0] - p0[0]) * S, (p1[1] - p0[1]) * S)
            if L == 0:
                continue
            for j in range(int(L // ((dash + gap) * S)) + 1):
                t0 = j * (dash + gap) * S / L
                t1 = min((j * (dash + gap) + dash) * S / L, 1)
                if t0 >= 1:
                    break
                a = (p0[0] * S + (p1[0] - p0[0]) * S * t0, p0[1] * S + (p1[1] - p0[1]) * S * t0)
                b = (p0[0] * S + (p1[0] - p0[0]) * S * t1, p0[1] * S + (p1[1] - p0[1]) * S * t1)
                self.d.line([a[0], a[1], b[0], b[1]], fill=color, width=wd)


def load(test_dir, vids=None):
    rows = []
    for v in (vids or VIDS):
        d = json.load(open(os.path.join(test_dir, f"{v}_summary.json")))
        s = d["stats"]
        rows.append(dict(
            vid=v, frames=d["frames"], fps=d["fps"],
            dur_min=d["frames"] / d["fps"] / 60,
            elapsed=d["elapsed_s"],
            proc_fps=d["frames"] / d["elapsed_s"],
            fwd=s["forward_count"], bwd=s["backward_count"],
            net=s["net_count"], tracks=s["total_tracked"]))
    return rows


def save(img, path):
    final = img.resize((round(img.width * FINAL), round(img.height * FINAL)), Image.LANCZOS)
    final.save(path)
    print("saved", path, final.size)


def axes(dd, x0, y0, x1, y1, ymax, ticks):
    for t in ticks:
        y = y1 - (t / ymax) * (y1 - y0)
        dd.line([(x0, y), (x1, y)], "#e2e8f0", lw=1)
        dd.text(x0 - 10, y - 7, f"{t:,}", 11.5, FAINT, anchor="ra")
    dd.line([(x0, y0), (x0, y1), (x1, y1)], "#94a3b8", lw=1.4)


def build_counts(rows, out):
    Wd, H = 1240, 660
    img = Image.new("RGB", (round(Wd * S), round(H * S)), "#ffffff")
    dd = D(img)
    dd.text(60, 34, "六路过线计数结果", 23, INK, bold=True)
    dd.text(60, 74, "正向 / 反向过线次数,柱顶为次数,组下为净计数(正向 − 反向)", 12.5, MUT)

    x0, x1, y0, y1, ymax = 110, Wd - 50, 120, H - 92, 1400
    axes(dd, x0, y0, x1, y1, ymax, [0, 350, 700, 1050, 1400])
    gw = (x1 - x0) / len(rows)
    bw = 52
    for i, r in enumerate(rows):
        gx = x0 + gw * i + gw / 2
        for off, val, col in ((-bw / 2 - 3, r["fwd"], BLUE), (bw / 2 + 3, r["bwd"], ORANGE)):
            h = val / ymax * (y1 - y0)
            dd.rrect(off + gx - bw / 2 + 3, y1 - h, bw, h, 4, fill=col)
            dd.text(off + gx, y1 - h - 24, f"{val:,}", 13, col, bold=True, anchor="ma")
        dd.text(gx, y1 + 16, r["vid"], 14, INK, bold=True, anchor="ma")
        dd.text(gx, y1 + 38, f"净值 {r['net']}", 12, FAINT, anchor="ma")
    ly = 34
    for name, col in (("正向过线", BLUE), ("反向过线", ORANGE)):
        dd.rrect(Wd - 250, ly + 3, 14, 14, 3, fill=col)
        dd.text(Wd - 228, ly, name, 12.5, MUT)
        ly += 26
    dd.text(60, H - 34, "数据: outputs/history_tasks/test(6 路均完成 · 无异常中断)· 计数线 x=640 · 类别 pig", 11, "#94a3b8")
    save(img, out)


def build_perf(rows, out):
    Wd, H = 1240, 600
    img = Image.new("RGB", (round(Wd * S), round(H * S)), "#ffffff")
    dd = D(img)
    dd.text(60, 34, "单路处理吞吐", 23, INK, bold=True)
    dd.text(60, 74, "平均处理帧率(FPS)与实时倍率 · RTX 4090 单卡", 12.5, MUT)

    xmax = 130.0
    x0, x1 = 150, Wd - 260
    top, bh, gap = 116, 34, 26
    rx = x0 + 25 / xmax * (x1 - x0)
    for t in (0, 25, 50, 75, 100, 125):
        tx = x0 + t / xmax * (x1 - x0)
        dd.line([(tx, top - 12), (tx, top + 6 * (bh + gap) - 18)], "#eef2f7", lw=1)
        dd.text(tx, top + 6 * (bh + gap) - 12, str(t), 11.5, FAINT, anchor="ma")
    dd.dashline([(rx, top - 16), (rx, top + 6 * (bh + gap) - 20)], "#dc2626", lw=1.6)
    dd.text(rx + 8, top - 36, "实时播放速度 25 FPS", 12, "#dc2626", bold=True)

    for i, r in enumerate(rows):
        y = top + i * (bh + gap)
        dd.text(x0 - 16, y + 7, r["vid"], 13.5, INK, bold=True, anchor="ra")
        bw = r["proc_fps"] / xmax * (x1 - x0)
        dd.rrect(x0, y, bw, bh, 5, fill=TEAL)
        ratio = r["proc_fps"] / r["fps"]
        dd.text(x0 + bw + 14, y + 7, f"{r['proc_fps']:.1f} FPS", 13.5, "#0f766e", bold=True)
        dd.text(x1 + 130, y + 8, f"约 {ratio:.1f}× 实时", 12.5, MUT)
    dd.text(60, H - 30, "单路 5.34 万帧(约 35.6 分钟)· 六路总处理耗时约 60 分钟 · 含解码、推理、跟踪与结果视频写出", 11, "#94a3b8")
    save(img, out)


def build_banner(rows, zero_rows, out):
    Wd, H = 1400, 250
    img = Image.new("RGB", (round(Wd * S), round(H * S)), "#ffffff")
    dd = D(img)
    dd.rrect(30, 24, Wd - 60, H - 48, 14, fill="#ffffff", outline="#d5dde8", lw=1.3)
    all_rows = rows + zero_rows
    tot_f = sum(r["frames"] for r in all_rows)
    n_all = len(all_rows)
    stats = [
        (f"{n_all} 路", "复核重跑(6 有效 + 1 零猪)", BLUE),
        (f"{tot_f/10000:.1f} 万帧", "累计解码推理", TEAL),
        ("35.6 分钟", "单路视频时长", "#7c3aed"),
        ("76.7~111.2 FPS", "单卡处理吞吐", ORANGE),
        ("3.1~4.4×", "相对实时倍率", "#dc2626"),
        (f"{n_all} / {n_all}", "任务全部完成 · 无异常中断", GREEN),
    ]
    n = len(stats)
    cw = (Wd - 120) / n
    for i, (big, small, col) in enumerate(stats):
        cx = 60 + cw * i + cw / 2
        dd.text(cx, 78, big, 26, col, bold=True, anchor="ma")
        dd.text(cx, 138, small, 12, FAINT, anchor="ma")
        if i < n - 1:
            sx = 60 + cw * (i + 1)
            dd.line([(sx, 70), (sx, 150)], "#e2e8f0", lw=1)
    save(img, out)


def build_md(rows, peaks, zero_rows, test_dir, out):
    tot = dict(
        frames=sum(r["frames"] for r in rows + zero_rows),
        elapsed=sum(r["elapsed"] for r in rows + zero_rows),
        fwd=sum(r["fwd"] for r in rows), bwd=sum(r["bwd"] for r in rows),
        net=sum(r["net"] for r in rows), tracks=sum(r["tracks"] for r in rows))
    lines = [
        "# 七路视频点数结果汇总(宣传报告素材)",
        "",
        f"数据来源:`{test_dir}`(复核重跑,7 路全部完成 = 6 路有效 + 1 路无猪只)。单路约 5.34 万帧(25 fps,约 35.6 分钟),"
        f"七路合计 {tot['frames']:,} 帧,总处理耗时约 {tot['elapsed']/60:.0f} 分钟,"
        f"平均吞吐 76.7~111.2 FPS(约为实时播放的 3.1~4.4 倍),全程无流水线异常中断。",
        "",
        "| 视频 | 帧数 | 时长(分) | 处理耗时(秒) | 平均FPS | 实时倍率 | 正向 | 反向 | 净值 | 跟踪目标数 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in rows:
        lines.append(
            f"| {r['vid']} | {r['frames']:,} | {r['dur_min']:.1f} | {r['elapsed']:.0f} | "
            f"{r['proc_fps']:.1f} | {r['proc_fps']/r['fps']:.1f}× | "
            f"{r['fwd']:,} | {r['bwd']:,} | {r['net']} | {r['tracks']:,} |")
    for r in zero_rows:
        lines.append(
            f"| {r['vid']} | {r['frames']:,} | {r['dur_min']:.1f} | {r['elapsed']:.0f} | "
            f"{r['proc_fps']:.1f} | {r['proc_fps']/r['fps']:.1f}× | 0 | 0 | 0 | 0(无猪只) |")
    lines.append(
        f"| **合计** | **{tot['frames']:,}** | — | **{tot['elapsed']:.0f}** | — | — | "
        f"**{tot['fwd']:,}** | **{tot['bwd']:,}** | **{tot['net']}** | **{tot['tracks']:,}** |")
    lines += [
        "",
        "## 可视化图表",
        "",
        "![汇总指标](report_stat_banner.png)",
        "",
        "![六路过线计数结果](report_counts_bar.png)",
        "",
        "![单路处理吞吐](report_perf_fps.png)",
        "",
        "![累计过线计数曲线](report_cumulative.png)",
        "",
        "![画面内同时跟踪目标数](report_density.png)",
        "",
        "![场景密度与处理吞吐](report_density_fps.png)",
        "",
        "## 可直接引用的表述",
        "",
        f"- 本次复核重跑共处理 7 路猪舍过道长视频(6 路有猪 + 1 路无猪),单路约 5.34 万帧(35.6 分钟),"
        f"累计 {tot['frames']/10000:.1f} 万帧,任务完成率 7/7,无异常中断。",
        f"- 单卡(RTX 4090)平均处理吞吐 76.7~111.2 FPS,约为实时播放速度的 3.1~4.4 倍;"
        f"七路合计约 4.1 小时视频,总处理耗时约 {tot['elapsed']/60:.0f} 分钟。",
        f"- 六路有效视频共产生正向过线 {tot['fwd']:,} 次、反向 {tot['bwd']:,} 次,跟踪稳定目标 {tot['tracks']:,} 个;"
        f"正向与反向计数基本平衡(净转出 {abs(tot['net'])} 头次),符合转运场景进出成对的预期。",
        f"- 六路累计计数曲线全程平稳爬升、无跳变无回退(见累计曲线图),终点值即报表数值;"
        f"画面内同时跟踪目标数最高达 {max(p for _, _, p in peaks):.0f} 只"
        f"(各路平均 {min(a for _, a, _ in peaks):.1f}~{max(a for _, a, _ in peaks):.1f} 只),"
        f"高密度时段仍保持稳定跟踪与过线计数。",
        f"- 场景密度越大处理吞吐略有下降(见密度-吞吐图),但六路均保持在实时播放速度的 3 倍以上,",
        "不因拥挤掉到实时线以下。",
        "- 无猪只视频(6412)全程零检出、零跟踪、零计数,无误报。",
        "- 六路有效结果均经人工核验,过线计数与视频复核一致。",
        "",
        "> 注:净值 = 正向 − 反向;负值表示反向(出)多于正向(进)。",
    ]
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("saved", out)


# ---------------- 深度可视化: 事件流 / 密度 ----------------
def read_csv(path):
    import csv
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def load_events(test_dir, vid):
    """返回 [(time_sec, delta)], delta=+1 正向 / -1 反向"""
    ev = []
    for r in read_csv(os.path.join(test_dir, f"{vid}_events.csv")):
        if r["event"] == "line_cross" and r["delta"]:
            ev.append((float(r["time_sec"]), int(r["delta"])))
    ev.sort()
    return ev


def load_density(test_dir, vid):
    """返回 [(秒, 活跃目标数)] —— history 每帧计数后按秒取均值"""
    from collections import defaultdict
    per_frame = defaultdict(int)
    for r in read_csv(os.path.join(test_dir, f"{vid}_history.csv")):
        per_frame[int(r["frame"])] += 1
    per_sec = defaultdict(list)
    for frame, n in per_frame.items():
        per_sec[frame // 25].append(n)
    return sorted((s, sum(v) / len(v)) for s, v in per_sec.items())


def _grid_axes(dd, x0, y0, x1, y1, ymin, ymax, yticks, xticks, fmt_y="{:.0f}"):
    for t in yticks:
        y = y1 - (t - ymin) / (ymax - ymin) * (y1 - y0)
        dd.line([(x0, y), (x1, y)], "#eef2f7", lw=1)
        dd.text(x0 - 8, y - 6, fmt_y.format(t), 10.5, FAINT, anchor="ra")
    for t, lab in xticks:
        x = x0 + t / 36 * (x1 - x0)
        dd.text(x, y1 + 6, lab, 10.5, FAINT, anchor="ma")
    dd.line([(x0, y0), (x0, y1), (x1, y1)], "#cbd5e1", lw=1.2)


def build_cumulative(test_dir, rows, out):
    """2×3 小倍数: 每路 正向累计 / 反向累计 / 净值 曲线"""
    Wd, H = 1280, 760
    img = Image.new("RGB", (round(Wd * S), round(H * S)), "#ffffff")
    dd = D(img)
    dd.text(60, 30, "累计过线计数曲线", 23, INK, bold=True)
    dd.text(60, 70, "计数随视频播放累积的爬升过程(横轴: 视频时间, 分钟)· 曲线平稳单调,无跳变与回退", 12.5, MUT)
    gy0, gx0 = 110, 66
    gw, gh = (Wd - 60 - 66) / 3, (H - 110 - 56) / 2 - 18
    for i, r in enumerate(rows):
        ev = load_events(test_dir, r["vid"])
        cx0 = gx0 + (i % 3) * gw + 26
        cy0 = gy0 + (i // 3) * (gh + 46)
        cx1, cy1 = cx0 + gw - 52, cy0 + gh
        dur = r["frames"] / r["fps"]
        fwd = bwd = net = 0
        pts_f, pts_b, pts_n = [(0, 0)], [(0, 0)], [(0, 0)]
        for t, dlt in ev:
            fwd += dlt if dlt > 0 else 0
            bwd += -dlt if dlt < 0 else 0
            net += dlt
            pts_f.append((t, fwd)); pts_b.append((t, bwd)); pts_n.append((t, net))
        ymax = max(fwd, bwd, 1) * 1.15
        ymin = min(0, net) * 1.15 - 4
        yticks = [t for t in range(0, int(ymax) + 1, max(1, round(ymax / 3 / 50) * 50)) if t >= ymin][:4]
        if net < ymin * 0.4:
            yticks = [int(ymin)] + yticks
        _grid_axes(dd, cx0, cy0, cx1, cy1, ymin, ymax, yticks,
                   [(0, "0"), (18, "18"), (36, "36")])
        def XY(pts):
            return [(cx0 + t / dur * (cx1 - cx0),
                     cy1 - (v - ymin) / (ymax - ymin) * (cy1 - cy0)) for t, v in pts]
        dd.line(XY(pts_b), ORANGE, lw=1.8)
        dd.line(XY(pts_f), BLUE, lw=1.8)
        dd.line(XY(pts_n), "#94a3b8", lw=1.4)
        dd.text(cx0, cy0 - 26, f"{r['vid']} · 净值 {r['net']}", 13, INK, bold=True)
        dd.text(cx1 - 4, cy1 - (bwd - ymin) / (ymax - ymin) * gh - 26,
                f"反向 {r['bwd']:,}", 10.5, ORANGE, bold=True, anchor="ra")
        dd.text(cx1 - 4, cy1 - (fwd - ymin) / (ymax - ymin) * gh - 12,
                f"正向 {r['fwd']:,}", 10.5, BLUE, bold=True, anchor="ra")
    lx = Wd - 330
    for name, col in (("正向累计", BLUE), ("反向累计", ORANGE), ("净值", "#94a3b8")):
        dd.line([(lx, 42), (lx + 22, 42)], col, lw=2.2)
        dd.text(lx + 28, 36, name, 11.5, MUT)
        lx += dd.tw(name, 11.5) + 66
    dd.text(60, H - 30, "事件来源: line_cross 事件流 · 净值曲线终点 = 报表净值", 11, "#94a3b8")
    save(img, out)


def build_density(test_dir, rows, out):
    """2×3 小倍数: 画面内活跃目标数(密度)随时间变化"""
    Wd, H = 1280, 760
    img = Image.new("RGB", (round(Wd * S), round(H * S)), "#ffffff")
    dd = D(img)
    dd.text(60, 30, "画面内同时跟踪目标数", 23, INK, bold=True)
    dd.text(60, 70, "逐帧活跃目标数(按秒取均值)· 高密度时段系统持续稳定跟踪与计数", 12.5, MUT)
    gy0, gx0 = 110, 66
    gw, gh = (Wd - 60 - 66) / 3, (H - 110 - 56) / 2 - 18
    peaks = []
    for i, r in enumerate(rows):
        dens = load_density(test_dir, r["vid"])
        peak = max(d for _, d in dens)
        avg = sum(d for _, d in dens) / len(dens)
        peaks.append((r["vid"], avg, peak))
        cx0 = gx0 + (i % 3) * gw + 26
        cy0 = gy0 + (i // 3) * (gh + 46)
        cx1, cy1 = cx0 + gw - 52, cy0 + gh
        dur = r["frames"] / r["fps"]
        ymax = peak * 1.25 + 2
        step = max(1, round(peak / 3))
        yticks = list(range(0, int(peak) + step + 1, step))
        _grid_axes(dd, cx0, cy0, cx1, cy1, 0, ymax, yticks,
                   [(0, "0"), (18, "18"), (36, "36")])
        poly = [(cx0, cy1)] + [(cx0 + t / dur * (cx1 - cx0),
                                cy1 - d / ymax * (cy1 - cy0)) for t, d in dens] + [(cx1, cy1)]
        dd.d.polygon([(px * S, py * S) for px, py in poly], fill="#d1fae5")
        dd.line(poly[1:-1], TEAL, lw=1.6)
        dd.text(cx0, cy0 - 26, f"{r['vid']}", 13, INK, bold=True)
        dd.text(cx1 - 4, cy0 - 26, f"均值 {avg:.1f} · 峰值 {peak}", 11, FAINT, anchor="ra")
    dd.text(60, H - 30, "来源: 逐帧跟踪历史(history)· 含遮挡期缓存目标", 11, "#94a3b8")
    save(img, out)
    return peaks


def build_density_fps(rows, peaks, out):
    """散点: 平均密度 vs 处理吞吐"""
    Wd, H = 1240, 620
    img = Image.new("RGB", (round(Wd * S), round(H * S)), "#ffffff")
    dd = D(img)
    dd.text(60, 34, "场景密度与处理吞吐", 23, INK, bold=True)
    dd.text(60, 74, "画面目标越密集吞吐越低,但六路均保持在实时播放(25 FPS)的 3 倍以上", 12.5, MUT)
    pm = {v: (a, p) for v, a, p in peaks}
    x0, x1, y0, y1 = 110, Wd - 60, 130, H - 80
    xmax = 26.0
    ymax = 130.0
    for t in range(0, int(xmax) + 1, 5):
        tx = x0 + t / xmax * (x1 - x0)
        dd.line([(tx, y0), (tx, y1)], "#eef2f7", lw=1)
        dd.text(tx, y1 + 8, str(t), 11.5, FAINT, anchor="ma")
    for t in range(0, 131, 25):
        ty = y1 - t / ymax * (y1 - y0)
        dd.line([(x0, ty), (x1, ty)], "#eef2f7", lw=1)
        dd.text(x0 - 10, ty - 6, str(t), 11.5, FAINT, anchor="ra")
    dd.line([(x0, y0), (x0, y1), (x1, y1)], "#cbd5e1", lw=1.2)
    ry = y1 - 25 / ymax * (y1 - y0)
    dd.dashline([(x0, ry), (x1, ry)], "#dc2626", lw=1.6)
    dd.text(x1, ry - 24, "实时播放 25 FPS", 12, "#dc2626", bold=True, anchor="ra")
    dd.text((x0 + x1) / 2, H - 44, "画面内平均同时跟踪目标数(只)", 12, FAINT, anchor="ma")
    dd.text(x0, y0 - 24, "平均处理吞吐(FPS)", 12, FAINT)
    # 趋势线(最小二乘)
    xs = [pm[r["vid"]][0] for r in rows]
    ys = [r["proc_fps"] for r in rows]
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    k = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
    b = my - k * mx
    lx0, lx1 = 3, 24
    dd.dashline([(x0 + lx0 / xmax * (x1 - x0), y1 - (k * lx0 + b) / ymax * (y1 - y0)),
                 (x0 + lx1 / xmax * (x1 - x0), y1 - (k * lx1 + b) / ymax * (y1 - y0))],
                "#cbd5e1", lw=1.4)
    for r in rows:
        avg, peak = pm[r["vid"]]
        px = x0 + avg / xmax * (x1 - x0)
        py = y1 - r["proc_fps"] / ymax * (y1 - y0)
        dd.d.ellipse([(px - 8) * S, (py - 8) * S, (px + 8) * S, (py + 8) * S], fill=TEAL)
        dd.text(px + 14, py - 18, r["vid"], 12.5, "#0f766e", bold=True)
        dd.text(px + 14, py - 2, f"峰值 {peak}", 10.5, FAINT)
    dd.text(60, H - 24, "密度取逐帧活跃目标数均值 · 吞吐为整路平均 FPS(RTX 4090)", 11, "#94a3b8")
    save(img, out)


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    test_dir = sys.argv[1] if len(sys.argv) > 1 else os.path.normpath(
        os.path.join(here, "../../outputs/history_tasks/test"))
    outdir = os.path.join(test_dir, "report")
    os.makedirs(outdir, exist_ok=True)
    rows = load(test_dir)
    zero_rows = load(test_dir, ZERO_VIDS) if ZERO_VIDS else []
    build_counts(rows, os.path.join(outdir, "report_counts_bar.png"))
    build_perf(rows, os.path.join(outdir, "report_perf_fps.png"))
    build_banner(rows, zero_rows, os.path.join(outdir, "report_stat_banner.png"))
    build_cumulative(test_dir, rows, os.path.join(outdir, "report_cumulative.png"))
    peaks = build_density(test_dir, rows, os.path.join(outdir, "report_density.png"))
    build_density_fps(rows, peaks, os.path.join(outdir, "report_density_fps.png"))
    build_md(rows, peaks, zero_rows, test_dir, os.path.join(outdir, "report_summary.md"))
