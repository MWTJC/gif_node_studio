# GIF Node Studio — 文档中心

面向开发与维护的完整技术文档：架构、数据模型、节点约定、决策记录、测试与打包说明。本文档即**总目录**。

- 项目入口（运行 / 基本操作 / 特性）：[项目根 README](../README.md)

## 目录

### 0. 使用手册（编写中）

面向使用者的图文教程，后续独立编写；计划篇目（尚未落地，暂不建文件）：

- **概念篇**：GIF / APNG / WebP / PNG 序列与「格式化清单 → 序列图片」的数据关系、透明与量化语义
- **配方篇**：视频转 GIF 基础、录屏优化、绿幕抠像、裁剪与平移滚动、序列处理（截取/剃刀/抽帧）、ICO 制作

### 1. 项目概览与架构

| 页面 | 内容 |
|---|---|
| [项目概览](overview.md) | 用途、技术栈、模块职责一览 |
| [架构分层](architecture.md) | 分层职责、设计原则与分层依赖图 |
| [数据模型](data-model.md) | `MediaManifest` / `SequenceArtifact` / `CropSpec` + 清单→序列→产物流转图 |
| [执行链路](execution-pipeline.md) | 执行计划、工作线程、脏传播、失败与缓存清理（含运行时序图、脏传播流程图） |

### 2. 机制与设计要点

| 页面 | 内容 |
|---|---|
| [节点体系约定](node-conventions.md) | 构造注入声明、注册表、族基类 |
| [新增节点：作者指南](node-authoring-guide.md) | 从设计到收尾的完整操作流程（后端/注册/测试/文档/注意事项） |
| [预览机制](preview.md) | 预览来源决策图、清单携带预览图、链式预览、帧滑条、1:1 查看 |
| [规格合成语义](spec-composition.md) | 裁剪/截取链式「合成」而非「替换」 |
| [元数据展示规则](metadata.md) | `describe_output`（节点自身定义，默认接管）探测与格式化 + `METADATA_SPEC` 空态骨架 |
| [命令行模式（CLI）与方案 JSON 约定](cli.md) | `--cli` 参数/退出码、方案 JSON 最小形态与字段规则、节点目录导出（`--catalog`，ADR-0199）与 LLM 生成方案流程 |

### 3. 决策记录（每条一个文件）

关键决策按时间线整理，每条一个文件 `decisions/NNNN.md`（编号即 ID），可被其它页面直接链接：

- [决策记录总览](decisions/README.md)（按编号索引的单一列表；引用记号 `ADR-NNNN`，如 `ADR-0172`）

### 4. 质量与发布

| 页面 | 内容 |
|---|---|
| [已知限制与改进方向](limitations.md) | 边界、遗留问题、候选改进 |
| [验证方式](testing.md) | 测试清单、回归项、离屏注意点 |
| [发行打包](packaging.md) | ImageMagick / gifsicle 运行时清单、Nuitka standalone |

### 5. 参考

