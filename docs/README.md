# Anime GIF Node Studio — 文档中心

> 面向后续开发/复盘的完整技术文档。本文档集由单文件 `docs/TECHNICAL.md` 重构而来：
> 按主题拆分为独立页面，决策历史按时间线整理为 ADR（架构决策记录）式条目，
> 全部交叉引用改为相对链接。本文档即**总目录**。

- 项目入口（运行 / 基本操作 / 快速架构）：[项目根 README](../README.md)
- 文档集版本：2026-08（与代码同步维护）

## 目录

### 1. 项目概览与架构

| 页面 | 内容 | 原文档 |
|---|---|---|
| [项目概览](overview.md) | 用途、技术栈、模块职责一览 | §1 |
| [架构分层](architecture.md) | 分层职责与设计原则 | §2 |
| [数据模型](data-model.md) | `MediaManifest` / `SequenceArtifact` / `CropSpec` | §4 |
| [执行链路](execution-pipeline.md) | 执行计划、工作线程、脏传播、失败与缓存清理 | §9 |

### 2. 机制与设计要点

| 页面 | 内容 | 原文档 |
|---|---|---|
| [节点体系约定](node-conventions.md) | 构造注入声明、注册表、族基类（用户强制约定） | §3 |
| [预览机制](preview.md) | 清单携带预览图、链式预览、帧滑条、1:1 查看 | §5 |
| [规格合成语义](spec-composition.md) | 裁剪/截取链式「合成」而非「替换」（重要修正） | §6 |
| [NodeGraphQt 显示层修复](nodegraphqt-fixes.md) | `StudioNodeItem` 标题撑宽 / widget 居中 | §7 |
| [元数据展示规则](metadata.md) | `media_info.describe_output` 探测与格式化 | §8 |

### 3. 决策记录（复盘时间线）

92 条关键决策按时间线整理，每条一个锚点小节，可被其它页面直接链接：

- [决策记录总览](decisions/README.md)
  - ADR-0001–ADR-0017：架构地基与 GIF/仿色后端成型
  - ADR-0018–ADR-0033：分析节点、预览细化、UI 交互、日志
  - ADR-0034–ADR-0081：2026-08 密集迭代
  - ADR-0082–ADR-0091：预览高 DPI 修复
  - ADR-0092–ADR-0099：动效处理节点

> 其它页面中的「§10 第 N 条」一律对应「关键决策 #N」。

### 4. 质量与发布

| 页面 | 内容 | 原文档 |
|---|---|---|
| [已知限制与改进方向](limitations.md) | 边界、遗留问题、候选改进 | §11 |
| [验证方式](testing.md) | 测试清单、回归项、离屏注意点 | §12 |
| [发行打包](packaging.md) | ImageMagick 运行时清单、Nuitka standalone | §13 |

### 5. 参考

| 页面 | 内容 | 原文档 |
|---|---|---|
| [节点清单](node-list.md) | 41 个节点（`NODE_CLASSES` 顺序） | 附录 |
| [运存缓存可行性评估](research/memory-cache-evaluation.md) | 中间产物磁盘缓存改运存的收益/风险/分档方案/工作量（未实施） | 2026-08 |
| [缓存管理增强可行性评估](research/cache-management-evaluation.md) | 缓存总大小限制（默认 4G）+ 可调缓存路径的可行性与工作量（已实施，见关键 ADR-0053） | 2026-08 |
| [PS 颜色深度对齐研究存档](research/ps-color-reduction.md) | 已回退实验（调色板先行 / 取色方式）；含 2026-08 黑盒差分结论（libimagequant 已排除、kmeans 家族为对齐最优） | `RESEARCH_PS_COLOR_REDUCTION.md` |
| [gifsicle/pygifsicle 补全性调研存档](research/gifsicle-evaluation.md) | wand 四领域缺口 vs gifsicle 补全（--lossy/-O3/取色/仿色/固定色板）；落地形态 = 「GIF 优化」节点（已实施，见关键 ADR-0078） | 2026-08 |

---

## 文档约定

- **交叉引用**：全部使用相对链接（含锚点）；决策条目链接为
  `decisions/<区间>.md#<条目号>-<标题>`。
- **专有名词**：`代码标识` 用反引号；节点名 / 参数名与代码一致（单一源头
  原则，见关键 ADR-0051）。
- **更新历史**：不再单列「更新记录」章节——git commit 与决策记录
  （decisions/）即完整更新历史。
- **面向 VitePress**：本目录结构（每主题一页、`README.md` 作目录页）可直接作为
  VitePress 的 `docs/` 源目录使用；相对链接与锚点在 VitePress 下自动生效。
