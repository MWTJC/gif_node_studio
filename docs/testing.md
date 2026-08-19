# 验证方式

> 原文档章节：`TECHNICAL.md` §12。

按最初设想，测试代码只验证「程序可运行」：程序加 `--test` 启动后，在全部初始化
完毕后自动退出并返回 pass。各功能与 UI 的细节设计沉淀在 docs/ 文档与源码
docstring/注释中，不再以测试断言固化（2026-08 精简；旧详细测试的覆盖点见文末
「历史验证清单」，代码在 git 历史可查，tests/ 已入库）。

## 开发约定

> 测试成果可固化于文档，但临时验证脚本请不要囤积。

- 功能验证的结论（覆盖点、项数、结果）写入决策记录 / 本文档，成为长期可查的
  设计沉淀；验证脚本本身是**一次性**的——验证完毕即删除，结论仍留在决策记录中。
- 2026-08 起已执行：根目录 `_verify_*.py` / `_bench_*.py` / `_check_doc_links.py`
  等临时验证脚本与 `artifacts/`、`temp/` 临时材料已整体清理，不再新增囤积；
  历史决策条目中提及的验证脚本名均指当时的临时脚本，现已删除。
- 仅保留需要反复使用的冒烟脚本（如 `prototypes/` 无头端到端冒烟）。

## 快速验证

```bash
cd "<workspace>/anime-gif-node-studio"
uv run pytest -q        # 1 项：自检冒烟（--test 子进程）
```

或直接手工自检（不经 pytest）：

```bash
PYTHONPATH=src QT_QPA_PLATFORM=offscreen uv run python -m anime_gif_node_studio --test
# 期望输出 SMOKE_OK: initialization complete 且退出码 0
```

- `--test` 与生产启动走**完全相同**的初始化路径：日志 → 卡死诊断 → QApplication →
  主题 → `MainWindow` 全构造（节点注册表、全部 UI 构建、设置恢复、ImageMagick
  运行时探测）。初始化完毕后打印 `SMOKE_OK: initialization complete` 并以 0 退出；
  任何未捕获异常 → 非 0 退出码。
- 自检使用临时工作区与设置文件（`tempfile.mkdtemp`），不触碰真实 `cache/` 与
  `settings.ini`。
- pytest 侧（`tests/test_selftest.py`）以子进程运行 `python -m anime_gif_node_studio
  --test`（offscreen），断言退出码 0 与 `SMOKE_OK` 标记；子进程环境显式覆盖
  `PYTHONPATH=src`（避开 Hermes 注入的 hermes-agent venv）。

## 行为细节的去向（不再有测试断言的覆盖点）

- 全部节点行为与参数：docs/node-list.md + 源码节点 class 的 docstring/HELP。
- 设计决策：docs/decisions/（关键 ADR-0001–ADR-0066）。
- 预览/合成语义：docs/preview.md；执行管线：docs/execution-pipeline.md；
  已知限制：docs/limitations.md；打包：docs/packaging.md。
- 手动无头端到端冒烟（真实小图 GIF 输入 → 处理 → 导出）：
  `prototypes/async_smoke.py` / `prototypes/async_app_smoke.py`，成功打印
  `SMOKE_OK:` 并以 0 退出，可手工运行或接入 CI。

## 历史验证清单

2026-08 精简前 tests/ 含 19 个文件、219 项测试（每个节点/UI 细节/异步 worker 的
行为断言）。以下为当时**逐文件验证过的行为契约**文字记录，作为设计细节的文档化
沉淀；测试代码本身在 git 历史可查（tests/ 已入库）。

- `test_logging_and_cache.py`：loguru 日志写入软件根目录 `logs/app.log` 且内容可见；
  开发模式 `app_root_dir()` = 包目录 `src/anime_gif_node_studio`（非项目根，见
  `core/paths.py`）；`MainWindow` 默认工作区 = `app_root_dir()/cache`（monkeypatch
  临时目录，不污染项目根）。
- 跨模式截取回归：`test_cross_mode_trims_compose_on_video`（时间截取 → 帧位截取，
  帧窗 [11,13)、格式化产物恰 2 帧）、`test_cross_mode_trims_reverse_order_composes`
  （反向顺序同样串行合成）、`test_trim_chain_uses_relative_percent`（百分比相对
  前级窗口而非整段源）。
- 「抽帧」节点回归：`test_sampling_node_decimates_exact_ratio`（30→10 间隔 3 恰取
  每 3 帧）、`test_sampling_node_fractional_ratio`（30→12 间隔 2.5 目标帧驱动取
  源 0,2,5,8,…）、`test_sampling_node_keeps_all_when_output_ge_input`（输出 ≥ 定义
  不抽帧）、`test_sampling_node_rejects_nonpositive_fps`；序列产物无帧率字段：
  `test_sequence_artifact_has_no_fps_field`。
