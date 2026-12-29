# 架构分层

| 层 | 模块 | 职责 |
|---|---|---|
| 入口/引导 | 包根 `__init__.py` / `__main__.py` / `app.py` / `_nuitka_av_shim.py` | 进程入口、Nuitka 打包、应用引导（`--test` 自检） |
| 核心（领域模型+基建） | `core/domain.py` / `core/options.py` / `core/paths.py` / `core/logging_setup.py` | 不可变清单/产物描述符、参数选项唯一源头、路径解析（只读程序文件 / 可写用户数据）、日志与卡死诊断 |
| 图语义/执行 | `ui/ui.py` 内建计划（执行区段）+ `runner/async_worker.py` | 脏传播、拓扑执行、异步编排（QtAsyncio 运行中循环 + 守护线程池，`AsyncExecutionWorker`） |
| 媒体后端 | `media/backend.py`（MediaBackend 状态核心 + 七区段薄转发，见 ADR-0120）/ `media/backend_format.py` 等七个纯函数模块 / `media/palettes.py` / `media/image_utils.py` / `media/imagemagick.py` / `media/media_info.py` | 解码、变换、编码、探测 |
| UI 适配 | `nodes/node_base.py` + `nodes/parameter_panel.py` + `nodes/widgets.py` 等 / `ui/ui.py`（MainWindow 单类，六职责区段分组，见 ADR-0098）/ `ui/studio_viewer.py` + `ui/connection_rules.py`（连接拦截 ADR-0161；节点库拖放接收 ADR-0176） | 节点图形、参数面板、预览、事件分发 |

原则：媒体命令、图遍历、预设序列化不放入 UI 回调；工作线程只调用**类级** `execute`（不触碰 Qt/NodeGraphQt 节点对象），产物回传 UI 线程应用。

## 分层依赖图

```mermaid
flowchart TB
    subgraph L1["入口 / 引导"]
        ENTRY["__main__.py · app.py · splash.py<br/>_nuitka_av_shim.py（Nuitka 打包 shim）"]
    end
    subgraph L5["UI 适配"]
        UI["ui/ui.py — MainWindow（六职责区段）<br/>session.py · actions.py · settings_manager.py<br/>widgets.py · theme.py · hotkeys/"]
        NODES["nodes/ — StudioNode 基座 · definitions.py 声明层<br/>parameter_panel.py · 预览/接管控件<br/>NODE_CLASSES（62 个节点）+ registry.py"]
    end
    subgraph L4["图语义 / 执行"]
        EXEC["ui/ui.py 执行区段<br/>_execution_plan · run_to · _mark_dirty<br/>runner/async_worker.py — AsyncExecutionWorker"]
    end
    subgraph L3["媒体后端"]
        MEDIA["media/backend.py — 状态核心 + 七个纯函数区段<br/>imagemagick · gifsicle · gifski · ffmpeg_gif<br/>media_info · palettes · image_utils · sequence"]
    end
    subgraph L2["核心（领域模型 + 基建）"]
        CORE["core/domain.py — MediaManifest / SequenceArtifact / CropSpec<br/>options.py（选项唯一源头）· paths.py · logging_setup.py<br/>color_tokens.py · elk_layout.py · compound_layout.py"]
    end
    ENTRY --> UI
    UI --> NODES
    UI --> EXEC
    NODES --> MEDIA
    NODES --> CORE
    EXEC --> MEDIA
    EXEC --> CORE
    MEDIA --> CORE
```

- 箭头方向 = 实际 import 方向：`入口 → ui`；`ui → nodes / core`；`执行区段（ui.py 执行区段 + runner）→ media / core`；`nodes → media / core`；`media → core`（`core` 不被别的子包反向依赖）。
- 已知反向依赖（很薄，未起子包）：`nodes/parameter_panel.py`、`nodes/preview_widgets.py` 引 `ui.fps_meter`（渲染 fps 计量）与 `ui.settings_manager`（透明背景色）。
- `core/` 多数模块纯 Python（无 Qt）；例外是 `core/paths.py`：它引 `PySide6.QtCore.QStandardPaths` 定位用户数据目录。
- 布局纯计算也在 `core/`：`elk_layout.py`（默认，关键 ADR-0152）与 `compound_layout.py`（`GIF_NS_LAYOUT=v2` 回退），由 `ui/hotkeys/hotkey_functions.py` 调起。
