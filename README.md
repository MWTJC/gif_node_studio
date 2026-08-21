# Anime GIF Node Studio

一个面向动漫/视频片段的节点式 GIF 制作器，使用 **PySide6 + NodeGraphQt + PyAV + Wand（ImageMagick 动态库）**。中间帧始终保存为 RGBA PNG，避免把 GIF 当中间格式导致重复量化和透明度损失。

## 已实现节点

- 输入：视频、连续编号静态图片（也允许单张非序列图片作为单帧序列）、GIF（默认截取第一帧作为预览图；视频元数据含总时长与帧率）
- 预格式化：时间截取（仅支持视频）、帧位截取、**可视化裁剪**（在预览图上直接用鼠标拖动四条红色裁剪线，框外压暗即被裁部分，右下小图实时预览裁剪结果；拖动可整体平移/四角缩放；**纵横比下拉**可锁定裁剪框比例，锁定时拖拽始终维持该比例）
- 格式化：视频使用 PyAV 流式解码（seek 到截取窗口、仅解码窗口内帧、逐帧写盘），GIF 使用 Wand coalesce 完整解包后**原始 RGBA 字节直取**（不再走 PNG 双重编码，实测解包主循环提速约 26 倍），再裁剪、缩放并序列化为 RGBA PNG；预览区可滑动浏览解码出的序列帧
- 序列处理：**序列截取**（起始帧/结束帧 int，数值防呆）、**往复**、**抽帧**（按定义帧速/输出帧速比值取帧，帧滑条预览）、**序列长度统一**（按序列A长度统一序列B，延长方式可选：循环复制/均匀采样，帧滑条预览）
- 一般处理：亮度、饱和度、色相、RGB 色彩平衡、**二值化**（阈值滑条）、**灰度化**、**对比度调整**、**颜色量化节点**（IM 原生 `-quantize/-colors/-treedepth/-dither/-ordered-dither/-posterize`，序列→序列；旧「颜色深度」节点已过时，见 ADR-0076）
- 分析：**gif调色板查看**（GIF 颜色表与元数据一致、序列统计像素，>256 色报错不支持，禁视频）、**图片1:1分辨率查看**（1:1 不缩放，GIF 直接播放动画）、**gif优化分析**（按文件实际存储结构特殊解码，逐帧 1:1 查看帧优化/透明优化的真实形态，存储帧/合成帧对照）、**ico分辨率查看**（把 ico 各分辨率帧合成为 1:1 拼贴图显示）
- 输出：GIF 合成、GIF 优化、ico合成与 PNG 序列输出（GIF 合成 / GIF 优化 / ico合成 均含「导出…」按钮：GIF 合成与 GIF 优化写缓存 preview.gif；ico合成 写缓存 preview.ico，<256 用 32bpp BMP、≥256 用 PNG 的 Vista 式 .ico 容器；合成节点另输出「格式化清单」端口，供 gif优化分析 / ico分辨率查看 使用）

GIF 合成节点仅保留帧速、尺寸百分比——按输入**原样合成**（见 ADR-0077：不做帧优化/透明优化，帧间未变化区域全幅存储；共享调色板量化固定 256 色 + FloydSteinberg，对已仿色的 ≤256 色序列误差为零；颜色数/仿色由上游「颜色量化」节点控制）。运行后写入缓存 GIF，「导出…」按钮弹出保存框（默认 `output.gif`）直接保存缓存结果，预览框按 GIF 原始尺寸 1:1 显示。「颜色量化节点」是序列→序列的独立处理节点（IM 原生特性，见 ADR-0076）：量化色彩空间（-quantize，sRGB 默认/灰度/透明(含Alpha)/Lab/Luv 等）+ 颜色数（-colors 2–256，整条序列共享调色板）+ 树深度（-treedepth）+ 仿色（-dither：扩散/Riemersma/无仿色）+ 有序仿色（-ordered-dither 阈值图+均匀色阶，勾选后仿色置灰）+ 海报化色阶（-posterize）。旧「颜色深度」节点按 PS「存储为 Web 所用格式」语义设计、与 IM 特性差距较大，已标记**过时**（保留仅为旧存档兼容）。「GIF 优化」节点（gifsicle 后处理，见 ADR-0078）对 GIF 合成输出的 GIF 文件做**文件级优化**：优化级别 -O1/-O2/-O3、有损压缩 --lossy 0–200、GIF 级再降色（--colors+--color-method+--dither+--use-colormap 固定色板）、--careful 兼容模式；gifsicle 1.96 随包放于 `runtime/gifsicle/`（CLI 子进程调用，[调研存档](docs/research/gifsicle-evaluation.md)）。GIF 的 LZW 是格式本身的压缩方式，因此没有放置一个虚假的“LZW 优化”开关。