- 「颜色深度」节点（`DitherNode`，PS 式，⚠️ 已过时见 ADR-0076，保留仅为旧存档兼容；新节点「颜色量化」`ColorQuantizeNode` 的验证结论见 ADR-0076）：`test_dither_node_registered_and_panel`
  （algorithm/colors/dither/map/levels 参数结构与默认值）、
  `test_dither_sequence_reduces_colors`（可感知 + 图案 o8x8,6 → ≤216 色 + alpha 保留）、
  `test_dither_sequence_restrictive_web`（受限(Web) → 全部落在 216 web-safe 色板）、
  `test_dither_sequence_all_maps_and_levels`（官方 19 + 自定义 diag5x5/hlines* × 级别）、
  `test_color_depth_perceptual_reduces_colors`（随样性 = Lab 空间量化 ≤16 色）、
  `test_color_depth_grayscale_and_bw`（灰度 R==G==B 且 ≤8 色；黑白扩散 ≤2 色）、
  `test_color_depth_noise_dither`（杂色 = 均匀加噪后无仿色量化 ≤32 色）、
  `test_color_depth_system_palettes_windows_macos`（Windows/Mac OS 输出 ⊆ 系统色板集合）、
  `test_system_palette_png_files`（data/palettes/*.png 存在可解析、缺失自愈生成、
  已有文件优先即用户可替换）。
- `test_stop_and_preview.py`：1:1 预览框完全按素材原始尺寸显示（big.gif 956×488、
  toki-2.gif 194×194、静态 800×400 PNG 均不缩放）、释放后恢复 200×200、
  `ExecutionWorker.cancel()` 中断运行、顶栏「停止」按钮与代码构建的完整右键菜单
  （文件/编辑/画布/节点/连线五菜单 + 节点操作命令）。
- `test_toolbar_clone_help_auto.py`：顶栏视图/克隆按钮存在且循环切换不崩溃；克隆
  节点参数一致/面板已绑定/状态为脏；悬停节点库按钮显示说明、离开回退到选中节点/
  默认文案、创建节点后无需点击即显示说明；spinbox 关闭键盘逐键跟踪、键入期间不发
  changed、提交（焦点离开）后恰好触发一次。
- `test_toolbar_undo_redo_shortcuts.py`：撤销/重做按钮与常规快捷键（Ctrl+Z/Ctrl+Y/
  Ctrl+Shift+Z、保存 Ctrl+S）；单次撤销删除刚创建的节点、重做恢复、撤销后选中跟踪
  清理、空栈禁用；空格键切换自动模式、数值输入框获得焦点时放行。
- `test_status_bar.py`：`MainWindow` 使用 `StatusBar` 子类；指定持续时间时按原语义
  显示并自动清除；未指定持续时间时先亮起 → 3Hz 闪烁 3 下 → 原消息持续显示 → 自动
  清除；新消息重置闪烁。
- 动作定义唯一登记处 `src/anime_gif_node_studio/ui/actions.py`（关键 ADR-0065）：全量
  动作的 标签/图标/快捷键/处理函数 只定义一次，画布菜单/节点菜单/顶栏/主窗口
  菜单栏（关键 ADR-0066）均按 `ACTIONS` 目录 + `GRAPH_MENU`/`NODE_MENU`/`TOOLBAR`/
  `MENUBAR` 布局表构建；测试断言工具栏按钮与菜单命令为同一 QAction
  （`window.save_json_action is window._ctx_commands["file.save"].qaction` 等）。
  ⚠ 遍历菜单栏须持有 `menuBar().actions()` 的列表引用（PySide6 包装 GC 会删 C++
  动作/菜单）。
- `test_context_menu_and_idle_pause.py`：右键菜单命令行为（克隆同步参数并绑定面板、
  删除/克隆的选中集语义、清空连线入撤销宏、导入方案合并进当前画布、清空方案移除
  全部节点与面板、Ctrl+Z 按键撤销回归、单 action 管理器——工具栏与菜单同一
  QAction）；通常保存/另存为与关闭前保存提示（含清理缓存时保护落在缓存目录内的
  方案文件）；空闲 CPU 优化（QMovie/自定义 GIF 播放器暂停/恢复、MainWindow
  `_set_playback_paused` 冻结/解冻画布重绘、最小化时预览暂停）；输入保护（焦点在
  文本/数值输入组件时全局快捷键被 ShortcutOverride 拦截）。
- `test_png_export.py`：PNG 输出节点无路径参数、面板带「导出…」按钮；运行写固定
  缓存 `preview_frames/` 且重新运行清空旧帧；导出按钮弹保存框并把缓存帧复制为
  `sequence_0001.png`…；未运行/有未运行修改时提示先运行；`export_node` 按 kind
  分发到 `export_gif`/`export_png`。
- `test_nodes_refactor.py`：`test_sampling_node_has_scrubber`（抽帧滑条预览）、
  `test_frame_trim_chain_clamped_to_upstream_window`（截取串行合成窗口钳制 → 30 帧）、
  `test_sequence_trim_node_registered_and_panel` + `test_sequence_trim_slices_and_validates`
  （序列截取：int 起始/结束帧、[start, end) 半开区间、数值防呆四类报错）、
  `test_binarize_grayscale_contrast_nodes`（二值化阈值滑条/灰度化/对比度调整）、
  `test_image_sequence_input_allows_single_image`（单张非序列图片 → 单帧序列）、
  `test_gif_export_preview_1to1`（GIF 合成预览框与 1:1 查看节点一致）、
  `test_color_depth_enablement_disabled`（黑白/固定色板时颜色数置灰、非图案时阈值图/
  均匀色阶置灰）、`test_color_depth_bw_keeps_alpha_and_all_dithers`（黑白 × 四种仿色：
  RGB ⊆ 纯黑白 + 半透明/全透明 alpha 保留）；`test_color_depth_grayscale_and_bw`
  的黑白断言升级为「输出 RGB ⊆ {(0,0,0),(255,255,255)}」；
  `test_sequence_processing_category_is_separate`（序列往复/序列截取/抽帧独立为
  「序列处理」分类）、`test_gif_export_params_slimmed` 断言帧速/尺寸%/透明预览
  三个参数（无优化参数，按输入原样合成，见 ADR-0077）。
- `test_settings.py`：`SettingsManager` 默认值（深色主题/曲线连线/网格线背景）与
  文件落盘、读写往返（模拟重启重新构造管理器）、非法值回退默认、重置；
  `apply_theme` 按设置应用主题（Fusion + 浅色/深色/跟随系统映射）；`MainWindow`
  启动时按设置恢复连线样式/背景网格、工具栏「连线样式」「背景网格」切换后自动保存
  到设置、「设置」按钮存在、`_apply_view_settings` 重应用；`SettingsDialog` 固定尺寸
  （440×340）/模态、QTabWidget 含「设置」「关于」两页、主题下拉 [浅色, 深色, 跟随
  系统]（变更即时保存并应用）、「重置设置」恢复默认并发出 `reset_requested`。
- 其余 `test_align_and_alpha_nodes.py`、`test_backdrop.py`、
  `test_channel_merge_and_transparent_bg.py`、`test_crop_overlay.py`、
  `test_new_sequence_nodes.py`、`test_scrub_and_progress.py`、`test_async_proto.py`、
  `test_menubar_layout.py`、`test_worker_watchdog.py`：对齐/alpha、背景、通道合并与
  透明背景、可视化裁剪（红线拖拽、`send_mouse` 辅助）、新序列节点、抽帧滑条与
  进度、QtAsyncio 迁移原型（3→1 合并计划端到端/取消/超时）、菜单栏与 TOOLBAR
  解耦、异步看门狗与取消。

## 手动冒烟

- `PYTHONPATH=src uv run python -m anime_gif_node_studio`（真实窗口；项目为 virtual
  project，无 `anime-gif-node-studio` 命令）。
- `PYTHONPATH=src QT_QPA_PLATFORM=offscreen ./.venv/Scripts/python.exe prototypes/async_smoke.py
  [gif路径]` 与 `prototypes/async_app_smoke.py`（无头端到端）。

## 注意事项

- **Hermes 环境的 `PYTHONPATH` 会把 hermes-agent venv 注入 sys.path**（PIL 等被遮蔽），
  直接运行/自检若出现 wand 原生崩溃或异常，先确认 `sys.path` 中无 `hermes-agent`
  条目；pytest 子进程已显式覆盖 `PYTHONPATH=src`。
- offscreen 字体库**无中文字体**：qtawesome 首次 `icon()` 注册应用字体后中文度量
  坍缩为 0（只影响 offscreen 下的文字宽度测量，真实 Windows 有中文字体不受影响）。
- 视频链路在开发期用 PyAV 现场生成 mp4 验证过（未固化为测试文件）；GIF 链路依赖
  本机 ImageMagick（`--test` 初始化会探测运行时，Wand 不可用不阻塞启动，仅在真正
  GIF 操作时报错）。
