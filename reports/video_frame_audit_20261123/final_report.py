from pathlib import Path
import json,csv,subprocess
b=Path('/tmp/video_frame_audit')
subprocess.run(['/root/miniconda3/envs/YOLO/bin/python',str(b/'build_report.py')],check=True)
rows=json.loads((b/'comparison.json').read_text());complete=all(r['source_decoded']!='pending' and r['output_decoded']!='pending' for r in rows)
if not complete:
 print('Waiting for remaining videos; final report not generated.');raise SystemExit(0)
assert len(rows)==13
assert all(r['source_decode_returncode']==0 and r['output_decode_returncode']==0 for r in rows)
pairs=json.loads((b/'metadata.json').read_text());total=sum(p['summary_frames'] for p in pairs)
lines=['# 原始录像与推理结果逐帧对照报告','', '检查范围：`/root/autodl-tmp/number-of-aisle-points/v/{two,four}` 与 `outputs/{two,four}`。共 13 对视频，原始录像合计约 8.9 小时，逐一完整解码原始及结果，共检查 '+str(total*2)+' 帧。','', '## 检查结果','', '| 分组 | 视频编号（文件名中段） | 原始解码帧数 | 结果解码帧数 | 原始最大时间间隔 | 原始/结果解码错误 | 原始/结果最长相同画面（帧） |', '|---|---|---:|---:|---:|---:|---:|']
for r in rows:
 vid=str(int(r['video_id'][6:11]))
 lines.append(f"| {r['group']} | {vid} | {r['source_decoded']:,} | {r['output_decoded']:,} | {r['source_max_pts_gap_ms']:.0f} ms | {r['source_decode_error_lines']} / {r['output_decode_error_lines']} | {r['source_max_identical_run_frames']} / {r['output_max_identical_run_frames']} |")
matching=all(r['source_decoded']==r['output_decoded']==r['source_packets']==r['output_packets']==r['pipeline_decoded']==r['pipeline_infer_completed']==r['pipeline_record_frames'] for r in rows)
lines+=['','帧数及流水线统计全部一致：'+str(matching)+'。','', '## 时间戳与重复画面','', '- 完整扫描视频帧包 PTS/DTS，统计排序后的 PTS 间隔，原始最大间隔 41 ms，结果固定 40 ms；没有超过 60 ms 的缺口，没有重复 PTS 或倒退 DTS。','- 原始实际时间戳平均约 25.033 FPS，结果固定 25 FPS，因此结果时长增加约 2.85–3.79 秒（约 0.134%）。这是时间基准差异，不能算作丢帧；若按播放秒数对齐到视频尾部，会有数秒偏差，应按帧号对齐。','- 全量解码成功，错误日志见同目录 `*_decode.log`。deprecated pixel format 是范围转换提示，不等于帧损坏。','- 重复画面比较使用缩小到 320×180 的灰度图，裁去顶部和底部各 18 像素后计算逐帧 MD5；它不是全分辨率像素一致性验证，也不能检测只冻结局部目标但背景仍变化的情况。','- 自动冻结检测在相同低分辨率区域上使用噪声阈值 0.001、最小时长 0.2 秒，只作低运动候选；静止目标、压缩和叠加框会影响检测，不将候选段直接认定为摄像头掉帧。']
for kind,label in [('source','原始'),('output','结果')]:
 maxrun=max(r[kind+'_max_identical_run_frames'] for r in rows);maxmotion=max(r[kind+'_longest_low_motion_s'] for r in rows);ge1=sum(r[kind+'_low_motion_ge1s'] for r in rows);repeats=sum(r[kind+'_repeat_reduced_frames'] for r in rows)
 lines.append(f'- {label}：相邻相同缩小画面共 {repeats} 对，最长连续相同 {maxrun} 帧；低运动候选（含视频结尾未结束段）最长 {maxmotion:.3f} 秒，≥1 秒候选 {ge1} 段。')
lines+=['', '## 既有断轨点核对','', '| 视频 | 原始帧范围（从 1 开始） | 帧数 | 不同的缩小图像 | 相邻 PTS 间隔 |','|---|---|---:|---:|---|','| 7349 / R1004 附近 | 64065–64090 | 26 | 26 | 39–40 ms |','| 7349 / R1101 附近 | 68050–68085 | 36 | 36 | 39–40 ms |','| 7362 / R284 附近 | 16319–16342 | 24 | 24 | 39–40 ms |','','这些区间未发现录像缺帧或重复画面的证据，raw 轨迹缺失不能当成摄像头掉帧；问题在算法缺少观测，可能来自检测、遮挡或关联失败。','','## 结论与判断边界','','在这批文件中，没有发现严重时间缺口、明显长时间冻结或推理阶段额外丢帧的证据。','文件里连续的时间戳并不能证明摄像头在编码前没有跳采样，录像也无法定位到摄像头、网络或录像机的全部链路；如怀疑目标局部卡住，应结合原画面、摄像头/录像机日志和相应时段进一步确认。','','诊断仅读取原始和结果视频，没有修改推理代码、旧视频或运行服务。详细字段见 `comparison.csv`、`comparison.json`；参数与复现脚本见 `packets.py`、`decode.py`。']
(b/'report.md').write_text('\n'.join(lines)+'\n')
print('Final report generated:',b/'report.md')