## 运行

前提：已安装 ImageMagick 7 运行时（Wand 通过动态库绑定，**不需要** `magick.exe` CLI）。程序优先使用 `app_root_dir()/runtime/imagemagick/` 目录；未配置时静默回退系统安装的 ImageMagick（wand 沿 PATH / 注册表发现，本机命中 `<programs-dir>\ImageMagick-7.1.2-Q16-HDRI`）。

```bash
cd "<workspace>/anime-gif-node-studio"
uv sync
PYTHONPATH=src uv run python -m anime_gif_node_studio
```

> 项目是 **virtual project（非包）**：`pyproject.toml` 中 `[tool.uv] package = false` 且无
> `[build-system]`，uv 只同步依赖、不把本项目构建/安装为 wheel，因此没有
> `anime-gif-node-studio` 命令，`python -m` 前必须加 `PYTHONPATH=src`（src 布局）。
> PowerShell 写法：`$env:PYTHONPATH="src"; uv run python -m anime_gif_node_studio`。

## 基本操作

1. 从工具栏创建输入节点、预处理节点、格式化节点、处理节点与输出节点。
2. 按端口颜色连接：蓝色为“格式化清单”，橙色为“序列图片”。
3. 单击节点后，在右侧“节点参数”面板编辑参数。
4. 点击“运行至此节点”，软件会按拓扑顺序运行所有未运行/被修改的上游节点。
5. 开启“自动模式”后，修改或连接会运行变动链路。
6. 用“保存预设 / 读取预设”保存与恢复 NodeGraphQt JSON 节点方案；菜单栏「文件 → 导入预设」子菜单列出 `node_presets/` 目录中的全部预设（用户把预设 JSON 放进该目录即可），点击逐个**增量导入**（合并进当前画布，不清空现有节点）。
7. “清理缓存”可删除本软件专用工作区内的中间帧。

新版界面把节点库按输入、预格式化、格式化、序列处理、一般处理、输出分类放在左侧；参数和首帧/GIF 预览直接显示在节点内，右侧仅显示节点介绍与用法。Delete 键或左侧竖向工具栏的“删除”可删除选中节点/连接。数值范围明确的参数使用滑条与数值框同步输入。顶栏「设置」按钮打开设置对话框（固定尺寸，Tab 切换「设置」/「关于」）：颜色主题下拉 [浅色, 深色, 跟随系统]、「重置设置」恢复默认（深色主题 + 网格线背景 + 曲线连线）；「连线样式」「背景网格」由工具栏切换并自动保存（设置文件为软件根目录 `settings.ini`，下次启动恢复）。

从左侧节点库创建节点时，节点会放在当前可见画布的中心附近（每次随机错开
±75% 节点尺寸，避免连续新建多个节点完全重叠），而不是场景原点。右键节点可使用“删除节点”；Delete 键仍作为快捷操作保留。节点内嵌控件显式挂载为节点图元的子项，避免 Qt 6 下代理控件存在却被节点背景遮挡。

媒体处理由单一后台 QThread 串行执行，Qt/NodeGraphQt 对象只在主线程更新；运行中会拒绝重叠任务，以防状态和缓存互相覆盖。节点库底部有一根共用进度条，实时显示当前节点的执行进度（视频解码按帧、GIF 导出按帧/按 ImageMagick 内部进度回调）。

## 架构

