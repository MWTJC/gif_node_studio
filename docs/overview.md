# 项目概览

> 原文档章节：`TECHNICAL.md` §1。

- 用途：面向动漫/视频片段的节点式 GIF 制作器。
- 技术栈：PySide6 + NodeGraphQt 0.6.44 + PyAV + Pillow + Wand（ImageMagick 动态库，不再依赖 `magick.exe` CLI）。
- 中间帧始终为 RGBA PNG；GIF 只在最终导出时量化（避免把 GIF 当中间格式导致反复量化与透明度损失）。
- 运行：`PYTHONPATH=src uv run python -m anime_gif_node_studio`（需 ImageMagick 7 运行时：MagickWand/MagickCore DLL + modules + 配置 XML；见[发行打包](packaging.md)清单）。项目为 virtual project（`[tool.uv] package = false`、无 `[build-system]`），uv 只同步依赖不构建 wheel，故无 `anime-gif-node-studio` 命令、须加 `PYTHONPATH=src`。
- 模块（`src/anime_gif_node_studio/`，按范畴分子包，2026-08 重构，见关键 ADR-0068）：
  - **包根 = 入口与引导**：`__init__.py`（`main()`）、`__main__.py`（Nuitka 入口）、`app.py`（应用引导）、`_nuitka_av_shim.py`（PyAV 打包兼容）。
  - `core/` — 核心基础设施与领域模型（无 Qt / 媒体后端依赖）：
    - `domain.py` — 领域模型（`MediaManifest` / `SequenceArtifact` / `CropSpec`）。
    - `options.py` — **参数选项唯一源头**（`ChoiceOption` / `ChoiceGroup`）：把
      choice 参数的三元组「显示标签 / 机器键 / 实际传参值」绑定为一个对象，
      派生 `labels` / `keys` / `values` / 默认值；`RESAMPLE`、`SCALE_STRATEGY`、
      `COLOR_REDUCE_ALGORITHM`、`DITHER` 四个选项组定义于此（详见关键 ADR-0051）。
    - `paths.py` / `logging_setup.py` — 软件根目录解析（开发=包目录，打包=exe 目录）与 loguru 文件日志初始化（`logs/app.log`，1 MB 覆盖、只保留最新一份）。
  - `media/` — 媒体后端（mediaclass）：
    - `backend.py` — `MediaBackend`：首帧提取、裁剪预览、**流式**格式化解码（视频 seek+早停+逐帧写盘）、颜色处理、Wand GIF/PNG 导出、**并行逐帧 PNG 导出**（`PNG_EXPORT_WORKERS`，见关键 ADR-0043）、缓存管理；所有长操作经 `progress_callback` 上报进度。
    - `imagemagick.py` — ImageMagick 运行时探测与环境变量注入（仅 Wand：定位 DLL 目录并验证可用性，不派生 CLI）。
    - `media_info.py` — 输出元数据描述（GIF 探测、视频探测、格式化显示）；截取换算用探测（`video_duration_seconds` / `source_frame_count`）。
    - `sequence.py` — 文件名连续数字序列发现。
  - `nodes/` — 节点类（nodeclass）：
    - `node_base.py` — 领域无关 UI 基座：`StudioNode`、`StudioNodeItem`、`ParameterPanel`、`EmbeddedPanelWidget` 等。
    - `nodes.py` — 全部具体节点类 + 唯一注册表 `NODE_CLASSES` + 派生目录函数。
    - `backdrop.py` — 项目版背景框（`EditableBackdropNode`，见关键 ADR-0067）。
  - `runner/` — 执行编排：
    - `async_worker.py` — 异步执行 worker（`AsyncExecutionWorker`，QtAsyncio 运行中循环编排 + 守护线程池执行重活 + 单步看门狗超时恢复），并在每个节点执行处写 loguru 日志（开始/完成/失败，含 kind 与参数）。
    - `executors.py` — `execute_node(kind, ...)` 兼容边界（当前无调用方，保留给持久化 kind 场景）。
    - `engine.py` — 框架无关的 `ExecutionGraph`/`RuntimeNode`，**当前无任何模块引用**（历史遗留，见[已知限制](limitations.md)）。
    - `async_runner.py` — QtAsyncio 迁移原型（`AsyncPlanRunner` / `PlanStep`）。
  - `ui/` — UI 适配层：
    - `ui.py` — 主窗口、节点库、执行计划、预览/元数据绑定、预设存取。
    - `actions.py` — 动作定义唯一登记处（见关键 ADR-0065）。
    - `settings_manager.py` — 设置管理器（QSettings，软件根目录 `settings.ini`）、主题/连线/网格应用函数与设置对话框（`SettingsDialog`）；
      设置项以 `SettingGroup`（`SettingOption`：显示标签/存储值/运行时载荷）为**唯一源头**，
      `THEME` / `ALPHA_BG` 两组定义于此，下拉选项、合法取值、默认值、apply 载荷均由组派生（关键 ADR-0051）。
    - `hotkeys/` — 画布右键菜单/顶栏共用的 graph 级功能函数（`hotkey_functions.py`）。
