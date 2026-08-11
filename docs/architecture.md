# 架构分层

> 原文档章节：`TECHNICAL.md` §2。

| 层 | 模块 | 职责 |
|---|---|---|
| 领域模型 | `domain.py` | 不可变清单/产物描述符 |
| 图语义/执行 | `ui.py` 内建计划 + `async_worker.py` | 脏传播、拓扑执行、异步编排（QtAsyncio 运行中循环 + 守护线程池，`AsyncExecutionWorker`） |
| 媒体后端 | `backend.py` / `imagemagick.py` / `media_info.py` | 解码、变换、编码、探测 |
| UI 适配 | `node_base.py` / `ui.py` | 节点图形、参数面板、预览、事件分发 |

原则：媒体命令、图遍历、预设序列化不放入 UI 回调；工作线程只调用**类级** `execute`（不触碰 Qt/NodeGraphQt 节点对象），产物回传 UI 线程应用。
