# 7349 R1101 转身断轨重连修复

## 原因

同一头猪的 S968/R1056 在 68054 帧结束，中心 (615.65,562.70)，仍在计数线左侧。
转身过程中 68055–68068 没有 raw 观测，68069 帧以 R1101 在右侧重现。
旧 SID 到 68079 帧才进入 cache。新片段不足常规重连帧数；全段起点已在右侧，
又不满足快速跨线晋升条件，离开中心后的连续可靠位移也未满足快速离开条件，最终没有接回、漏记 -1。
导出记录可确认跟踪缺口，不能单凭这些记录断言底层是漏检还是关联失败。

## 修复与防误接

增加 `reconnect_after_turn` 路径，在常规 cache 重连之后匹配短新片段。
仅考虑已有 cache SID，旧观测位于线附近、新片段处于另一侧并持续向外移动。
最多缺失 25 帧，起点距离上限 250 像素，新片段至少 5 条真实观测且至少连续确认 4 帧。
同时约束框宽高、纵向位置、按缺失时长计算的速度、旧轨迹末尾运动方向。
新旧片段时间重叠、旧 ID 同时出现、任一端有多个合格候选均拒绝接回。
不放宽现有常规重连或其他短轨迹规则。可用 `enable_turn_reconnect: false` 关闭。

## 结果与验证

R1101 在 68079 帧确认接回 R1056 所属 SID，普通历史计数补出
`(68069,1101,left_to_right,-1)`。68069 是首条恢复观测的帧号，不代表精确物理过线时刻。

两项目分别运行以下 73 项轨迹回归，涵盖真实样本、镜像、歧义、重叠、尺寸、
位置、运动方向、开关和此前各修复：

```bash
/root/miniconda3/envs/YOLO/bin/python -m unittest \
 aisle_count.tests.test_turn_reconnect \
 aisle_count.tests.test_raw_fragment_reconnect \
 aisle_count.tests.test_track_reconnect \
 aisle_count.tests.test_stable_track_gap \
 aisle_count.tests.test_sparse_track \
 aisle_count.tests.test_motion_acceleration
```

全视频现存导出轨迹的修复前后回放：唯一新增事件为上述 -1，无删除事件，无其他转身重连。
报告：`backups/r1101_turn_reconnect_fix/full_export_replay_result.json`。
这些导出轨迹有长度上限，回放用于比较代码变更，不等价于完整原视频重新推理，不能据此重写原视频总数。
既有 R1004 修复保持通过。旧结果视频未覆盖，服务尚未重启。
