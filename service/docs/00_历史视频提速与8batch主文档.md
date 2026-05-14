# 历史视频提速与 8batch 主文档

## 1. 文档定位

这是一份面向后续持续维护的“当前状态主文档”。

它用于整合以下几类高重复资料：

- 历史视频全帧提速方案设计
- 历史视频终极更迭方案
- develop 分支架构吸收方案
- 历史视频提速重构更新说明
- 8batch 权重切换与回归测试报告

如果后续历史视频主链路再次升级，优先更新这份文档。

## 2. 当前结论

当前历史视频 service 已经完成以下主线能力：

1. 坚持全帧处理，不依赖跳帧换速度。
2. 检测链路默认走中心裁剪 ONNX 检测器。
3. 历史任务支持批量推理。
4. 历史任务默认已切换到固定 `batch=8` 权重。
5. 历史任务支持 `need_video=false` 的极速模式。
6. 历史任务处理链路已重构为读帧、推理、写盘解耦的异步流水线。

一句话概括：

**当前历史视频链路的正式默认形态是：`crop detector + 8batch + 全帧处理 + 异步流水线`。**

## 3. 当前默认配置

当前默认配置位于 [service/.env](/mnt/sdc/deepseek_vllm/算法开发/过道点数/number-of-aisle-points/service/.env)，与历史视频提速直接相关的关键项包括：

```env
USE_CROP_ONNX_DETECTOR=true
CROP_MODEL_PATH_640=/mnt/sdc/deepseek_vllm/算法开发/过道点数/number-of-aisle-points/weights/best_640.onnx
CROP_MODEL_PATH_1280=/mnt/sdc/deepseek_vllm/算法开发/过道点数/number-of-aisle-points/weights/best_1280.onnx
HISTORY_INFERENCE_BATCH_SIZE=8
```

补充说明：

- 当前默认启用的是中心裁剪检测器，不是普通 `YOLOONNXDetector`。
- 当前使用的 `best_640.onnx` 和 `best_1280.onnx` 已验证为固定 `batch=8` 模型。
- 当前历史视频批大小已经默认切到 `8`。

## 4. 当前主链路

当前历史视频处理主链路位于：

- [history_video_service.py](/mnt/sdc/deepseek_vllm/算法开发/过道点数/number-of-aisle-points/service/services/history_video_service.py)
- [detection_engine.py](/mnt/sdc/deepseek_vllm/算法开发/过道点数/number-of-aisle-points/service/engine/detection_engine.py)

当前流程可以概括为：

1. 下载历史视频到本地临时文件。
2. 读帧线程从 `cv2.VideoCapture` 按顺序读取原始帧。
3. 读帧线程对一个 batch 的帧做 `preprocess_batch()`。
4. 主线程执行 batch 推理、过滤、跟踪、计数。
5. 如果 `need_video=true`，将渲染负载送入写盘线程。
6. 写盘线程写出临时 mp4。
7. 任务结束后做 ffmpeg H.264 转码。
8. 保存异常帧，发送回调。

## 5. 为什么仍然坚持全帧

当前项目对历史视频提速的约束是明确的：

- 不允许通过减少参与计算的视频帧数量作为正式优化手段。
- 不允许为了提速牺牲点数精度的稳定性。

因此当前优化路线不是“跳帧提速”，而是：

- 优化模型吞吐
- 优化预处理
- 优化读写并发
- 优化渲染和转码链路

## 6. 当前检测器策略

### 6.1 默认检测器

默认使用：

- `YoloOnnxCropDetector`

作用：

- 输入原始图像
- 自动做中心裁剪
- 将裁剪图送入 ONNX 模型
- 再把检测框逆映射回原始图坐标

这样可以做到：

- 模型输入区域更集中
- 业务坐标系对上层保持透明
- 跟踪、跨线、OCR 逻辑不需要改坐标口径

### 6.2 当前 8batch 权重情况

当前权重：

- `weights/best_640.onnx`
- `weights/best_1280.onnx`

已验证结构：

- `best_640.onnx` 输入为 `[8, 3, 640, 640]`
- `best_1280.onnx` 输入为 `[8, 3, 1280, 1280]`

结论：

- 当前不是“伪 batch”
- 当前 batch=8 是真实生效的

## 7. 最新验证结果

最新完整回归对应文档：

- [2026-04-13_8batch权重切换与回归测试报告.md](/mnt/sdc/deepseek_vllm/算法开发/过道点数/number-of-aisle-points/service/docs/03_迭代记录/2026-04-13_8batch权重切换与回归测试报告.md)