源码按子包分层（`src/anime_gif_node_studio/`，2026-08 重构，见关键 ADR-0068）：
- 包根（入口/引导）：`__init__.py`（`main()`）、`__main__.py`（Nuitka 入口）、`app.py`（应用引导）、`splash.py`（启动画面：QSplashScreen + logo.gif 动画，先于其它库加载）、`_nuitka_av_shim.py`（PyAV 打包兼容）
- `core/`（核心基建+领域模型）：`domain.py`（不可变 `MediaManifest` 与磁盘序列 `SequenceArtifact`）、`options.py`（参数选项唯一源头）、`paths.py`（软件根目录）、`logging_setup.py`（日志/卡死诊断）
- `nodes/`（节点类）：`node_base.py`（节点 class 的抽象基类，以及可复用的端口、参数和内嵌面板组件）、`nodes.py`（每种节点一个独立 class；节点 class 自身完整拥有稳定定义（kind、标题、分类、端口、参数）、帮助信息、UI 面板工厂与执行算法。端口与参数一律在各自 class 内声明，不使用模块级共享端口常量；目录与按 `kind` 查找由单一 `NODE_CLASSES` 注册表经 `node_definitions()` / `node_class_by_kind()` / `definition_by_kind()` 派生，不再维护平行全局映射）、`backdrop.py`（项目版背景框）
- `media/`（媒体后端）：`backend.py`（PyAV 流式解码、RGBA PNG 工作流、颜色处理与 Wand GIF 输出；所有长操作均上报进度。序列逐帧 PNG 导出按 `min(8, CPU 核数)` 并行（编码期间 GIL 释放，多核真实并行；流式解码路径用有界信号量限流，不整段缓冲），实测颜色深度节点 1080p 导出提速约 4 倍、PIL 系节点约 3 倍，产物像素与串行完全一致；中间帧/缓存 PNG 取最小压缩级别（`PNG_CACHE_COMPRESS_LEVEL=1`、wand 关闭自适应滤波，零压缩实测因写入 I/O 瓶颈反而更慢））、`media_info.py`（探测与元数据描述）、`imagemagick.py`（ImageMagick 运行时探测）、`sequence.py`（文件名连续数字序列发现）
- `runner/`（执行编排）：`engine.py`（独立可测试的 DAG 脏状态与 run-to 执行语义）、`executors.py`（仅保留按稳定 `kind` 查找节点 class 的兼容适配器，不再包含算法分支）、`async_worker.py`（异步执行 worker）、`async_runner.py`（QtAsyncio 迁移原型）
- `ui/`（UI 适配）：`ui.py`（NodeGraphQt 画布、图执行调度和窗口级交互；不再按节点类型生成布局或分派算法）、`actions.py`（动作定义唯一登记处）、`settings_manager.py`（设置管理器与设置对话框）、`hotkeys/`（画布右键菜单/顶栏共用的 graph 级功能函数）

新增节点时，继承 `StudioNode`（或 `InputNode`、`ManifestNode`、`SequenceNode` 等族基类），在同一个 class 中声明 `DEFINITION`（含输入/输出端口与参数）、`HELP` 与 `execute()`；只有布局确实特殊时才覆写 `create_panel()`。最后将 class 加入 `NODE_CLASSES`，其余目录与按 `kind` 查找会自动派生。

程序仅使用 Wand 绑定 ImageMagick 动态库完成 GIF 解码与导出（不再派生 `magick.exe` 子进程）。`configure_imagemagick()` 只探测 `app_root_dir()/runtime/imagemagick/`（命中后设置 `MAGICK_HOME` / `MAGICK_MODULE_PATH` / `PATH` 前置，并恒设置 `MAGICK_CONFIGURE_PATH`），未命中时静默回退系统 ImageMagick（wand 沿 PATH / 注册表发现）并验证 Wand 可用性；视频链路不依赖 ImageMagick。发行打包时需要随程序携带 ImageMagick 运行时文件，清单见 [docs/packaging.md](docs/packaging.md)。

## 文档

完整技术文档（架构、预览/合成语义、81 条关键决策记录、测试与打包说明）见 **[docs/ 文档中心](docs/README.md)**。

## 测试

```bash
uv run pytest -q
```

测试只验证「程序可运行」：`--test` 自检模式走与生产完全相同的初始化路径（节点注册、
全部 UI 构建、设置恢复、ImageMagick 运行时探测），初始化完毕后自动退出并返回 pass。
各功能与 UI 细节设计见 [docs/testing.md](docs/testing.md) 与源码注释。
