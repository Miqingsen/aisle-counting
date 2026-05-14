# develop 分支架构吸收更新方案

## 1. 目标

本方案用于指导当前工作分支 `feat/data-mining` 定向吸收远端 `develop` 的优化架构。

目标不是直接合并整个 `develop`，而是：

1. 保留当前分支已经完成的服务化能力
2. 吸收 `develop` 中对历史视频处理链路的提速优化
3. 避免把大体积交付包、测试噪声、文档差异和无关二进制一起强行并入
4. 最终形成一套适合当前线上服务的稳定实现


## 2. 对比结论

### 2.1 当前分支已经具备的能力

当前分支 `feat/data-mining` 已经具备以下核心能力：

- 中心裁剪 ONNX 检测器接入
- `need_video=false` 的极速计数模式
- 历史视频读写线程拆分
- 排队机制与进度上报
- 实时点数内存保护优化
- `emergency_stop()` 快速释放能力
- 更严格的内存阈值配置
- README 和多份设计/更新文档

结论：
当前分支并不落后于 `develop` 的整体服务架构，反而在内存保护、服务稳定性、全帧约束、线上可运维性方面更完整。


### 2.2 develop 分支真正值得吸收的内容

经过对两份代码目录的对比，`develop` 的核心新增价值主要集中在历史视频处理链路，而不是接口层。

真正有语义差异、且值得吸收的主文件主要是：

- `service/services/history_video_service.py`
- `service/engine/detection_engine.py`
- `service/core/config.py`
- `deliverable_pack/Linux/code/detection_modules/yolo_onnx_crop_detector.py`
- `deliverable_pack/Linux/code/detection_modules/yolo_onnx_detector.py`

其中最重要的优化方向是：

1. 历史视频改为批量预处理 + 批量推理
2. 检测与绘制彻底解耦
3. 渲染/写盘延后到写线程执行
4. 新增更细粒度性能剖析字段


### 2.3 不建议直接吸收的内容

以下内容不建议直接整包合并：

- 整个 `deliverable_pack` 全目录
- Windows / TensorRT 交付文件
- 新增的大体积二进制依赖和模型文件
- 整套 tests 和 docs 的覆盖式替换
- `track_online.py` 中“队列满就丢帧”的思路

原因：

- 这些内容会显著放大冲突面
- 会把当前服务分支已有定制覆盖掉
- 某些离线/在线 demo 脚本只是思路参考，不适合直接进入现有 service 主链路
- 你当前已经明确要求历史视频保持全帧精度，不能靠主动丢帧提速


## 3. 关键差异分析

### 3.1 历史视频处理链路

当前分支现状：

- 读帧线程逐帧读取
- 主线程逐帧调用 `detection_engine.process_frame()`
- 若需要视频输出，则把已经绘制好的帧放入写队列
- 已经具备 `need_video=false` 的极速模式
- 已经满足“读满阻塞、不主动丢帧”

`develop` 优化点：

- 读线程一次读取一批帧
- 在读线程中提前完成 `yolo_detector.preprocess_batch()`
- 主线程直接执行 `run_detection_batch_preprocessed()`
- 主线程只做检测结果过滤、跟踪、计数
- 不在主线程绘制，改为构造 `draw_payload`
- 写线程再调用 `render_frame()` 做最终绘制并写盘

结论：
`develop` 不是简单加线程，而是把历史视频主链路改成了“批处理检测 + 延迟渲染”的流水线。


### 3.2 DetectionEngine 架构

当前分支现状：

- `process_frame()` 同时承担推理、过滤、跟踪、计数、绘制
- `skip_draw=True` 时能跳过绘制
- 适合单帧流式处理

`develop` 优化点：

- 新增 `render_frame()`，将绘制逻辑抽离
- 新增 `_update_counting_state()`，将计数状态更新与绘制分离
- 新增 `run_detection_batch()` / `run_detection_batch_preprocessed()`
- 新增 `process_frame_with_detections()`，允许“先推理、后消费检测结果”
- 新增 `last_profile`，记录 detector / pre / onnx / filter / track / draw / ocr 等阶段耗时

结论：
这是值得吸收的关键抽象层升级，能支撑后续持续提速，而不破坏原有业务坐标和计数逻辑。


### 3.3 检测器接口

当前分支现状：

- 已接入 `YoloOnnxCropDetector`
- 但检测器接口仍以单帧推理为主

`develop` 优化点：

- `preprocess_batch()`
- `run_inference_batch()`
- `run_inference_batch_preprocessed()`
- `run_inference_batch_reader_prepared()`
- `estimate_crowded()`
- `last_profile`

结论：
如果不先补齐检测器批处理接口，`develop` 的历史视频批处理架构无法落地。


### 3.4 配置层

当前分支与 `develop` 的实质配置差异不大。

真正需要吸收的配置点只有一个方向：

- 增加 `HISTORY_INFERENCE_BATCH_SIZE`

另外，`develop` 将：

- `USE_CROP_ONNX_DETECTOR` 默认值改为 `True`

这里建议不要仅靠代码默认值切换，而是：

- 在 `.env` 中显式配置
- 代码默认值保持稳妥

这样线上切换模型更可控。