测试环境：

- 视频：`2560x1440`
- `25fps`
- `10820` 帧
- `need_video=true`

最新关键结果：

- 批处理是否生效：`True`
- 平均 batch：`8.0`
- Provider：`CUDAExecutionProvider`
- 总耗时：`620.94s`
- 纯算法处理耗时：`507.9s`
- 最终处理 FPS：`17.43`
- 纯算法平均 FPS：`21.3`
- 点数结果：`forward=289`，`backward=312`，`net=-23`

相对上一轮 `batch=4`：

- 总耗时下降约 `11.9%`
- 纯算法耗时下降约 `13.8%`
- 纯算法 FPS 提升约 `15.8%`
- 点数结果保持一致

## 8. 当前主要收益

这一轮提速已经确认带来的收益主要有：

1. 模型推理吞吐明显提升。
2. 批处理已经从参数层面变成真正生效的运行事实。
3. 历史视频服务已经具备“标准模式”和“极速模式”两条链路。
4. 在保持全帧处理前提下，整体性能已有明确改善。

## 9. 当前主要风险

当前最主要的风险不在精度，而在资源占用：

1. `batch=8` 会明显抬高内存和显存压力。
2. `read_q` 与 `write_q` 在长视频中会出现高水位堆积。
3. ffmpeg 转码仍然是尾部耗时的重要组成部分。
4. 如果共享机器上同时跑实时流、调试任务或其他 GPU 任务，压力会明显放大。

已观察到的典型现象：

- `write_q` 多次打满
- 内存峰值显著抬高
- 算法主链虽然更快，但写盘和转码仍会拖尾

## 10. 当前上线建议

### 适合默认使用 `8batch` 的场景

- 历史任务为主
- 机器资源较宽松
- 不和大量实时流并发混跑

### 不建议默认使用 `8batch` 的场景

- 共享测试机
- 实时流与历史任务高并发混跑
- 当前机器经常同时承载其他 GPU 或大内存任务

### 保守回退策略

如果后续发现资源压力偏大，可优先回退以下项：

1. `HISTORY_INFERENCE_BATCH_SIZE: 8 -> 4`
2. 收紧队列大小
3. 优先使用 `need_video=false`

## 11. 后续优先优化方向

如果后续继续迭代，建议优先做下面几件事：

1. 继续压缩 ffmpeg 转码耗时。
2. 优化写盘线程和写盘队列压力。
3. 继续评估 `need_video=false + batch=8` 的极限性能。
4. 如果共享环境压力过大，考虑做“保守模式 / 极速模式”双配置。

## 12. 维护约定

后续只要发生以下变化，就优先更新本文件：

1. 默认模型路径变了。
2. 默认批大小变了。
3. 历史视频主链路结构变了。
4. `need_video` 逻辑变了。
5. 有新的正式回归结果需要替换当前默认结论。

建议更新方式：

- 改架构时：同步更新“当前主链路”“当前主要收益”“当前主要风险”
- 跑新基线时：同步更新“最新验证结果”
- 改默认配置时：同步更新“当前默认配置”

## 13. 原始参考文档

下面这些文档仍保留，但更适合作为背景资料或阶段过程记录：

- [01_历史点数全帧提速方案设计.md](/mnt/sdc/deepseek_vllm/算法开发/过道点数/number-of-aisle-points/service/docs/02_方案设计/01_历史点数全帧提速方案设计.md)
- [02_历史视频全帧提速终极更迭方案.md](/mnt/sdc/deepseek_vllm/算法开发/过道点数/number-of-aisle-points/service/docs/02_方案设计/02_历史视频全帧提速终极更迭方案.md)
- [03_develop分支架构吸收更新方案.md](/mnt/sdc/deepseek_vllm/算法开发/过道点数/number-of-aisle-points/service/docs/02_方案设计/03_develop分支架构吸收更新方案.md)
- [2026-04-02_历史视频提速重构更新说明.md](/mnt/sdc/deepseek_vllm/算法开发/过道点数/number-of-aisle-points/service/docs/03_迭代记录/2026-04-02_历史视频提速重构更新说明.md)
- [2026-04-13_8batch权重切换与回归测试报告.md](/mnt/sdc/deepseek_vllm/算法开发/过道点数/number-of-aisle-points/service/docs/03_迭代记录/2026-04-13_8batch权重切换与回归测试报告.md)
