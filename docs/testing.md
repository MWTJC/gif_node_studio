# 验证方式

测试代码守护**功能、性能与兼容性**：程序能否启动、节点行为是否与文档一致、换一台机器能否
按预期跑起来。每条用例还必须绑定它守护的**决策**（`docs/decisions/`）；外观/UI 形态的设计
细节沉淀在 docs 与源码 docstring/注释中，不固化于测试断言（ADR-0149、ADR-0150）。

## 快速验证

```bash
uv run pytest -q                            # 404 项，单进程：节点语义、布局纯计算、预览播放/限帧、设置与存档、非法连接拦截、导入撤销、打包契约、自检冒烟、数值端口/数值节点、节点库过滤/折叠、节点库拖放添加、测试基建契约
uv run pytest -q -n auto --dist loadfile    # 同上，按文件分片并行（pytest-xdist；本地/CI 推荐）
uv run pytest -q -m "not slow"             # 390 项快回路：跳过 14 条慢测（ADR-0178，约 15 s；加 -n auto --dist loadfile 约 8 s）
```

或直接手工自检（不经 pytest）：

```bash
PYTHONPATH=src QT_QPA_PLATFORM=offscreen uv run python -m gif_node_studio --test
# 期望输出 SMOKE_OK: initialization complete 且退出码 0
```

- `--test` 与生产启动走**完全相同**的初始化路径：日志 → 卡死诊断 → QApplication → 主题 → `MainWindow` 全构造（节点注册表、全部 UI 构建、设置恢复、ImageMagick 运行时探测）。初始化完毕后打印 `SMOKE_OK: initialization complete` 并以 0 退出；任何未捕获异常 → 非 0 退出码。
- 自检使用临时工作区与设置文件（`tempfile.mkdtemp`），不触碰真实 `cache/` 与 `settings.ini`。
- pytest 侧（`tests/test_selftest.py`）以子进程运行 `python -m gif_node_studio --test`（offscreen），断言退出码 0 与 `SMOKE_OK` 标记；子进程环境显式覆盖 `PYTHONPATH=src`。

## 共享 GUI fixture 与并行分片（ADR-0177）

- GUI 脚手架只在 `tests/conftest.py` 一处定义：`qt_app`（session，进程唯一离屏 QApplication，并统一设 `QT_QPA_PLATFORM=offscreen`）、`settings`（module）、`window`（module 级 MainWindow）、`make_window`（function 级窗口工厂）。测试模块**不要**再自建 `qt_app` fixture，也**不要**直接 `MainWindow(...)`（`tests/test_gui_fixture_conventions.py` 会点出来）。
- 窗口销毁统一走 `conftest.cleanup_window(win)`：清画布 / 预览 / 节点缓存 → 清撤销栈与会话状态 → `worker.shutdown()` → `close()` → `processEvents()` → `shiboken6.delete(win)`（幂等）。不把销毁留给 GC：单进程整跑 50 个 GUI 模块时残留窗口累积，曾在第 178 条构造 MainWindow 时 access violation（改动前稳定复现；落地后单进程连跑 3 次全绿）。
- 并行：`uv run pytest -q -n auto --dist loadfile`（`pytest-xdist`，dev 依赖）。`--dist loadfile` 保证同一文件整组落同一 worker，保护 module 级 fixture；每个 worker 独立进程。CI 的「构建前测试」用同一条命令。

## 重测分层：`slow` marker（ADR-0178）

- 口径：真实外部二进制（ffmpeg 等随包 CLI）、真实时间等待的播放 / 限帧 / 帧钟测试、子进程整启动冒烟才标 `@pytest.mark.slow`；纯计算、数据契约、普通离屏语义 / UI 测试不标。
- 当前 14 条：`test_preview_fps_limit.py` 7 条实时播放 / 帧钟、`test_apng_preview_player.py` 4 条真实播放、`test_gif_duration_analysis.py` 2 条（ffmpeg 导出时长 / 帧元数据诊断）、`test_selftest.py` 整文件（子进程整初始化）。完整清单见 ADR-0178；`tests/test_slow_marker_conventions.py` 核对标记集合与 ADR 表完全一致（多标 / 漏标都报）。
- 用法：本地快回路 `uv run pytest -q -m "not slow"`（+ `-n auto --dist loadfile` 约 8 s）；提交前与 CI 跑全量（不排除 slow）。实测（2026-12-29 单进程）：全量 404 条 32.1 s；`-m "not slow"` 390 条 15.4 s，并行 8.0 s；`-m slow` 14 条 19.0 s。

## 测试与决策绑定（ADR-0150）

- 每条用例声明它守护的决策：`@pytest.mark.decision("146")`（可多个）。整文件同一决策时用
  模块级 `pytestmark = pytest.mark.decision("146")`，个别用例再叠加更具体的编号。
