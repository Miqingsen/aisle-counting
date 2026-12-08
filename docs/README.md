# 过道点数服务文档

这份文档描述当前项目现状，不记录历史改造过程。

## 推荐阅读

1. `00_快速上手.md`
2. `00_视频点数流水线主文档.md`
3. `04_新人入职与优化方向.md`
4. `01_功能与接口/01_历史视频点数接口.md`
5. `01_功能与接口/02_实时RTSP点数接口.md`
6. `02_架构与实现/01_项目结构和分层.md`
7. `03_运维与测试/04_常见问题排障.md`
8. `03_运维与测试/05_公网鉴权与清理.md`
9. `03_运维与测试/06_画面猪只数量峰值分析.md`

## 文档结构

```text
docs/
  00_快速上手.md
  00_视频点数流水线主文档.md
  04_新人入职与优化方向.md
  01_功能与接口/
    01_历史视频点数接口.md
    02_实时RTSP点数接口.md
    03_WebSocket二进制兼容接口.md
    04_进度查询和任务状态.md
    05_异常帧和回调.md
  02_架构与实现/
    01_项目结构和分层.md
    02_算法链路.md
    03_历史视频异步流水线.md
    04_实时RTSP流水线.md
    05_配置说明.md
    06_技术架构总图.md
  images/
    architecture_layers.png     分层架构图·八层(生成物)
    flow_e2e.png                端到端链路流程图(生成物)
    flow_service_internal.png   GPU 服务内部处理流程图(生成物)
    architecture_simple.png     技术架构分层总览·简版(生成物)
    architecture_overview.png   技术架构分层总览·详细版(生成物)
    flow_diagrams.py            流程图绘制脚本
    draw_architecture.py        详细版分层图绘制脚本
    draw_architecture_simple.py 简版分层图绘制脚本
    fonts/                      Noto Sans CJK 字体(绘图用)
  03_运维与测试/
    01_启动和环境.md
    02_本地回归测试.md
    03_服务Smoke测试.md
    04_常见问题排障.md
    05_公网鉴权与清理.md
```

## 当前支持

- 历史视频点数：主链路。
- 实时 RTSP 点数：主链路。
- WebSocket 二进制帧点数：兼容入口，不作为新主链路。
- 视频静态访问：`/videos`。
- 任务进度查询：`/api/v1/progress/tasks/progress/all`。
- 并发和内存准入：`/api/v1/video/streams/capacity`。
- 平台完成回调和实时预览地址回调。

## 当前不作为主链路

- 客户端长期 WebSocket 推帧作为主链路。H264/H265 Annex-B 已做兼容，但正式新接入仍建议走 RTSP。
- Hikvision SDK 直连。
- OCR 时间戳识别。
- TensorRT 推理。

这些内容如需恢复，应先明确业务必要性，再补接口和回归测试。