## 4. 推荐吸收策略

### 4.1 总体策略

采用“定向重构吸收”，不要直接 `merge develop`，也不要再次整提交 `cherry-pick`。

推荐策略：

1. 以当前分支为主干
2. 以 `develop` 为参考实现
3. 只吸收历史视频提速相关架构
4. 分阶段改造并逐步验证


### 4.2 必吸收项

第一优先级：

- `DetectionEngine` 的“检测/计数/渲染”三段式拆分
- `history_video_service` 的批量读取、批量预处理、批量推理链路
- Linux 版 ONNX 检测器的 batch 接口
- `HISTORY_INFERENCE_BATCH_SIZE` 配置项
- 性能 profile 日志


### 4.3 选择性吸收项

第二优先级：

- writer 线程中统计 `render_ms / resize_ms / write_ms`
- `crowded_ratio`、`used_1280` 等 profile 字段
- 批量预处理放到 reader 线程的实现

这些是锦上添花，不是第一版上线阻塞项。


### 4.4 不吸收项

- 任何主动丢帧策略
- 任何 demo 脚本中的实时队列淘汰逻辑
- Windows / TensorRT 交付物整体同步
- 无关测试脚本整体替换
- 文档整包覆盖


## 5. 分阶段落地方案

### 阶段 A：补齐检测器批处理接口

改动目标：

- 先让 `YoloOnnxCropDetector` 支持 batch
- 保证输入仍来自原始帧
- 保证输出坐标仍还原到原图坐标系

建议改动点：

- `deliverable_pack/Linux/code/detection_modules/yolo_onnx_crop_detector.py`
- 必要时同步 `deliverable_pack/Linux/code/detection_modules/yolo_onnx_detector.py`

验收标准：

- 单帧接口仍保持兼容
- 新增 batch 接口可独立调用
- batch 推理结果与单帧结果坐标系一致


### 阶段 B：重构 DetectionEngine

改动目标：

- 把当前 `process_frame()` 拆成可复用的多阶段能力

建议能力拆分：

- `run_detection_batch_preprocessed()`
- `process_frame_with_detections()`
- `_update_counting_state()`
- `render_frame()`
- `get_last_profile()`

验收标准：

- 单帧实时流逻辑不回归
- 历史视频可消费“已推理好的检测结果”
- 计数逻辑与当前版本一致


### 阶段 C：重构 history_video_service

改动目标：

- 从“逐帧主线程推理”升级为“批量预处理 + 批量检测 + 可选延迟渲染”

推荐主链路：

1. Reader 线程读取一批帧
2. Reader 线程预处理 batch
3. 主线程批量推理
4. 主线程逐帧做过滤、跟踪、计数
5. 若 `need_video=true`，仅投递 `draw_payload` 给 writer
6. Writer 线程执行绘制、resize、写盘

验收标准：

- 历史视频保持全帧处理
- 队列满时阻塞，不丢帧
- `need_video=false` 仍然可跳过视频生成
- 输出 CSV / JSON / 回调行为不变


### 阶段 D：参数调优与压测

新增配置建议：

- `HISTORY_INFERENCE_BATCH_SIZE=4` 起步

建议调优顺序：

1. 先从 `batch_size=2`
2. 再试 `4`
3. 最后再评估 `8`

原因：

- batch 太大会推高显存和内存压力
- 你当前线上还有实时服务，不能只追求离线速度

验收指标建议：

- 算法耗时
- 总任务耗时
- 稳态推理毫秒数
- pipeline FPS
- ffmpeg 转码耗时
- 峰值 RSS


## 6. 上线风险点

### 6.1 最大风险

最大风险不是功能跑不通，而是提速后引入以下问题：

- 坐标漂移
- 计数时序错乱
- writer 队列阻塞导致整链路卡住
- batch 太大导致内存重新升高
- 渲染线程滞后导致总耗时收益不明显


### 6.2 风险控制建议

- 所有改动优先只落 Linux service 主链路
- 保留当前单帧接口，不做一次性推倒重写
- 保留 `need_video=false` 作为对照组
- batch 开关先通过配置控制
- 先灰度历史视频，不先动实时主链路


## 7. 推荐最终落地顺序

推荐执行顺序如下：

1. 先吸收 Linux 检测器 batch 接口
2. 再重构 `service/engine/detection_engine.py`
3. 再重构 `service/services/history_video_service.py`
4. 最后补 `service/core/config.py` 与 `.env.example`
5. 完成后做三组基准测试

三组测试建议保持不变：

1. 裁剪模型 + 视频
2. 裁剪模型 + 无视频
3. 新批处理链路 + 视频 / 无视频


## 8. 最终建议

结论非常明确：

- 不建议直接合并 `develop`
- 建议只吸收 `develop` 中“历史视频批处理提速架构”
- 当前分支继续作为主服务分支
- `develop` 作为参考实现和上游优化来源

对于你当前项目，最优路径不是 Git 层面的分支合并，而是代码层面的架构吸收。

这样可以同时保住：

- 现有服务稳定性
- 已完成的 ONNX 兼容改造
- 全帧精度原则
- 内存保护能力
- 后续继续提速的空间