- **没有关联决策的用例应删除**——测试存在的理由就是守住某条决策的契约。
- 用例失败时，失败输出末尾会多出一节「决策关联」：`[决策 #N] 标题 ← docs/decisions/NNNN.md#dN`。
  先看破坏的是哪条决策，再读断言。
- 编号从决策记录解析（`tests/_decision_index.py` 扫描 `docs/decisions/` 下 4 位数字文件名，
  读 `# N. 标题`），写错或不存在的编号由
  `tests/test_decision_binding.py` 与失败输出直接点出。

## 断言口径（ADR-0149）

- **计时类只与本机基准比较**：同进程裸 `QTimer(帧延迟)` 的拍数 × 0.9，或「出帧数 == 帧钟
  `tick_count`」；另留宽松下限（≥20/秒）只抓播放停摆。不写绝对吞吐、不写贴着量化速率的 fps
  区间——Windows 默认定时器粒度 15.625ms 会把 16ms 量化成 31.25ms（ADR-0148 实测）。
- **形态/外观不进断言**：布局类、控件类型、图标、固定像素尺寸一律不测；守真实回归的改相对
  断言（"框尺寸不随素材尺寸变化"），纯形态用例删除。
- **文案断言事实不断言整句**：帧号/数值/哨兵态（清空 ⇒ 不含数字），不钉死措辞。
- **性能断言用确定性契约表达**：调用计数（不再 rglob/stat）、泵动次数、帧钟拍数。
- **数据契约保留**：元数据字段集、空态骨架、端口名映射（防两源漂移）。

## 开发约定

- 功能验证的结论（覆盖点、项数、结果）写入决策记录 / 本文档，成为长期可查的设计沉淀；验证脚本本身是**一次性**的——验证完毕即删除，结论留在文档中。
- 仅保留需要反复使用的脚本（`scripts/` 下的手动对照工具，见下）；一次性验证脚本用完即删。

## 行为细节的去向（不再有测试断言的覆盖点）

- 全部节点行为与参数：`docs/nodes/`（总览 + 10 个分类页）+ 源码节点 class 的 docstring/HELP。
- 设计决策：docs/decisions/。
- 预览/合成语义：docs/preview.md；执行管线：docs/execution-pipeline.md；已知限制：docs/limitations.md；打包：docs/packaging.md。
- 节点库面板与参数面板的视觉形态（列表式按钮、图标、文案排版）：docs/node-authoring-guide.md + ADR-0111。
- 无头自检即上节的 `--test`（`tests/test_selftest.py` 也以子进程跑它）；仓库当前没有额外的无头端到端冒烟脚本（原文档提到的 `prototypes/` 目录已不在仓库中）。

## 手动冒烟

```bash
PYTHONPATH=src uv run python -m gif_node_studio        # 真实窗口
```

## 手动对照工具（不接 CI）

- `scripts/check_markdown_links.py`：文档链接 / 锚点 / 图片路径手动检查（扫描 `README.md`、
  `AGENTS.md` 与 `docs/**/*.md`，不接 CI、不设闸门；有错误退出码 1）。用法：
  `uv run python scripts/check_markdown_links.py`。ADR-0158。

- `scripts/layout_metrics.py`：智能布局 v2 / ELK 后端的同口径指标对照（尺寸、交叉、
  重叠、方向违例、组框重叠、成员逃逸、终点输入列数、带次序命中），可 `--render <目录>`
  追加手排 / v2 / ELK 三张离屏对照图。用途是调 `node_gap` / `layer_gap` 或后续
  `wrapping` 时判断得失；**外观验收仍归目检**（ADR-0152），脚本不给通过/不通过。

  ```bash
  PYTHONPATH= uv run python scripts/layout_metrics.py
  PYTHONPATH= uv run python scripts/layout_metrics.py --preset 超级键.json --render .tmp/lm
  ```

## 注意事项

- **跨机器复测先对齐版本**：`uv run pytest -q --collect-only | tail -1` 的项数即版本证据（本机
  386 项）；未提交的测试文件不会出现在 CI/另一台机器上，报告项数对不上时先查 `git status`。
- offscreen 字体库**无中文字体**：qtawesome 首次 `icon()` 注册应用字体后中文度量坍缩为 0（只影响 offscreen 下的文字宽度测量，真实 Windows 有中文字体不受影响）。
- 视频链路在开发期用 PyAV 现场生成 mp4 验证过（未固化为测试文件）；GIF 链路依赖 ImageMagick 运行时（`--test` 初始化会探测，Wand 不可用不阻塞启动，仅在真正 GIF 操作时报错）。
- 运行前确认 `PYTHONPATH` 未被外部环境注入其它包路径（可能遮蔽本项目依赖，导致 wand/PIL 异常）。
