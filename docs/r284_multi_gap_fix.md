# 7362 R284 多次缺帧漏计修复

## 原因

R284 是沿上侧墙面从右向左通过的同一条 raw 轨迹，共 51 条观测，最长连续段 28 帧，未达到常规升级要求的 30 帧。
16291–16318 连续可靠移动 401.51 像素，已经满足快速目标的 10 条观测 / 360 像素要求。
16319 缺帧截断了紧邻过线前的连续段；16323–16330 缺失 8 帧，超过稀疏规则 5 帧上限。
16331 在计数线左侧重现，16332–16336 又缺失 5 帧，导致旧短时缺帧规则无法连续确认。
所以该 raw 未升级为 SID、没有记录本次右向左 +1。导出轨迹不能区分底层漏检与关联失败。

## 修复与保护

新增 `_multi_gap_crossing_history`：仅限同一 raw ID，保留经过速度、框面积及宽高、纵向位置检查的可靠历史后缀。
仅在跨计数线的缺口使用 `fast_track_max_missing_frames`（默认 25），且跨线前必须已有连续可靠片段达到快速目标的帧数和位移要求。
其他缺口继续限制为 `sparse_track_max_missing_frames`（默认 5），要求覆盖率至少 0.5，过线后至少两条真实观测，允许它们之间短暂缺帧。
按实际帧间隔计算速度，跨线速度比例限制 0.5–2，其他相邻速度比例限制 0.4–2.5，保持运动方向一致。
任何不合格过渡都清空之前证据；计数只重放合格后缀，有被丢弃前缀时不允许接回旧 cache SID。
沿用现有 fast reconnect、fast promotion、sparse promotion 开关和阈值，无新增配置。

## 验证结果

- R284 第 16337 帧确认升级，普通计数记录 `(16331,284,right_to_left,+1)`；16331 是恢复后的首条观测，不是精确物理过线时刻。
- 7362 全部现存导出轨迹前后对比：唯一新增上述事件，没有删除事件。
- 7349 全部现存导出轨迹前后对比：没有新增或删除事件，R1004、R1101 既有修复保留。
- 两项目各通过 92 项相关测试，包括新增 19 项真实轨迹、镜像、确认不足、连续证据不足、超长缺帧、速度/尺寸/纵向跳变、反向运动、覆盖率、开关、自定义计数线、可靠后缀和旧 SID 误接保护测试。

```bash
/root/miniconda3/envs/YOLO/bin/python -m unittest \
 aisle_count.tests.test_multi_gap_crossing \
 aisle_count.tests.test_stable_track_gap \
 aisle_count.tests.test_sparse_track \
 aisle_count.tests.test_motion_acceleration \
 aisle_count.tests.test_track_reconnect \
 aisle_count.tests.test_raw_fragment_reconnect \
 aisle_count.tests.test_turn_reconnect
```

备份、回放脚本与结果在 `backups/r284_multi_gap_fix/`。
导出历史有长度上限，以上回放只用于对比修改影响，不等同于重新推理完整原视频，也不能据此直接重写视频总数。
旧结果视频没有覆盖，运行中的服务没有重启。