| 页面 | 内容 |
|---|---|
| [节点清单](nodes/README.md) | 67 个节点：总览 + 高频节点参数对照图 + 10 个分类页（`nodes/*.md`，`NodeCategory` 顺序） |
| [运存缓存可行性评估](research/memory-cache-evaluation.md) | 中间产物磁盘缓存改运存的收益/风险/分档方案/工作量 |
| [缓存管理增强可行性评估](research/cache-management-evaluation.md) | 缓存总大小限制 + 可调缓存路径 |
| [PS 颜色深度对齐研究存档](research/ps-color-reduction.md) | 已回退实验；2026-08 黑盒差分结论 |
| [gifsicle/pygifsicle 补全性调研存档](research/gifsicle-evaluation.md) | wand 四领域缺口 vs gifsicle 补全；落地为「GIF 优化」节点 |
| [GIF 生态补全性调研存档](research/gif-ecosystem-evaluation.md) | IM/gifsicle 之外可引入的库与 CLI 全景；落地为「GIF 合成(FFmpeg)」与 WebP/APNG 导出 |
| [源侧伪影调查与候选新节点评估存档](research/gif-source-artifacts-and-node-candidates.md) | 录屏转出 GIF 的振铃白边/软边/抖动杂色实测；12 方案复现结论；空间域算子实测与候选新节点清单 |
| [复合布局可行性 v2 存档](research/compound-layout-feasibility.md) | 智能布局 v2 的算法语义、实测指标与 ADR-0108 败因；v2 已归档（ADR-0151） |
| [复合布局实现方案存档](research/compound-layout-implementation-plan.md) | v2 的落地范围、UI 接线与测试契约；v3 设计参照 |
| [图布局方案评估存档](research/graph-layout-evaluation.md) | 平铺/分层布局方案对比与选型依据（ADR-0108） |
| [图排版算法全景与 Mermaid 引擎对照存档](research/layout-algorithm-landscape.md) | Sugiyama 家族六步标准件、复合图三范式、Mermaid 各引擎学名；v3 选型输入（ADR-0151） |
| [智能布局 v3 设计与原型实测（评审稿）](research/smart-layout-v3-design.md) | 路线 A（全局列网格）实测否决、路线 B 实测数据与目检图；v3 线已由 ADR-0152 取代 |
| [用 py-visactor-elk 替换 compound_layout 的可行性研究](research/elk-migration-feasibility.md) | ELK 移植包保真度实测（与 elkjs 逐坐标一致）、端口序/顶部基准的实现路径与代价、语义代价量化；**ADR-0152 的数字来源**（B 路线经 §12.1 证否） |
| [开放问题调研记录：交互打磨、打包裁剪与方案资源化（2026-12-17）](research/open-issues-2026-12.md) | 7 条开放问题：非法连接前置拦截、导入选中/撤销、布局与选中、Nuitka 裁剪、SmartScreen 与签名/元数据、方案存档资源打包（只调研未改码） |
| [节点库检索调研（2026-12-18）](research/node-library-search.md) | 63 条库按钮全展开的检索问题：同类产品先例、机制路线、落地档位（档位 1 → ADR-0172）；Tab 搜索中文输入法根因 |
| [画布平移交互评估（2026-12-29）](research/canvas-navigation-evaluation.md) | 沿用 NodeGraphQt 内置 Alt+左键 / 中键平移（不做自定义接管）、「自动」改绑 F5：同类先例、现状探针、回退经过（ADR-0175） |
| [节点库拖动添加可行性调研（2026-12-29）](research/drag-add-node-feasibility.md) | 从节点库拖到画布落点添加：NodeGraphQt 自带拖放通道实测、同类产品先例、路线与代价（落地 ADR-0176） |
| [形态学运算节点设计（已落地 ADR-0179，2026-12-30）](research/morphology-ops-design.md) | 现有 `morph_clean` 扩为「形态学运算」：9 种算法（腐蚀/膨胀/开/闭/先开后闭/先闭后开/梯度/白顶帽/黑顶帽）+ 结构元形状下拉、半径 1–3；口径取证、旧存档零迁移、验收断言（未改码） |
| [节点「检索关键词」属性与 Tab 检索改绑设计（已落地 ADR-0180，2026-12-30）](research/node-search-keywords-design.md) | `NodeDefinition.keywords` 检索别名（62 节点一次补齐、标题已含的词不写、指南非必要项）；废弃 Tab 弹窗、Tab 键改绑侧栏检索框并补齐键盘化（↑↓/Enter/Esc）；匹配口径 = 标题+关键词、多词 AND（未改码） |
| [基本图形算法缺口与首批 5 项设计（前 5 项已落地 ADR-0181，2026-12-30）](research/basic-algorithm-gaps.md) | 62 节点盘点后的缺口清单；首批 5 项：高斯模糊 / 混合模式（扩序列叠加）/ 曲线 / 锐化 USM / 高反差保留；其余 12 条待定；实现顺序与验收（未改码） |
| [Tab/检索框回车添加自动连接评估（评估稿，2026-12-30）](research/tab-auto-connect-evaluation.md) | 焦点节点→新节点自动连线的价值判断、严格口径（唯一焦点 + 唯一匹配输出端口 + 首个匹配输入端口）、落位/撤销/Shift+Enter 退路与改动清单（只评估未实现） |
| [曲线画布右键菜单 bug 研究存档（未解决，2026-12-30）](research/curve-right-click-bug.md) | 右键删点仍弹节点菜单：ADR-0183/0184/0185 三版拦截记录、已知事实与下一步排查方向（加日志定位 / 内嵌窗口 eventFilter / context_menu_prompt 短路） |

---

## 文档待办（计划）

- [x] 决策记录拆分为每条一文件（`decisions/NNNN.md`）并改写全库引用（ADR-0155）
- [x] 根 README 改写：Gallery + 节点易用性展示（图位先用文字占位，图由用户添加）
- [ ] `docs/guides/` 使用手册：先概念篇（格式与数据关系），再配方篇
- [x] 机制页 Mermaid 图：`architecture.md` 分层依赖、`execution-pipeline.md` 运行时序 / 脏传播、
      `data-model.md` 清单→序列→产物流转、`preview.md` 预览来源决策图（2026-12-17）
- [x] 节点清单按 9 个分类拆表 + 高频节点参数对照图，并迁入 `docs/nodes/` 子目录（`nodes/README.md` 总览 + 9 个分类页，2026-12-17；顺带补上节点「名称」列，端口列改由 `NodeDefinition` 生成）
- [x] 手动链接/锚点/图片路径检查脚本（不进 CI，不设闸门）：`scripts/check_markdown_links.py`（ADR-0158）
- [x] `nodegraphqt-fixes.md`（历史修复记录，非机制说明页）并入决策记录：`StudioNodeItem` 标题撑宽 / widget 居中 → ADR-0006 正文，proxy 塌缩 → ADR-0159，内嵌下拉框弹出列表飞离 → ADR-0160，「已知边界」→ [已知限制](limitations.md) 第 2 / 19 条；原页删除（2026-12-17）
- [ ] `packaging.md` 的「CI（GitHub Actions）」小节与现状不符：仓内实际是 `.github/workflows/win-release-gitea.yml`（Gitea + goreleaser，tag `v*` 触发）；核对后改写该小节

---

## 文档约定

- **交叉引用**：全部使用相对链接（含锚点）；决策条目链接为
  `decisions/NNNN.md`（编号即文件名，可选 `#dN` 短锚点，如 `decisions/0051.md#d51`）。
- **图片**：放在文档所在目录的 `imgs/` 下（如 `docs/imgs/`、`docs/guides/imgs/`、
  `docs/decisions/imgs/`），用正斜杠相对路径链接（同目录 `imgs/x.png`，子目录 `../imgs/x.png`）。
- **专有名词**：`代码标识` 用反引号；节点名 / 参数名与代码一致（单一源头
  原则，见关键 ADR-0051）。
- **更新历史**：git commit 与决策记录（decisions/）即完整更新历史。
- **面向 VitePress**：本目录结构（每主题一页、`README.md` 作目录页）可直接作为
  VitePress 的 `docs/` 源目录使用；相对链接与锚点在 VitePress 下自动生效。
