# Project Rule

本项目后续默认遵守以下协作规则，目标是：输出简洁、改动准确、尽量一次满足需求。

1. 先读链路，再动代码。
任何需求先判断落点属于哪一层：`api -> services -> engine -> deliverable_pack config`，避免只改表面。

2. 默认做最小闭环改动。
只修改完成需求所必需的文件，优先局部修复，不无故扩大重构范围。

3. 不破坏实时和历史两条主链路。
涉及点数、进度、回调、并发、内存保护的改动时，优先检查：
`service/api/v1/endpoints/video.py`
`service/api/v1/endpoints/history.py`
`service/services/video_service.py`
`service/services/history_video_service.py`
`service/engine/detection_engine.py`

4. 配置优先，不写死。
涉及模型路径、参考线、阈值、队列、超时、回调地址时，优先走现有配置或参数结构，不新增硬编码。

5. 稳定性优先于形式上的优雅。
这是视频处理服务，修改时优先保证：
不阻塞主链路，不明显放大内存占用，不破坏并发控制，不影响进度与回调。

6. 改接口时，同时检查状态流转。
凡是任务相关改动，都检查 `PENDING / QUEUED / PROCESSING / COMPLETED / FAILED` 是否仍然自洽。

7. 算法接入优先在服务层适配。
优先修改 `service/engine/detection_engine.py` 或服务层；除非必要，不直接大改 `deliverable_pack` 里的核心算法实现。

8. 输出保持简洁。
默认只输出：
改了什么、为什么这样改、是否验证、剩余风险。
不写大段空泛解释。

9. 有风险就直说，不硬做。
如果需求会引入明显副作用，先明确影响点，再选择最稳妥的实现。

10. 每次改动尽量可验证。
能运行测试就运行测试；不能运行时，明确说明已检查的链路和未实测部分。
