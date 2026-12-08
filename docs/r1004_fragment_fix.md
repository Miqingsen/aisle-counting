# 7349 R1004 跨线漏计修复

## 已确认原因

结果文件位于 `/root/autodl-tmp/number-of-aisle-points/outputs/two/02010007349000000_*`。
R1000 在 64056–64066 帧只有 7 条观测，未升级为 SID；同一位置的目标在过线后于 64076 帧重新建立 R1004。
原有重连入口仅匹配已有的 cache SID，无法衔接两个尚未绑定 SID 的 raw 片段。
因此 R1004 从左侧开始，只在 64209 帧返回右侧时计 -1，之前右向左的一次 +1 丢失。
底层 ByteTrack 为什么在这一段断开，单凭导出的 raw 记录无法区分检测缺失、低分或关联失败，不能将其中任一种认定为唯一原因。

## 修复

在常规 SID 重连之后、创建新的 SID 之前增加 raw 短片段衔接：

- 两段时间不重叠，原片段未绑定 SID，末次观测仍在短时窗口内；
- 原片段至少 5 条观测，新片段至少连续确认 4 帧，总观测数不少于原有快速晋升要求；
- 两段在计数线相反两侧，运动同向，速度、预测位置、框宽高及纵向位置相容；
- 缺失最多 25 帧，预测横向误差不超过 80 像素且不超过半个框宽；
- 前后任一端存在多个合格候选时拒绝衔接；
- 使用原来的历史计数方法，不直接添加虚构的过线帧；生命周期事件 `promote_raw_fragment` 记录来源 raw ID 和缺失帧数。

raw 历史保留原始分段，SID 历史包含两个 raw ID。该层同时服务实时和历史推理。
`stable_tracker.enable_raw_fragment_reconnect: false` 可关闭此修复路径。

## 验证

真实样本：`aisle_count/tests/fixtures/r1000_r1004_fragment_crossing.json`。
58 项跟踪回归通过，包括时间重叠、双向竞争、错位、反向、尺寸跳变、开关关闭和此前缺帧/加速/重连案例。

```bash
/root/miniconda3/envs/YOLO/bin/python -m unittest \
  aisle_count.tests.test_raw_fragment_reconnect \
  aisle_count.tests.test_track_reconnect \
  aisle_count.tests.test_stable_track_gap \
  aisle_count.tests.test_sparse_track \
  aisle_count.tests.test_motion_acceleration
```

修复后 64079 帧确认衔接 R1000 → R1004；按已有可靠框过滤，正向事件落在 64077 帧（不是推定的真实物理过线时刻）；64209 帧反向事件保留。该目标一来一回净数由 -1 修正为 0。

对目标附近 63970–64270 帧的 4404 条周边观测，以及全视频现存导出轨迹分别进行修复前后回放：唯一新增事件均为 `(64077, R1004, right_to_left)`，无删除事件、无其他新增衔接。
结果见 `backups/r1004_fragment_fix/replay_result.json` 与 `full_export_replay_result.json`。

导出 raw 历史最多保留 120 条、stable 历史也有长度上限，所以全量导出回放用于比较此次改动，不能替代重新推理完整原视频或重写原始总数。
原视频随机跳转复查出现 HEVC 参考帧错误且未与导出帧序对齐，本次不将该复查当作原视频重新推理通过的证据。
旧结果视频未覆盖；运行中的服务须重新加载代码后才会使用修复。
