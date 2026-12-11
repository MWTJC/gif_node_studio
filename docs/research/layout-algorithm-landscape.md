# 图自动排版算法全景与 Mermaid 引擎对照（2026-11 调研存档）

> 结论先行：本项目（`core/compound_layout.py` + `core/graph_layout.py`）已经站在
> **Sugiyama 分层法 + 复合图分级 + 模型序约束** 三条主线的交叉点上，方向没问题；
> 缺的是分层法里**四件标准件**（model order 破局键、median+transpose 排序、
> Brandes–Köpf 坐标分配、wrapping 参数化），四者都有公开、成熟、可自研移植的解法。
>
> Mermaid 的"多种排版"有明确名字：**4 个引擎**（`elk` 默认 / `dagre` / `cose-bilkent` /
> `tidy-tree`）+ **ELK 内部 7 个可命名算法**（`elk.layered` 默认、`elk.stress`、`elk.force`、
> `elk.mrtree`、`elk.rectpacking`、`elk.box`、`elk.sporeOverlap`）。
>
> 用途：**v3 选型的算法参照**（[决策 #151](../decisions/151-160.md#d151) 要求 v3 决策包含
> "算法选型与代价函数"）。调研时间 2026-11-12，全部一手来源日期见 §5。

---

## 1. 缘起与范围

- [决策 #151](../decisions/151-160.md#d151) 冻结 v2，并规定 v3 必须给出"算法选型与代价函数"；
  本文就是这一步的输入：**外面已经有什么现成算法、各自叫什么、哪些能借、哪些不能借**。
- 前序文档：[复合布局可行性 v2](compound-layout-feasibility.md)（算法语义与实测）、
  [复合布局实现方案](compound-layout-implementation-plan.md)（落地与测试契约）、
  [图布局方案评估](graph-layout-evaluation.md)（平铺版 #108 败因）。
- 两个原始问题：
  1. 目前有哪些排版算法可供参考？
  2. Mermaid 似乎有多种排版算法，其算法有无具体名称？

## 2. 结论速览

1. **Mermaid 的排版有名字**，见 §3：4 个引擎 + ELK 内部 7 个算法，且 **v12.0.0（2026-09-10）
   起默认引擎从 `dagre` 换成 `elk`**。
2. **值得参考的只有三条线**：分层法（Sugiyama 家族）的六个子步骤标准件、复合图分级的三种
   范式、model order / 约束式交互布局（§4）。树布局与力导向对本项目不适用（§7）。
3. **不建议引入外部库**：dagre/ELK 是 JS/Java 且违反零依赖/进程内约束；纯 Python 的
   grandalf 只是 Sugiyama 基础实现（无复合、无锚定、无端口序），换库等于放弃我们三项
   差异化价值（终点锚定 / 端口序 / 组不可分）。
4. **最划算的三条改造**（供 v3 决策取舍，§8）：model order 作破局键 → 根治"带的垂直次序
   呈镜像"；median+transpose 替换纯 barycenter → 交叉更少；wrapping 参数化（目标长宽比）
   → 取代硬编码的列拆分阈值。
5. **同域佐证**：ComfyUI 原生 `arrange()` 也是退化的依赖层级排布（与 NodeGraphQt
   `auto_layout_nodes` 同构），社区插件直接上 dagre + ELK layered；且其 README 明确建议
   **布局前先删掉 group，因为分组会被彻底打散**——这说明"分组语义 vs 全局优化"是本领域的
   公认难点，不是我们选错了路（§6.2）。

## 3. Mermaid 的布局引擎（原始问题 2 的直接答案）

### 3.1 引擎名与学名对照

来源：[Mermaid 官方 Layouts 页](https://mermaid.ai/open-source/config/layouts.html)（v12 文档）。

| Mermaid 里的名字 | 学术名称 | 实现来源 | 说明 |
|---|---|---|---|
| `elk`（**v12 起默认**） | Sugiyama 分层法（layered） | Eclipse ELK `org.eclipse.elk.layered` | 默认即 `elk.layered` |
| `dagre`（v12 前的默认） | Sugiyama 分层法 | dagre.js | 仍可选，`layout: dagre` 可回退旧观感 |
| `cose-bilkent` | Compound Spring Embedder（复合图力导向） | Bilkent i-Vis Lab（Dogrusoz 等 2009） | **mindmap 的默认**；fCoSE 为其加速版 |
| `tidy-tree` | Reingold–Tilford "tidy" 树（Buchheim 线性时间改进） | `@mermaid-js/layout-tidy-tree` | 主要支持 mindmap |

### 3.2 `elk` 内部可选的具体算法

ELK Layered 之外，Mermaid 允许用 `elk.<算法>` 指定具体引擎内算法（官方页面原文列举）：

| 名字 | 学名 / 出处 | 适合 |
|---|---|---|
| `elk.layered`（默认） | Sugiyama 1981 分层法 | DAG / 流程图 / 数据流（本项目同类） |
| `elk.stress` | stress majorization（Gansner 等） | 无方向感的关系图 |
| `elk.force` | Fruchterman–Reingold / Eades 力导向 | 集群自然分组 |
| `elk.mrtree` | 树布局（节点放置基于 Walker） | 严格树 |
| `elk.rectpacking` / `elk.box` | 矩形装箱 | 断开分量打包 |
| `elk.sporeOverlap` | SPOrE 重叠消除 / 压实 | 既有图去重叠 |

> 不是所有图类型都吃这套：sequence / gantt / sankey / pie 等由各自专用渲染布局负责，
> ELK 指令被忽略（draw.io 文档明说）。

### 3.3 版本时间线（为什么值得注意）

| 事件 | 日期 | 依据 |
|---|---|---|
| Mermaid 12.0.0：ELK 打包进主包并**成为默认**（此前需装 `@mermaid-js/layout-elk` 并注册） | 2026-09-10 | GitHub releases |
| `@mermaid-js/layout-tidy-tree` 1.0.1 | 2026-09-18 | 同上 |
| Mermaid 12.3.0 / `@mermaid-js/layout-elk` 1.0.2（当前最新） | 2026-11-03 | 同上 |

**解读**：同为 Sugiyama 家族，dagre 被换成 ELK，说明"基础分层法可用，但端口约束、复合图、
包裹换行这些工程件决定了观感"。这与我们 v2 的短板位置一致——问题不在"用了分层法"，而在
**分组与次序的工程件不齐**。

### 3.4 怎么指定（供比对文档用）

```text
--- config:
  layout: elk
---
flowchart LR
  A --> B
```

回退旧引擎：`layout: dagre`；选 ELK 内其它算法：`layout: elk.stress`。

## 4. 排版算法路线全景

### 4.1 六条路线

| 路线 | 机制 | 代表实现 | 方向保证 | 嵌套分组 | 对本项目 |
|---|---|---|---|---|---|
| **A 分层法** | 去环→分层→链化→层内排序→坐标分配→边路由 | Graphviz dot、ELK Layered、dagre、KLay、yFiles、igraph、grandalf | ✅ 强 | 需专门处理 | **主线，已在其中** |
| **B 树布局** | Reingold–Tilford / Buchheim tidy tree | d3-hierarchy `tree()`、ELK Mr.Tree、G6 compactBox/indented/mindmap | ✅ | 只对纯树 | ❌ 多输入汇合不是树 |
| **C 力导向 / 弹簧** | FR、Eades、ForceAtlas2、stress majorization、CoSE/fCoSE | Cytoscape、G6、ELK Force/Stress | ❌ | CoSE/fCoSE 支持 | ❌ 方向不可预测 |
| **D 正交 / 拓扑-形状-度量** | 端口约束、Tamassia TSM、libavoid 正交布线 | KLay、libavoid、GoJS | 部分 | 支持 | 端口序已具备；布线归 NodeGraphQt |
| **E 矩形装箱 / 分量打包** | squarify、rectpacking、DisCo | ELK Box/RectPacking/DisCo、treemap | — | 组件级 | ✅ `_squarify_layers` 属此族 |
| **F 复合图分级** | 递归 cluster / 单次含子层 / 组=超节点 | Graphviz clusterrank、ELK hierarchyHandling、G6 combo-combined、dagre nesting-graph | 视实现 | ✅ 本体 | ✅ **v2 核心，v3 保底** |
| **G 交互 / 约束 / 模型序** | 固定节点、model order、约束求解 | ELK `INTERACTIVE` layering、Klay 约束、ELK model order | 由约束保证 | 支持 | ✅ **对应"终点锚定 + 端口序"** |

### 4.2 分层法的六个子步骤与可选算法

这是本文最实用的一张表——**每一步都有可命名的成熟算法**，也是我们缺件的定位依据。

| 步骤 | 可选算法 | 出处 / 默认 |
|---|---|---|
| ① 去环 | greedy（Eades / di Battista）、DFS（Gansner）、`greedy-fas` | ELK `cycleBreaking=GREEDY`；dagre `lib/greedy-fas.ts` |
| ② 分层 | `LONGEST_PATH`、`LONGEST_PATH_SOURCE`、**`NETWORK_SIMPLEX`**、`COFFMAN_GRAHAM`（宽度受限）、`INTERACTIVE`、`MIN_WIDTH`/`STRETCH_WIDTH` | ELK 默认 `NETWORK_SIMPLEX`；dot 用 network simplex 排秩；**本项目用最长路 + 终点锚定** |
| ③ 长边链化 | dummy 节点（含跨层边拆成链） | 教科书标准做法；dagre `lib/normalize.ts` / `parent-dummy-chains.ts` |
| ④ 层内排序（交叉最小化，NP-hard→启发式） | **barycenter**、**加权 median + local transposition**、layer sweep + greedy switch | dagre `lib/order/barycenter.ts`；**dot 用 median+transpose**；ELK `LAYER_SWEEP` + `greedySwitch`（阈值 40）；**本项目用固定轮次 barycenter** |
| ⑤ 坐标分配 | priority/median 法、**Brandes–Köpf**、network simplex、linear segments | ELK 默认 `BRANDES_KOEPF`；dagre `lib/position/bk.ts`；**BK 有勘误：arXiv:2008.01252** |
| ⑥ 包裹换行 / 分量打包 | wrapping（`SINGLE_EDGE`/`MULTI_EDGE`）+ `CuttingStrategy.MSD` + `AspectRatio`；DisCo / rectpacking | ELK 选项表；**本项目用"合并稀疏层 + 列拆分"** |

```mermaid
flowchart LR
    A["有向图"] --> B["① 去环<br>greedy / DFS"]
    B --> C["② 分层<br>longest-path / network-simplex<br>Coffman–Graham"]
    C --> D["③ 长边链化<br>dummy 节点"]
    D --> E["④ 层内排序<br>barycenter / median+transpose"]
    E --> F["⑤ 坐标分配<br>Brandes–Köpf / network-simplex"]
    F --> G["⑥ 边路由 + 包裹<br>orthogonal / wrapping / 分量打包"]
```

### 4.3 复合图（嵌套分组）的三种范式

| 范式 | 做法 | 代表 | 代价 / 风险 |
|---|---|---|---|
| **A 递归 cluster** | 内层先排 → cluster 收缩为盒子 → 外层再排；cluster 内排秩可递归 | Graphviz dot（`clusterrank`、`newrank=false` 时排秩在 cluster 上递归） | 组间方向靠层分配约束，跨组边需 `lhead/ltail/compound` 表达 |
| **B 单次含子层** | 一次运行覆盖全部层级，层次端口参与布局 | ELK `hierarchyHandling=INCLUDE_CHILDREN` | 复杂且与大量策略互斥；**有已知崩溃**（elk#1192：INCLUDE_CHILDREN + 层次端口 + 跨层边 → IllegalStateException） |
| **C 组 = 超节点** | 组内布局 → 组提升为节点（出边取并集）→ 父级布局 | **本项目 v2**；G6 combo-combined；dagre nesting-graph 同理 | 组内与他人对齐互不知情（**#151 缺陷 1**：跨组级别无法对齐） |

```mermaid
flowchart LR
    subgraph PA["范式 A：递归 cluster"]
        A1["内层先排"] --> A2["cluster 收缩为盒子"] --> A3["外层再排"]
    end
    subgraph PB["范式 B：单次含子层"]
        B1["一次运行覆盖全部层级"] --> B2["层次端口参与布局"]
    end
    subgraph PC["范式 C：组 = 超节点（v2）"]
        C1["组内布局"] --> C2["组提升为节点<br>端口并集"] --> C3["父级布局"]
    end
    PA ~~~ PB
    PB ~~~ PC
```

**ELK 的一手口径（支持我们的路线）**：

- ELK 默认就是 **bottom-up**：*"Compound graphs or hierarchical graphs are laid out
  bottom-up by default. The inner graph of a compound node determines the position of
  hierarchical ports, **which cannot be changed by the parent**."*（ELK 论文 §3）
- 论文同处承认 bottom-up 会造成**端口次序在组内外不一致**从而产生交叉（其 Fig.3a），
  解法是 **model order**（用输入模型顺序当破局键/约束参与排序），而不是改用
  INCLUDE_CHILDREN（复杂且与多数排序策略互斥）。
- 结论：**"分级递归 + 组=超节点"是正统做法**；#108 的病根（组间方向/次序被后置平移破坏）
  与 v2 的缺陷 1（跨组对齐）都属"范式 C 的已知代价"，对应解法分别是"禁止后置平移"
  （v2 已做）与"model order / 全局对齐约束"（v3 待做）。

### 4.4 分量打包

多个不连通的子图必须分开放，否则算法会把它们混排。工业做法是**先分别布局、再做矩形装箱**：
ELK `Box` / `RectPacking` / `DisCo`，或用 squarify 式的递归切分。本项目当前是"分量沿副轴
堆叠 + 主轴居中"（`_connected_components`），属于最简形式；logo.json 只有一个主分量，
短期不构成问题。

## 5. 一手数据（带日期）

| 事实 | 数值 / 原文要点 | 日期 | 来源 |
|---|---|---|---|
| Mermaid ELK 成为默认 | 12.0.0 发布，替代 dagre | 2026-09-10 | GitHub releases API |
| Mermaid 最新版本 | 12.3.0；layout-elk 1.0.2；layout-tidy-tree 1.0.1 | 2026-11-03 / 09-18 | 同上 |
| ELK 最新 | v0.12.1 | 2026-10-28 | ELK releases |
| ELK Layered 默认策略 | layering=`NETWORK_SIMPLEX`、nodePlacement=`BRANDES_KOEPF`、crossing=`LAYER_SWEEP`、cycleBreaking=`GREEDY`、edgeRouting=`ORTHOGONAL`、aspectRatio=1.6 | v0.12 文档 | [ELK Layered reference](https://eclipse.dev/elk/reference/algorithms/org-eclipse-elk-layered.html) |
| ELK 算法总数（可命名） | 21 个（含 Graphviz dot/neato/fdp/twopi/circo 桥） | v0.12 文档 | [ELK Algorithms](https://eclipse.dev/elk/reference/algorithms.html) |
| ELK Layered 选项规模 | 140 个布局选项 | 论文 2023 | [arXiv:2311.00533](https://arxiv.org/html/2311.00533v1) |
| dot 四趟 | ① network simplex 排秩 ② 迭代启发式（权函数 + local transposition）定序 ③ 辅助图排秩定坐标 ④ spline | TSE93 | [Gansner et al.](https://www.graphviz.org/documentation/TSE93.pdf) |
| dagre 最新 | v2.0.0（源码含 `rank/network-simplex`、`order/barycenter`、`position/bk`、`nesting-graph`） | 2025-11-23 | dagre releases + 仓库 tree |
| d3 `tree()` | Reingold–Tilford tidy + Buchheim 线性时间改进 | d3 7.x 文档 | [d3-hierarchy tree](https://d3js.org/d3-hierarchy/tree) |
| BK 原文有缺陷 | 勘误指出两处问题（层内对齐求解） | 2020 | [arXiv:2008.01252](https://arxiv.org/abs/2008.01252) |
| ComfyUI 原生 arrange | 按依赖层级排（`LiteGraph.js` default `arrange()`） | 插件 README | [comfyui-auto-nodes-layout](https://github.com/phineas-pta/comfyui-auto-nodes-layout) |

## 6. 与本项目现状的逐项映射

### 6.1 机制对照

| 本项目机制（代码位置） | 对应学名 / 标准实现 | 差距 | 可借鉴动作 |
|---|---|---|---|
| 终点锚定反向最长路（`_sink_anchored_layers`） | 用户指定层约束集（TSE93 §1.2 的 `S_min/S_max/S_k`）+ priority layering | 无现成库等价物 | 保留；v3 把它写成显式约束表 |
| 扇入钳制 + 端口序（`_apply_port_order`） | **model order**（ELK：作为破局键或约束参与交叉最小化，不只是事后覆盖） | 我们只在锚列事后硬覆盖，其余列无 model order | **改用 model order 参与排序**（根治"带次序镜像"） |
| 固定轮次 barycenter（`_barycenter_order`） | barycenter / median + local transposition / layer sweep | 未做 transpose，未用 median | 加 median+transpose 或 greedy switch（dot/ELK 实测更少交叉） |
| 列内按高度堆叠 + 整列垂直居中（`_assign_columns` / `_pack`） | 坐标分配：Brandes–Köpf（拉直长边） | BK 假设层内是占位序列，我们是"列+打包" | 中等改造；先做"顶对齐 / 相邻贴靠"选项（#151 缺陷 2） |
| 方形化层合并 + 列拆分 + `protected`（`_squarify_layers` / `_split_oversized_columns`） | wrapping（ELK `Graph Wrapping Strategy` + `CuttingStrategy.MSD` + `AspectRatio`）；宽度受限分层 Coffman–Graham | 阈值硬编码，长宽比不可配置 | 把"目标长宽比"提为参数（默认 1.6，与 ELK 一致） |
| 组 = 超节点递归（`_CompoundLayout.run`） | ELK bottom-up（默认）/ Graphviz cluster 递归 / G6 combo | 无跨组对齐（#151 缺陷 1） | model order 或全局带对齐约束（v3 核心议题） |
| 分量沿副轴堆叠（`_connected_components`） | DisCo / rectpacking | 最简形式 | logo 场景暂不需要 |

### 6.2 同域佐证（节点编辑器生态）

| 系统 | 原生自动布局 | 第三方补位 | 启示 |
|---|---|---|---|
| **NodeGraphQt**（本项目框架） | `auto_layout_nodes`：BFS 深度排名 + 同 rank 无排序堆叠（无交叉最小化、无尺寸参与、分量混排） | 无 | 与 ComfyUI 的退化程度**完全同构**，属框架层面的通病 |
| **ComfyUI**（LiteGraph.js） | `arrange()`：按依赖层级 | [comfyui-auto-nodes-layout](https://github.com/phineas-pta/comfyui-auto-nodes-layout)：Dagre + ELK layered；官方讨论 [ComfyUI#1547](https://github.com/Comfy-Org/ComfyUI/discussions/1547) | 同域项目的选择与我们的结论一致（分层法） |
| **Blender** | 只有 Auto-Offset 这类拖拽辅助，**无自动布局** | `nodelayout`、`Node Arrange` 等 add-on 自写 | 主流节点编辑器普遍不内建好布局，自研合理 |
| **React Flow** | 无 | 官方示例并排演示 dagre / d3-hierarchy / elk 三引擎 | 三个引擎对应本文 A / B / A 三路线 |

> ComfyUI 插件的关键一句：建议**应用布局前先删掉 group**，"因为节点会被摆得面目全非"。
> 这与 #108 遇到的冲突同源：**全局几何优化与用户分组语义天然对立**，
> 本项目选择"组为一等公民"是对的，代价是要自己解决跨组对齐（#151 缺陷 1）。

## 7. 明确排除的路线与理由

| 路线 | 排除理由 |
|---|---|
| 树布局（tidy tree / Mr.Tree / compactBox） | 本项目是多输入**汇合** DAG（如 ico合成 7 输入扇入、菱形结构），不是树；树布局会把汇合拆成多份 |
| 力导向（FR / Eades / ForceAtlas2 / stress / CoSE） | 方向不保证、结果不可复现、长边与遮挡难控；编辑器需要"从左到右 = 起点到终点"的硬约束 |
| 正交 / 拓扑-形状-度量（TSM、libavoid） | 面向工程图/电路布线；本项目连线由 NodeGraphQt 管道绘制，布局只要求端点方向单调 |
| 引入 dagre / ELK / yFiles | JS/Java 运行时或商业授权，违反零新增依赖 + 进程内 + 可单测（纯计算无 Qt）约束 |

## 8. 对 v3 的建议（交 v3 决策拍板）

**路线**：继续自研，把分层法的四件标准件按需吸收；不换库。

| 优先级 | 改造 | 预期收益 | 风险 |
|---|---|---|---|
| P1 | **model order 作破局键**（输入/端口顺序参与层内排序，而非仅事后覆盖锚列） | 根治 #151 缺陷 2 前半（带次序镜像）；与 ELK 论文同一解法 | 可能与"手工排布直觉"仍有出入，须目检 |
| P1 | **跨组对齐机制**（组间带对齐约束 / 全局层分配） | 直击 #151 缺陷 1（结构性主因） | v3 的核心工作量 |
| P2 | **median + local transposition** 替换纯 barycenter | 交叉数下降；参数有 dot/ELK 现成经验值 | 排序结果与 v2 不同，需重建回归基线 |
| P2 | **wrapping 参数化**（目标长宽比默认 1.6，保护层仍不拆） | 取代硬编码阈值；方形化更可控 | 与 `protected` 交互需单测 |
| P3 | **Brandes–Köpf 坐标分配**（先按坑勘误版实现） | 长边拉直、阶梯感下降 | 与"列+打包"模型冲突最大，改造量大 |
| P3 | 垂直布局方向（`layout_direction=1`） | 功能补全 | 可与 P1/P2 合并验证（转置即可） |

**否决项（连同理由入档）**：引入 ELK/dagre/grandalf 作为运行时依赖；用 force/stress 作主
布局；用 INCLUDE_CHILDREN 式单次全层级布局（复杂 + 已知崩溃）。

**v3 验收口径补充建议**（在 #151 已定 4 维基础上加两项可计算指标）：

| 维度 | 口径 |
|---|---|
| 交叉数 | 按层统计同层序列的交叉对数（`cross-count`），v2/v3 并对同一批图对照 |
| 带对齐误差 | 跨组同级别节点的 y 偏移中位数（对应 #151 缺陷 1 的可量化形式） |

**交叉验证手段（不引入依赖）**：可离线用 dagre/ELK 跑同一份 `logo.json` 取得"工业参考解"，
把它的交叉数/边长当作对照下界，用来判断我们的启发式还差多少——仅在调研期临时使用，
不进代码、不进依赖。

## 附录 A：术语对照（后续文档统一用词）

| 术语 | 含义 |
|---|---|
| 分层法 / layered / Sugiyama | 把节点按方向分成层，层内排序，再定坐标的框架 |
| barycenter / median | 层内排序的两种重心法：取邻居位置均值 / 中位数（dot 用加权 median） |
| local transposition | 相邻交换局部搜索，dot 用来在 median 之后继续降交叉 |
| network simplex | 在满足最小层间距约束下最小化总边长的最优排秩（dot/ELK 默认） |
| longest-path | 最长路分层（与我们现状一致：简单、快速、边长不最优） |
| Coffman–Graham | 给定最大层宽、最小化层数的经典分层算法（ELK 可选项） |
| dummy node / 链化 | 跨多层的边拆成经由虚拟节点的链，便于排序与布线 |
| Brandes–Köpf | 层内水平坐标分配法，以"拉直长边"为目标（有勘误） |
| wrapping | 图太宽/太高时换行打包（ELK 的 `Graph Wrapping Strategy`） |
| model order | 用输入模型顺序作为排序破局键或约束（ELK 论文 §3） |
| hierarchy handling | 复合图的处理策略：`INHERIT` / `INCLUDE_CHILDREN` / `SEPARATE_CHILDREN`（ELK） |
| compound graph | 允许节点内含子图的图（本项目 backdrop 嵌套即复合图） |

## 9. 来源

- Mermaid 布局引擎（一手，v12 文档）：<https://mermaid.ai/open-source/config/layouts.html>
- Mermaid tidy-tree 配置：<https://mermaid.ai/open-source/config/tidy-tree.html>
- Mermaid releases（12.0.0 / 12.3.0 / layout-elk / layout-tidy-tree 日期）：GitHub API `mermaid-js/mermaid`
- ELK 算法总表（21 个可命名算法）：<https://eclipse.dev/elk/reference/algorithms.html>
- ELK Layered（默认策略与支持特性）：<https://eclipse.dev/elk/reference/algorithms/org-eclipse-elk-layered.html>
- ELK 分层策略枚举：<https://eclipse.dev/elk/reference/options/org-eclipse-elk-layered-layering-strategy.html>
- ELK 节点放置策略枚举（含 `BRANDES_KOEPF` 默认）：<https://eclipse.dev/elk/reference/options/org-eclipse-elk-layered-nodePlacement-strategy.html>
- ELK 复合图处理策略：<https://eclipse.dev/elk/reference/options/org-eclipse-elk-hierarchyHandling.html>
- ELK 论文（复合图 bottom-up、model order、140 选项）：<https://arxiv.org/html/2311.00533v1>
- ELK 已知缺陷（INCLUDE_CHILDREN + 层次端口）：<https://github.com/eclipse-elk/elk/issues/1192>
- Graphviz dot 官方页（`clusterrank` / `newrank` / `lhead` 等属性）：<https://graphviz.org/docs/layouts/dot/>
- Gansner et al., *A Technique for Drawing Directed Graphs*（TSE93，dot 四趟）：<https://www.graphviz.org/documentation/TSE93.pdf>
- Brandes–Köpf 勘误：<https://arxiv.org/abs/2008.01252>
- dagre 源码结构（`rank/network-simplex`、`order/barycenter`、`position/bk`、`nesting-graph`）：<https://github.com/dagrejs/dagre>
- d3-hierarchy `tree()`（Reingold–Tilford + Buchheim）：<https://d3js.org/d3-hierarchy/tree>
- CoSE / fCoSE 复合图弹簧嵌入（Bilkent）：<https://github.com/cytoscape/cytoscape.js-cose-bilkent>、<https://www.npmjs.com/cytoscape-fcose>
- KLay Layered 端口约束分层法（ELK Layered 前身）：<https://www.sciencedirect.com/science/article/abs/pii/S1045926X13000943>
- ComfyUI 自动布局插件（dagre + ELK layered，含"布局前删 group"提示）：<https://github.com/phineas-pta/comfyui-auto-nodes-layout>
- ComfyUI 官方讨论（ELK 原型）：<https://github.com/Comfy-Org/ComfyUI/discussions/1547>
- React Flow 自动布局示例（dagre / d3-hierarchy / elk 三引擎并排）：<https://reactflow.dev/examples/layout/auto-layout>
- AntV Layout 算法集（force / dagre / radial / grid / combo）：<https://github.com/antvis/layout>
