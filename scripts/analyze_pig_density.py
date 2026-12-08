#!/usr/bin/env python3
"""按时间段查找画面中同时可见的猪只数量峰值，不修改过线计数。"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta
import html
import json
import math
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
VIDEO_EXTENSIONS = {'.mp4', '.avi', '.mov', '.mkv', '.m4v', '.ts', '.ps'}


def positive_float(value):
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise argparse.ArgumentTypeError('必须为大于 0 的有限数值')
    return result


def nonnegative_float(value):
    result = float(value)
    if not math.isfinite(result) or result < 0:
        raise argparse.ArgumentTypeError('必须为大于等于 0 的有限数值')
    return result


def positive_int(value):
    result = int(value)
    if result < 1:
        raise argparse.ArgumentTypeError('必须为正整数')
    return result


def clock_label(seconds):
    millis = round(seconds * 1000)
    hours, rest = divmod(millis, 3600000)
    minutes, rest = divmod(rest, 60000)
    seconds, millis = divmod(rest, 1000)
    return f'{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}'


def natural_key(path):
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r'(\d+)', str(path))]


def discover_videos(source, output):
    source, output = source.resolve(), output.resolve()
    if source.is_file():
        if source.suffix.lower() not in VIDEO_EXTENSIONS:
            raise ValueError('输入必须是视频文件或包含视频的目录')
        return [source]
    if not source.is_dir():
        raise ValueError(f'输入路径不存在：{source}')
    videos = sorted((p for p in source.rglob('*') if p.is_file()
                     and p.suffix.lower() in VIDEO_EXTENSIONS
                     and not p.resolve().is_relative_to(output)), key=natural_key)
    if not videos:
        raise ValueError('目录内没有视频；请指定原始视频目录，而不是 events/summary 目录')
    return videos


def aggregate_windows(samples, window_seconds, scanned_end, wall_start=None):
    """左闭右开固定窗口，只统计实际采样；无样本的窗口不推测数量。"""
    groups = {}
    for row in samples:
        index = math.floor(row['time_sec'] / window_seconds)
        groups.setdefault(index, []).append(row)
    windows = []
    for index, group in sorted(groups.items()):
        start, end = index * window_seconds, min((index + 1) * window_seconds, scanned_end)
        peak = max(group, key=lambda r: r['pig_count'])
        windows.append({
            'start_sec': round(start, 6), 'end_sec': round(end, 6),
            'start_time': clock_label(start), 'end_time': clock_label(end),
            'wall_start': (wall_start + timedelta(seconds=start)).isoformat(sep=' ') if wall_start else '',
            'wall_end': (wall_start + timedelta(seconds=end)).isoformat(sep=' ') if wall_start else '',
            'sample_count': len(group),
            'first_sample_sec': group[0]['time_sec'], 'last_sample_sec': group[-1]['time_sec'],
            'mean_pigs': round(sum(r['pig_count'] for r in group) / len(group), 3),
            'max_pigs': peak['pig_count'], 'min_pigs': min(r['pig_count'] for r in group),
            'peak_frame': peak['frame'], 'peak_sec': peak['time_sec'],
        })
    return windows


def write_csv(path, rows, fields):
    with path.open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def analyze_video(video, detector, args, destination, video_key):
    import av
    import cv2
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from aisle_count.pipeline.common import letterbox_frame

    destination.mkdir(parents=True, exist_ok=True)
    sample_fields = ['video', 'frame', 'time_sec', 'video_time', 'wall_time', 'pig_count']
    samples, pending = [], []
    best_count, best_sample = -1, None
    next_sample = args.start_second
    limit = args.start_second + args.duration if args.duration else math.inf
    wall_start = datetime.fromisoformat(args.start_time) if args.start_time else None
    decoded, last_time, scanned_end = 0, -1.0, 0.0
    used_fallback = False

    with av.open(str(video)) as container, (destination / 'samples.csv').open('w', newline='', encoding='utf-8-sig') as sample_file:
        if not container.streams.video:
            raise ValueError(f'没有视频流：{video}')
        stream = container.streams.video[0]
        stream.thread_type = 'AUTO'
        fps = float(stream.average_rate or 25)
        if not math.isfinite(fps) or fps <= 0:
            fps = 25.0
        writer = csv.DictWriter(sample_file, fieldnames=sample_fields)
        writer.writeheader()
        first_pts = None

        def flush():
            nonlocal best_count, best_sample
            if not pending:
                return
            frames = [item[1] for item in pending]
            detector.set_img_area(frames[0].shape[:2])
            results, _ = detector.run_inference_batch(frames, use_1280=True)
            if len(results) != len(pending):
                raise RuntimeError('模型返回数量与采样帧数量不一致')
            for (row, frame), result in zip(pending, results):
                boxes, scores, _, _ = result
                row['pig_count'] = len(boxes)
                samples.append(row)
                writer.writerow(row)
                if len(samples) % 60 == 0:
                    print(f'  {video.name}: {row["video_time"]}，已采样 {len(samples)} 帧，当前 {len(boxes)} 只', flush=True)
                if len(boxes) > best_count:
                    best_count, best_sample = len(boxes), dict(row)
                    image = frame.copy()
                    for box, score in zip(boxes, scores):
                        x1, y1, x2, y2 = (int(v) for v in box)
                        cv2.rectangle(image, (x1, y1), (x2, y2), (0, 230, 0), 2)
                        cv2.putText(image, f'{float(score):.2f}', (x1, max(14, y1-4)), cv2.FONT_HERSHEY_SIMPLEX, .45, (0, 230, 0), 1)
                    cv2.putText(image, f'Pigs: {best_count}  Frame: {row["frame"]}  Time: {row["video_time"]}', (12, 26), cv2.FONT_HERSHEY_SIMPLEX, .65, (0, 255, 255), 2)
                    if not cv2.imwrite(str(destination / 'peak.jpg'), image):
                        raise OSError('峰值截图写入失败')
            sample_file.flush()
            pending.clear()

        for frame in container.decode(stream):
            decoded += 1
            pts_time = float(frame.time) if frame.time is not None else None
            if first_pts is None and pts_time is not None:
                first_pts = pts_time - (decoded - 1) / fps
            current = pts_time - first_pts if pts_time is not None else (decoded - 1) / fps
            if pts_time is None:
                used_fallback = True
            if current <= last_time:
                current = last_time + 1 / fps
                used_fallback = True
            last_time = current
            if current >= limit - 1e-7:
                scanned_end = min(current, limit)
                break
            scanned_end = current + 1 / fps
            if current + 1e-7 < next_sample:
                continue
            row = {'video': video_key, 'frame': decoded, 'time_sec': round(current, 6),
                   'video_time': clock_label(current),
                   'wall_time': (wall_start + timedelta(seconds=current)).isoformat(sep=' ') if wall_start else ''}
            pending.append((row, letterbox_frame(frame.to_ndarray(format='bgr24'), 1280, 736)))
            next_sample = args.start_second + (math.floor((current - args.start_second) / args.sample_seconds + 1e-7) + 1) * args.sample_seconds
            if len(pending) >= args.batch_size:
                flush()
        flush()
    if not samples:
        raise ValueError(f'{video.name} 在指定范围内没有可采样的视频帧')
    windows = aggregate_windows(samples, args.window_seconds, scanned_end, wall_start)
    for window in windows:
        window['video'] = video_key
        window['partial_window'] = (window['start_sec'] < args.start_second or window['start_sec'] + args.window_seconds > scanned_end + 1e-6)
    write_csv(destination / 'windows.csv', windows, list(windows[0]))
    return {'video': str(video), 'key': video_key, 'fps': fps, 'sample_count': len(samples),
            'analyzed_start_sec': args.start_second, 'analyzed_end_sec': round(scanned_end, 6),
            'timestamp_fallback_used': used_fallback, 'peak': best_sample,
            'peak_image': f'{destination.name}/peak.jpg', 'windows': windows}


REPORT = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>猪只画面数量分析</title>
<style>body{font:16px system-ui,sans-serif;max-width:1200px;margin:32px auto;padding:0 20px;color:#182b40;background:#f6f8fb}section{background:white;padding:20px;margin:20px 0;border-radius:12px}table{border-collapse:collapse;width:100%;font-size:14px}th,td{padding:9px;border-bottom:1px solid #ddd;text-align:left}select{padding:8px;max-width:100%}svg{width:100%;height:auto}img{max-width:100%}a{color:#1562b0}.muted{color:#556778}</style>
<h1>画面中同时可见的猪只数量</h1><p class="muted">每 __SAMPLE__ 秒采样一次，每 __WINDOW__ 秒汇总。平均数用于比较持续密集的时段，最高数用于查找瞬时峰值。数量是模型检测估计，未按过线或净计数统计。</p>
<section><h2>平均数量最多的时段</h2>__TABLE__<p>时间区间为左闭右开；部分窗口会单独标记，样本数少的窗口需结合截图核对。</p></section>
<section><label>查看视频：<select id="video"></select></label><p id="info"></p><svg id="chart" viewBox="0 0 1100 320" role="img" aria-label="每个时间窗口的平均数量与最高数量"></svg><p>蓝线：平均数量；橙线：最高数量。将鼠标移到曲线上可查看窗口数据。</p><p id="peak"></p><img id="image" alt="该视频采样峰值的检测截图"></section>
<script type="application/json" id="data">__DATA__</script><script>
const data=JSON.parse(document.getElementById('data').textContent),select=document.getElementById('video');
for(let i=0;i<data.videos.length;i++){const o=document.createElement('option');o.value=i;o.textContent=data.videos[i].key;select.append(o)}
function node(tag,attrs,text){const n=document.createElementNS('http://www.w3.org/2000/svg',tag);for(const [k,v]of Object.entries(attrs))n.setAttribute(k,v);if(text!==undefined)n.textContent=text;return n}
function draw(){const v=data.videos[select.value],w=v.windows,svg=document.getElementById('chart');svg.replaceChildren();
document.getElementById('info').textContent='采样帧数：'+v.sample_count+'；以下时间均相对该视频开头。';
const max=Math.max(1,...w.map(r=>r.max_pigs)),t0=w[0].start_sec,t1=w[w.length-1].end_sec,xx=t=>65+(t-t0)/Math.max(1,t1-t0)*1000,yy=n=>265-n/max*225;
for(let i=0;i<=5;i++){const y=yy(max*i/5);svg.append(node('line',{x1:65,x2:1065,y1:y,y2:y,stroke:'#e1e6ed'}),node('text',{x:6,y:y+5,'font-size':13},(max*i/5).toFixed(1)))}
for(let i=0;i<=4;i++){const t=t0+(t1-t0)*i/4;svg.append(node('text',{x:xx(t),y:296,'text-anchor':'middle','font-size':13},(t/60).toFixed(1)+' min'))}
for(const [key,color] of [['mean_pigs','#1763bf'],['max_pigs','#c65c10']]){svg.append(node('polyline',{points:w.map(r=>xx((r.start_sec+r.end_sec)/2)+','+yy(r[key])).join(' '),fill:'none',stroke:color,'stroke-width':2}));for(const r of w){const c=node('circle',{cx:xx((r.start_sec+r.end_sec)/2),cy:yy(r[key]),r:4,fill:color});c.append(node('title',{},r.start_time+'–'+r.end_time+' 平均 '+r.mean_pigs+' / 最高 '+r.max_pigs+'，样本 '+r.sample_count));svg.append(c)}}
document.getElementById('peak').textContent='该视频采样峰值：'+v.peak.pig_count+' 只；第 '+v.peak.frame+' 帧，'+v.peak.video_time+(v.peak.wall_time?'（'+v.peak.wall_time+'）':'');document.getElementById('image').src=v.peak_image;}
select.addEventListener('change',draw);draw();</script></html>'''


def write_report(output, summary):
    fields = ['video', 'start_time', 'end_time', 'mean_pigs', 'max_pigs', 'sample_count', 'partial_window']
    labels = ['视频', '开始', '结束', '平均数量', '最高数量', '样本数', '部分窗口']
    table = '<table><thead><tr>' + ''.join(f'<th>{x}</th>' for x in labels) + '</tr></thead><tbody>'
    for row in summary['top_windows']:
        table += '<tr>' + ''.join('<td>'+html.escape(str(row[k]))+'</td>' for k in fields) + '</tr>'
    table += '</tbody></table>'
    payload = json.dumps(summary, ensure_ascii=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    page = REPORT.replace('__SAMPLE__', str(summary['sample_seconds'])).replace('__WINDOW__', str(summary['window_seconds'])).replace('__TABLE__', table).replace('__DATA__', payload)
    (output / 'report.html').write_text(page, encoding='utf-8')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    parser.add_argument('--source', type=Path, required=True, help='原始视频或视频目录，支持 mp4/ts/ps 等')
    parser.add_argument('--output-dir', type=Path, required=True, help='新的分析结果目录（必须为空）')
    parser.add_argument('--sample-seconds', type=positive_float, default=1, help='采样间隔，越小越不容易漏掉短暂峰值')
    parser.add_argument('--window-seconds', type=positive_float, default=60, help='固定统计窗口长度')
    parser.add_argument('--confidence', type=positive_float, default=0.6, help='猪只检测置信度阈值，范围 [0.2, 1]')
    parser.add_argument('--batch-size', type=positive_int, default=4)
    parser.add_argument('--top', type=positive_int, default=10, help='列出平均数量最高的前 N 个窗口')
    parser.add_argument('--start-second', type=nonnegative_float, default=0, help='每个视频从第几秒开始分析，帧号仍从原视频开头计算')
    parser.add_argument('--duration', type=nonnegative_float, default=0, help='每个视频最多分析多少秒；0 表示到结束')
    parser.add_argument('--start-time', help='单视频起始的真实时间，例如 2026-11-03T09:00:00；批量时不推测分段时间')
    parser.add_argument('--device', choices=['auto','cpu','cuda'], default='auto')
    parser.add_argument('--config', type=Path, default=ROOT/'assets/config/properties.yaml')
    args = parser.parse_args(argv)
    try:
        if not 0.2 <= args.confidence <= 1:
            raise ValueError('--confidence 必须在 [0.2, 1] 内，与当前检测器的最低后处理阈值一致')
        if args.sample_seconds > args.window_seconds:
            raise ValueError('--sample-seconds 不能大于 --window-seconds，避免窗口没有样本')
        videos = discover_videos(args.source, args.output_dir)
        if args.start_time:
            datetime.fromisoformat(args.start_time)
            if len(videos) != 1:
                raise ValueError('--start-time 仅适用于单个视频；批量视频分别使用片内时间')
        if args.output_dir.exists() and any(args.output_dir.iterdir()):
            raise ValueError('输出目录不为空，请换一个新目录，避免覆盖已有结果')
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        import yaml
        import onnxruntime as ort
        from aisle_count.algorithm.detection.yolo_onnx_letterbox_detector import YoloOnnxLetterboxDetector
        config = yaml.safe_load(args.config.read_text(encoding='utf-8')) or {}
        dc = config.get('detector', {})
        available = ort.get_available_providers()
        if args.device == 'cuda' and 'CUDAExecutionProvider' not in available:
            raise ValueError('当前环境没有 CUDAExecutionProvider，可使用 --device cpu')
        providers = ['CPUExecutionProvider'] if args.device == 'cpu' else (['CUDAExecutionProvider','CPUExecutionProvider'] if 'CUDAExecutionProvider' in available else ['CPUExecutionProvider'])
        def project_path(value):
            p = Path(value)
            return str(p if p.is_absolute() else ROOT/p)
        model = project_path(dc.get('model_path_1280', 'assets/weights/best.onnx'))
        detector = YoloOnnxLetterboxDetector(model, model, conf_thr=args.confidence,
                    providers=providers, class_path=project_path(dc.get('classes_path', 'assets/config/classes.txt')),
                    force_model_size=1280, nms_iou_thresh=float(dc.get('nms_iou_thresh', .5)))
        active = detector.sess_1280.get_providers()
        if args.device == 'cuda' and 'CUDAExecutionProvider' not in active:
            raise RuntimeError('CUDA 加载失败；请检查运行环境或改为 --device cpu')
        print('实际推理设备：'+', '.join(active), flush=True)
        args.output_dir.mkdir(parents=True, exist_ok=True)
        results = []
        for index, video in enumerate(videos, 1):
            print(f'[{index}/{len(videos)}] {video}', flush=True)
            key = video.name if args.source.is_file() else str(video.relative_to(args.source.resolve()))
            results.append(analyze_video(video, detector, args, args.output_dir/f'{index:03d}_{video.stem}', key))
        windows = [w for v in results for w in v['windows']]
        ranked = sorted(windows, key=lambda w: (-w['mean_pigs'], -w['max_pigs'], w['video'], w['start_sec']))
        summary = {'metric': 'simultaneously_visible_pig_detections', 'sample_seconds': args.sample_seconds,
                   'window_seconds': args.window_seconds, 'confidence': args.confidence,
                   'providers': active, 'top_windows': ranked[:args.top], 'videos': results,
                   'note': '数量为采样帧的模型检测估计；均值是采样均值。采样间隔内的峰值可能遗漏；跨视频不做时间拼接，窗口不重复累计猪只。'}
        (args.output_dir/'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
        write_csv(args.output_dir/'windows.csv', windows, list(windows[0]))
        write_report(args.output_dir, summary)
        print('\n平均数量最多的时段：')
        for w in ranked[:args.top]:
            print(f'{w["video"]}  {w["start_time"]}–{w["end_time"]}  平均 {w["mean_pigs"]} 只，最高 {w["max_pigs"]} 只，样本 {w["sample_count"]}'+('（部分窗口）' if w['partial_window'] else ''))
        peak = max(results, key=lambda v:v['peak']['pig_count'])
        print(f'\n采样单帧峰值：{peak["key"]}，第 {peak["peak"]["frame"]} 帧，{peak["peak"]["video_time"]}，{peak["peak"]["pig_count"]} 只')
        print(f'报告：{(args.output_dir/"report.html").resolve()}')
    except (ValueError, OSError, RuntimeError) as exc:
        parser.exit(1, f'分析失败：{exc}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
