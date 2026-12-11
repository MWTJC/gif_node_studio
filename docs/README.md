# GIF Node Studio — 文档中心

面向开发与维护的完整技术文档：架构、数据模型、节点约定、决策记录、测试与打包说明。本文档即**总目录**。

- 项目入口（运行 / 基本操作 / 特性）：[项目根 README](../README.md)

## 目录

### 1. 项目概览与架构

| 页面 | 内容 |
|---|---|
| [项目概览](overview.md) | 用途、技术栈、模块职责一览 |
| [架构分层](architecture.md) | 分层职责与设计原则 |
| [数据模型](data-model.md) | `MediaManifest` / `SequenceArtifact` / `CropSpec` |
| [执行链路](execution-pipeline.md) | 执行计划、工作线程、脏传播、失败与缓存清理 |

### 2. 机制与设计要点

| 页面 | 内容 |
|---|---|
| [节点体系约定](node-conventions.md) | 构造注入声明、注册表、族基类 |
| [新增节点：作者指南](node-authoring-guide.md) | 从设计到收尾的完整操作流程（后端/注册/测试/文档/注意事项） |
| [预览机制](preview.md) | 清单携带预览图、链式预览、帧滑条、1:1 查看 |
| [规格合成语义](spec-composition.md) | 裁剪/截取链式「合成」而非「替换」 |
| [NodeGraphQt 显示层修复](nodegraphqt-fixes.md) | `StudioNodeItem` 标题撑宽 / widget 居中 |
| [元数据展示规则](metadata.md) | `describe_output`（节点自身定义，默认接管）探测与格式化 + `METADATA_SPEC` 空态骨架 |

### 3. 决策记录（按时间线分卷）

关键决策按时间线整理，每条一个锚点小节，可被其它页面直接链接：

- [决策记录总览](decisions/README.md)
  - [决策 #1–#10](decisions/01-10.md)
  - [决策 #11–#20](decisions/11-20.md)
  - [决策 #21–#30](decisions/21-30.md)
  - [决策 #31–#40](decisions/31-40.md)
  - [决策 #41–#50](decisions/41-50.md)
  - [决策 #51–#60](decisions/51-60.md)
  - [决策 #61–#70](decisions/61-70.md)
  - [决策 #71–#80](decisions/71-80.md)
  - [决策 #81–#90](decisions/81-90.md)
  - [决策 #91–#100](decisions/91-100.md)
  - [决策 #101–#110](decisions/101-110.md)
  - [决策 #111–#120](decisions/111-120.md)
  - [决策 #121–#130](decisions/121-130.md)
  - [决策 #131–#140](decisions/131-140.md)
  - [决策 #141–#150](decisions/141-150.md)
  - [决策 #151–#160](decisions/151-160.md)

### 4. 质量与发布

| 页面 | 内容 |
|---|---|
| [已知限制与改进方向](limitations.md) | 边界、遗留问题、候选改进 |
| [验证方式](testing.md) | 测试清单、回归项、离屏注意点 |
| [发行打包](packaging.md) | ImageMagick / gifsicle 运行时清单、Nuitka standalone |

### 5. 参考

| 页面 | 内容 |
|---|---|
| [节点清单](node-list.md) | 60 个节点（`NODE_CLASSES` 顺序） |
| [运存缓存可行性评估](research/memory-cache-evaluation.md) | 中间产物磁盘缓存改运存的收益/风险/分档方案/工作量 |
| [缓存管理增强可行性评估](research/cache-management-evaluation.md) | 缓存总大小限制 + 可调缓存路径 |
| [PS 颜色深度对齐研究存档](research/ps-color-reduction.md) | 已回退实验；2026-08 黑盒差分结论 |
| [gifsicle/pygifsicle 补全性调研存档](research/gifsicle-evaluation.md) | wand 四领域缺口 vs gifsicle 补全；落地为「GIF 优化」节点 |
| [GIF 生态补全性调研存档](research/gif-ecosystem-evaluation.md) | IM/gifsicle 之外可引入的库与 CLI 全景；落地为「GIF 合成(FFmpeg)」与 WebP/APNG 导出 |
| [源侧伪影调查与候选新节点评估存档](research/gif-source-artifacts-and-node-candidates.md) | 录屏转出 GIF 的振铃白边/软边/抖动杂色实测；12 方案复现结论；空间域算子实测与候选新节点清单 |
| [复合布局可行性 v2 存档](research/compound-layout-feasibility.md) | 智能布局 v2 的算法语义、实测指标与 #108 败因；v2 已归档（决策 #151） |
| [复合布局实现方案存档](research/compound-layout-implementation-plan.md) | v2 的落地范围、UI 接线与测试契约；v3 设计参照 |
| [图布局方案评估存档](research/graph-layout-evaluation.md) | 平铺/分层布局方案对比与选型依据（决策 #108） |
| [图排版算法全景与 Mermaid 引擎对照存档](research/layout-algorithm-landscape.md) | Sugiyama 家族六步标准件、复合图三范式、Mermaid 各引擎学名；v3 选型输入（决策 #151） |
| [智能布局 v3 设计与原型实测（评审稿）](research/smart-layout-v3-design.md) | 路线 A（全局列网格）实测否决、路线 B 实测数据与目检图；v3 线已由决策 #152 取代 |
| [用 py-visactor-elk 替换 compound_layout 的可行性研究](research/elk-migration-feasibility.md) | ELK 移植包保真度实测（与 elkjs 逐坐标一致）、端口序/顶部基准的实现路径与代价、语义代价量化；**决策 #152 的数字来源**（B 路线经 §12.1 证否） |

---

## 文档约定

- **交叉引用**：全部使用相对链接（含锚点）；决策条目链接为
  `decisions/<区间>.md#<条目号>-<标题>`。
- **专有名词**：`代码标识` 用反引号；节点名 / 参数名与代码一致（单一源头
  原则，见[关键决策 #51](decisions/51-60.md#d51)）。
- **更新历史**：git commit 与决策记录（decisions/）即完整更新历史。
- **面向 VitePress**：本目录结构（每主题一页、`README.md` 作目录页）可直接作为
  VitePress 的 `docs/` 源目录使用；相对链接与锚点在 VitePress 下自动生效。
