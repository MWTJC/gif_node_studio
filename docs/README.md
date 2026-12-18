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

### 3. 决策记录（每条一个文件）

关键决策按时间线整理，每条一个文件 `decisions/NNNN.md`（编号即 ID），可被其它页面直接链接：

- [决策记录总览](decisions/README.md)
  - [ADR-0001–ADR-0010](decisions/README.md#1-10)
  - [ADR-0011–ADR-0020](decisions/README.md#11-20)
  - [ADR-0021–ADR-0030](decisions/README.md#21-30)
  - [ADR-0031–ADR-0040](decisions/README.md#31-40)
  - [ADR-0041–ADR-0050](decisions/README.md#41-50)
  - [ADR-0051–ADR-0060](decisions/README.md#51-60)
  - [ADR-0061–ADR-0070](decisions/README.md#61-70)
  - [ADR-0071–ADR-0080](decisions/README.md#71-80)
  - [ADR-0081–ADR-0090](decisions/README.md#81-90)
  - [ADR-0091–ADR-0100](decisions/README.md#91-100)
  - [ADR-0101–ADR-0110](decisions/README.md#101-110)
  - [ADR-0111–ADR-0120](decisions/README.md#111-120)
  - [ADR-0121–ADR-0130](decisions/README.md#121-130)
  - [ADR-0131–ADR-0140](decisions/README.md#131-140)
  - [ADR-0141–ADR-0150](decisions/README.md#141-150)
  - [ADR-0151–ADR-0160](decisions/README.md#151-160)
  - [ADR-0161–ADR-0170](decisions/README.md#161-170)
  - [ADR-0171–#180](decisions/README.md#171-180)

### 4. 质量与发布

| 页面 | 内容 |
|---|---|
| [已知限制与改进方向](limitations.md) | 边界、遗留问题、候选改进 |
| [验证方式](testing.md) | 测试清单、回归项、离屏注意点 |
| [发行打包](packaging.md) | ImageMagick / gifsicle 运行时清单、Nuitka standalone |

### 5. 参考

| 页面 | 内容 |
|---|---|
| [节点清单](nodes/README.md) | 62 个节点：总览 + 高频节点参数对照图 + 10 个分类页（`nodes/*.md`，`NodeCategory` 顺序） |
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
