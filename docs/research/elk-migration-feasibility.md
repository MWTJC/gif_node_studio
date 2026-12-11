# 用 py-visactor-elk 替换 compound_layout 的可行性研究（ADR 素材）

> 状态：**已决策**——用户 2026-12-10 裁定采纳路线 A（全量替换），见
> [决策 #152](../decisions/151-160.md#d152)。本文保留为全部数字的来源；§12 是决策前夜的
> 补充实测（它改写了 §6 的路线取舍：**B 不可行**）。

> 结论性判断以「实测」标注；没有实测支撑的写成「推断」。
> 相关：决策 #108（平铺布局回退）、#151（智能布局 v2 归档）、`research/smart-layout-v3-design.md`（v3 路线 B 评审稿）。

## 0. 要回答的三个问题

1. 引入 `py-visactor-elk`（原生 Python 的 ELK 移植）替换 `core/compound_layout.py`，是否可行？
2. 「终点输入按端口定义序排列」在 ELK 里能不能不靠改第三方代码实现？
3. 「布局以节点顶部（端口偏移）为基准」在 ELK 里怎么表达，代价多大？

**三句话答案**：
1. 可行，复刻保真度经实测确认（与官方 elkjs 0.12.1 逐坐标一致）。
2. 能，且**不需要改 py-visactor-elk**：`considerModelOrder` 系列选项即可，代价是调用侧要按端口序组织 children/edges。
3. 用 `elk.portConstraints=FIXED_POS` + 真实端口坐标，实测顶对齐误差 0px；代价是画布面积 +28%。

---

## 1. 现状（替换对象的行为契约）

`core/compound_layout.py`（v2，现役）+ `core/compound_layout_v3.py`（原型，未接入；已随 #152 退役删除）共同承担 8 条语义（模块 docstring 有完整列表），与本次诉求直接相关的有四条：

| # | 语义 | 实现位置 | 换 ELK 后的对应物 |
|---|---|---|---|
| 1 | 以 EXPORT 终点为锚做**反向最长路分层**，终点直连输入同列 | `_sink_anchored_layers` | ELK 分层（network simplex）+ 层的边界由边拓扑决定；「同列」需靠 dummy/长度约束，ELK 无直接等价 |
| 2 | 终点输入列内次序 = **端口定义序**（语义 > 交叉最小化） | `_apply_port_order` + `sink_input_order` | `considerModelOrder` + children/edges 顺序（见 §4） |
| 3 | 方向性：任意边 `layer(u) < layer(v)`，无同列边 | 构造保证 | ELK layered 天然满足（DAG） |
| 4 | 坐标分配：列内堆叠后**顶对齐**（v2 是整列垂直居中，v3-B 改为顶对齐 + 中位松弛） | `_assign_columns`（v2）/ `_assign_columns_v3`（v3，`ALIGN_TOP`/`ALIGN_MEDIAN`） | `FIXED_POS` 端口位置（见 §5） |

> 注意：v3 的 `ALIGN_TOP` 已经实现「顶对齐 + 相邻贴靠」，但 v3 **未接入 UI**（`smart-layout-v3-design.md`、决策 #151）。本次诉求（顶部基准）在 v3 路线里已有对应物，不是全新需求。

### 1.1 为什么「顶部基准」是个真问题

NodeGraphQt 的端口位置是**相对节点 view 左上角（顶部）**计算的，即 `端口绝对 y = 节点 y + 常量偏移`。而 ELK layered 的节点放置（Brandes-Köpf / linear segments）以**节点矩形中心**为对齐基准。

后果：同一列里高矮不同的节点（本项目常见 265×481、305×431、294×425、1345×1055）若按中心对齐，端口会错开几十到几百像素，连线必然倾斜。实测佐证见 §5（tandem 用例：顶对齐差 0px、中心对齐差 150px）。

---

## 2. 候选实现：py-visactor-elk

| 项 | 实测/核实值 |
|---|---|
| PyPI / import | `py-visactor-elk` / `pyelk`（注意：与另一个同名包 `pyelk` 0.3.0 的 import 名冲突） |
| 版本 | 0.1.4（2026-11-19），首次发布 0.1.0（2026-11-04） |
| 规模 | 196 个 `.py`、45,599 行；镜像 ELK Java 包结构（`algorithms/layered/{cycles_general, self_loops_general, orthogonal_general, routing, loops}`、`rectpacking`、`mrtree`、`radial`、`disco`、`spore`、`metadata/_registration_data` 3.6K 行） |
| 运行时 | 纯 Python ≥3.11，零第三方依赖；不依赖 Node/Java/浏览器；worker 用 `spawn` 子进程，API 为 asyncio |
| 行为基线 | 项目自述固定 `elkjs 0.12.1`；`THIRD_PARTY_NOTICES.md` 记录逐组件移植审批与许可 SHA |
| 注册表 | 实测 `knownLayoutAlgorithms()`=12、`knownLayoutOptions()`=243、`knownLayoutCategories()`=8 |
| 许可 | 原创 MIT **AND** 移植部分 `EPL-2.0 OR GPL-3.0-or-later` **AND** Apache-2.0（GWT Random） |
| 成熟度 | 仓库 2026-11-02 建、16 commits、0 star、单人维护、自述 Beta、「注册数量不等于所有组合均已验证」 |

### 2.1 保真度实测（与官方 elkjs 0.12.1 对照，同一份输入图）

| 场景 | 比对结果 |
|---|---|
| `huge.json` 全图（52 节点 / 10 背景板 / 60 边，`INCLUDE_CHILDREN` + 真实尺寸 + `ORTHOGONAL` + BK） | 节点 52/52 **\|Δ\| = 0.0**，组框 10/10 **\|Δ\| = 0.0**，画布 4408×6365 完全相同 |
| 同图删掉全部背景板（52 节点 / 0 组） | 52/52 **\|Δ\| = 0.0**，画布 3829×6294 完全相同 |
| 7 源→单 sink 端口实验（无端口 / `FIXED_ORDER` / `FIXED_POS` 三配置） | 源节点 y 最大差 **0.000**，sink Δ **0.000** |

**判定**：这是移植（port），不是仿制。浮点逐位一致，独立实现无法做到。

### 2.2 已知缺陷与边界（实测）

- 把 `elk.portConstraints` 误写到 **root** 的 `layoutOptions`（规范位置是节点）时，worker **直接 `WORKER_EXITED` 崩掉**，不是参数校验错误。elkjs 同类误用不会整进程死掉。
- `layered` / `mrtree` / `rectpacking` / `force` 冒烟均出合理坐标；`ports + FIXED_ORDER` / `FIXED_POS` 均可用。
- 大数据量未测（最大样本 52 节点，0.5–1.5 s）。

---

## 3. 几何表现对照（同一张 huge.json）

列按列间距切分（不是 x 取整）；「节点占比」= 节点矩形面积和 / 画布面积。

### 3.1 有背景板（10 组，其中「尺寸源」嵌套在「ico」内）

| 指标 | compound_layout (v2) | py-elk (ELK layered) | mermaid@12 + ELK |
|---|---|---|---|
| 画布 | 5067 × 5743 | 4408 × 6365 | 3859 × 1594 |
| 宽高比 | 0.88 | 0.69 | 2.42 |
| 节点占比 | 24% | 25% | 6%（文本尺寸节点） |
| 列数 | 13 | 13 | 13 |
| 层跨距 平均/最大 | 1.67 / 4 | 1.37 / 3 | 1.58 / 4 |
| 组框占比 | 84% | 82% | — |

### 3.2 删掉全部背景板（52 节点 / 60 边 / 0 组）

| 指标 | compound_layout | py-elk | mermaid@12 + ELK |
|---|---|---|---|
| 画布 | 4288 × 4288 | 3829 × 6294 | 3093 × 1254 |
| 宽高比 | 1.00 | 0.61 | 2.47 |
| 节点占比 | 37% | 29% | 9% |
| 列数 | 11 | 10 | 10 |
| 层跨距 平均/最大 | 1.40 / 5 | 1.07 / 2 | 1.07 / 2 |

**读法**：两者列结构一致（最长路约束同源），差别在「保证 vs 启发」——我们构造保证同列严格对齐、无长边；ELK 用 dummy 节点拆长边（跨距 ≤2）、层内 x 有 BK 带来的 ±10px 抖动。删掉背景板后我们的画布面积降 37%（少了 `nest_inset` 与组内 padding），ELK 只降 14%。

---

## 4. 诉求一：端口定义序 → 连线交叉

### 4.1 ELK 里没有「列内次序 = 端口序」的直接开关

实测结论（`ports_test.py`，7 源 / 高度 300–600 / 单一 7 端口 sink）：

| 配置 | 源节点列内次序 | 说明 |
|---|---|---|
| 无端口 | 逆序（s0 最下） | 交叉最小化的自由结果 |
| `FIXED_ORDER` + `elk.port.index` | **与无端口完全相同（逆序）** | `FIXED_ORDER` 只约束端口在节点边上的次序，**不约束节点之间的次序** |
| `FIXED_POS` + 真实端口坐标 | 正序（s0 最上） | 因为端口位置成为硬约束，节点必须让位给端口 |

即在 ELK 的语义里，端口 index 管的是「边挂在节点哪一侧、什么顺序」，节点在层内的纵向次序仍由交叉最小化决定。

### 4.2 用 model order 可以做到，但选错选项会反噬

在真实图（huge 无组）+ ico合成 8 端口（`FIXED_POS`，端口序 512→16 对应 `elk.port.index` 0..7）上，四组实测：

| 配置 | ico 输入列内 y 序（自上而下） | 等于端口定义序 | 相邻层交叉 | 画布 |
|---|---|---|---|---|
| 基线（无 model order） | 128, 256, 48, 32, 64, 24, 16 | ❌ | **14 / 185 = 7.6%** | 4508 × 6866 |
| `crossingMinimization.forceNodeModelOrder=true` | 256, 128, 64, 48, 32, 24, 16 | ✅ | **59 / 185 = 31.9%** | 4528 × 10705 |
| `considerModelOrder.strategy=NODES_AND_EDGES` + `crossingMinimization.semiInteractive=true` | 256, 128, 64, 48, 32, 24, 16 | ✅ | **10 / 185 = 5.4%** | 4508 × 6343 |
| 同上选项，但 `children` **未**按端口序组织 | 256, 128, 48, 32, 64, 24, 16 | ❌ | — | — |

**关键判断**：
- 选项与数据顺序**缺一不可**：`considerModelOrder` 只在 children/edges 的出现顺序里找依据，不重排数据则选项形同虚设（见上表最后一行）。
- `forceNodeModelOrder` 是**全局硬约束**——它禁掉了所有层的交叉最小化，结果总体交叉暴涨 321%、画布高度 +56%。不能用于「终点语义优先」，因为我们只要求终点输入列保序，其余层仍应最小化交叉。
- `considerModelOrder`（NODES_AND_EDGES + semiInteractive）既满足端口序，又把交叉从 7.6% 压到 5.4%（比基线更好）。**这是推荐配置。**
- 前提：`children` 与 `edges` 的**出现顺序必须按端口定义序**，model order 才有依据可循；否则选项无效。

### 4.3 需要改 py-visactor-elk 吗？

**不需要。** 上述三点（端口序、交叉、顶部基准）全部落在 ELK 原生选项 + 调用侧数据构造上，py-elk 已忠实实现（与 elkjs 逐位一致，见 §2.1）。需要改的是**调用方**：
1. 从节点实例采集真实端口坐标（`input_ports()` 定义序 + 视图偏移）；
2. 构造 ELK JSON 时按端口序排序 children/edges；
3. 选项映射表（`elk.portConstraints`、`considerModelOrder`、`elk.alignment` 等）；
4. 结果回灌（节点 x/y、背景板矩形）。

> 唯一可能需要「动第三方」的情形：若后续要对 `FIXED_POS` 不支持的元素（如旧存档缺端口坐标）做降级，或要在 py-elk 内部加日志。当前诉求不需要。

---

## 5. 诉求二：以节点顶部为基准

### 5.1 做法：端口即基准

`elk.portConstraints=FIXED_POS` 时，端口坐标（相对节点左上角）由调用方给定，ELK 必须让节点去迁就端口。因为本项目所有端口 offset 都是「顶部 + 常量」，等价于**顶对齐**。

实测（`port_real.py` tandem 用例，a：200×300、b：300×600，两者端口都在 y=26）：

```
a.y = 12.0   b.y = 12.0
顶部差 0.0px | 中心差 150.0px → 顶对齐
```

同一实验的 7 源扇入用例里，源节点 y 随端口绝对 y 单调递增（38 → 2828），即布局基准是端口而非中心。

### 5.2 代价

| 配置 | 画布 | 面积 |
|---|---|---|
| 无端口（连节点） | 3829 × 6294 | 24.1 M px² |
| `FIXED_POS` 真实端口 | 4508 × 6866 | 30.9 M px²（**+28%**） |

原因：端口位置成为硬约束后，节点不能再自由上下滑动去压缩空白，ELK 只能拉大层内间距。

### 5.3 端口坐标从哪里来（推断，需 UI 侧验证）

```python
# 相对节点左上角；NodeGraphQt 中端口 pos 即相对顶部
for port in node.input_ports():
    rel = port.view.scenePos() - node.view.scenePos()
```

风险：`scenePos()` 在缩放/折叠状态下可能含视图变换；需在离屏测试里对 `view.transform()` 做归一化。旧存档（未打开过视图）拿不到精确端口坐标，需要回落（用 `NODE_DEFINITION` 的端口序 + 常量偏移估算）。

---

## 6. 集成方案草案（三条路线，供 ADR 取舍）

| 路线 | 做法 | 优点 | 代价/风险 |
|---|---|---|---|
| **A 全量替换** | 删除 `compound_layout*`，`layout_graph_smart` 直接调 py-elk | 语义最干净、单一实现、吃下 ELK 全部算法 | 45K 行第三方 + 许可；组框语义要重做（存档框内边距不再由算法派生）；画布膨胀 28%；Nuitka 打包与 worker 未验证；失去 v3 的 model order（存档 y 序）保真 |
| **B 混合（❌ 不可行，见 §12）** | ELK 只做**分层 + 层分配**，列内次序/坐标/组块打包仍用 v3 的标准件 | — | **ELK 不接受分层输入**：`layerId` 只读、`layerConstraint` 只能钉首尾（§12.1） |
| **C 只做参照** | 不接入运行时，用 py-elk 做回归 oracle | 零风险，可验证自研布局的列结构是否离谱 | 不解决「现有算法存在问题」这个出发点 |

> 原「倾向 B」的理由（画布紧 10–30%、v3 的顶对齐偏好 ELK 给不出）**已被 §12.1 的 API 事实
> 否决**：B 不是代价高，而是做不到。决策 #152 因此走 A，并把 v3 的两条价值主张（同列、带
> 次序保真）列为明确放弃项。


---

## 7. 风险清单

| # | 风险 | 依据 | 缓解 |
|---|---|---|---|
| R1 | 许可：移植代码为 EPL-2.0（弱 copyleft，文件级） | `THIRD_PARTY_NOTICES.md`、pyproject SPDX | 若分发 Nuitka standalone：保留 NOTICE、不修改 EPL 文件即可；如需改，改动部分需以 EPL 公开 |
| R2 | 维护风险：0 star / 单人 / 2026-11 起 / Beta | GitHub API 实测 | 锁定 `0.1.4`，vendor 一份到仓库，自行可修 |
| R3 | 打包：worker 用 `spawn` 子进程 | README | Nuitka standalone 需验证 multiprocessing 冻结配置（**未验证**） |
| R4 | 稳定性：参数误用导致 worker 崩溃 | 实测（root 级 portConstraints） | 调用侧做图校验；捕获 `WorkerExecutionError` 回落旧布局 |
| R5 | 确定性：ELK 有 `randomSeed` | ELK 文档 | 显式固定 `elk.randomSeed`，同输入两次比对坐标 |
| R6 | 画布膨胀 28%（顶部基准的代价） | §5.2 | 若不可接受，走混合路线 B |
| R7 | 旧存档无端口坐标 | 推断 | 回落常量偏移；或只对 EXPORT 终点启用 `FIXED_POS` |
| R8 | 组框语义变化：ELK 用 `elk.padding`，不再从存档框反推内边距 | §3、`_layout_group` | ADR 需明确「组框尺寸由谁决定」 |

---

## 8. 待 ADR 决策的问题

> 状态：**Q1 / Q2 / Q4 已由 [决策 #152](../decisions/151-160.md#d152) 拍定**（引入；走 A；
> 端口坐标只对需要端口序/顶对齐的节点启用）；Q5 / Q6 / Q7 / Q8 归接线期逐条定，
> Q3 保持「硬约束」不变。

- **Q1** 是否引入 `py-visactor-elk` 作为运行时依赖（纯 Python、45K 行、EPL-2.0 混合许可）？
- **Q2** 若引入：走 A（全量替换）/ B（只借分层，坐标仍自研）/ C（仅参照）？
- **Q3** 「终点输入列内次序 = 端口定义序」是否继续作为**硬约束**（现状语义），还是降级为 `considerModelOrder` 的软偏好？
- **Q4** 端口坐标采集：全节点启用 `FIXED_POS`，还是只对 EXPORT 终点启用（其余连节点，省 28% 膨胀）？
- **Q5** 组框尺寸：沿用 ELK 的 `elk.padding`，还是布局后按存档框内边距重设（现状）？
- **Q6** model order 依据冲突时谁优先：端口定义序（终端语义）还是存档 y 序（用户手排意图，v3 的做法）？
- **Q7** 版本锁定与升级策略：`py-visactor-elk==0.1.4` 固定 + 本地 vendor，还是跟随上游？
- **Q8** 回退路径：`compound_layout` 保留为可选后端（开关/环境变量），还是直接删除？

---

## 9. 验收标准（建议写进 ADR）

| 项 | 判据 | 现状基线 |
|---|---|---|
| 端口序 | 所有 EXPORT 终点的直连输入，列内 y 序 == `input_ports()` 定义序（100% 命中） | v2 由 `_apply_port_order` 保证；实测 `huge.json` 的 ico合成 7 个直连输入中 6 个严格同列且次序符合定义序，第 7 个（`A通道合并 2`，扇出到 4 个下游）按最长路被推到前一列 |
| 顶部基准 | 同列相邻节点「端口绝对 y 差 == 端口偏移差」 | v3 `ALIGN_TOP` 满足；v2 为中心对齐 |
| 交叉 | `considerModelOrder` 方案相邻层交叉率 ≤ 基线 | 基线 7.6%，该方案 5.4% |
| 无遮挡 | 任意两节点矩形不相交；背景框完整包含成员 | v2 构造保证 |
| 方向性 | 任意边 `layer(u) < layer(v)` | v2/v3 构造保证 |
| 确定性 | 同输入两次布局逐坐标一致 | 需固定 `elk.randomSeed` |
| 性能 | 52 节点 < 3 s（含 worker 冷启动） | 实测 0.5–1.5 s |
| 打包 | Nuitka standalone 下 worker 可启动 | **未验证**（按用户 2026-12-10 裁定，本项**移出验收**，列为发版前独立事项） |


---

## 10. 复现路径（本文所有数字的来源）

```bash
# 1) ELK 移植包
cd <scratch>/elk_research
uv venv --python 3.11 .venv
uv pip install --python .venv/Scripts/python.exe py-visactor-elk==0.1.4

# 2) 与官方 elkjs 对照（需 node）
cd jscheck && npm install elkjs@0.12.1

# 3) 主脚本
.venv/Scripts/python.exe elk_run.py  <layout.json> huge_elk.json   # 整图布局
.venv/Scripts/python.exe ports_test.py  fixedpos ports_fixedpos.json  # 端口约束三配置
.venv/Scripts/python.exe port_real.py                            # 顶对齐 + 真实图端口序
.venv/Scripts/python.exe model_order.py consider                 # model order 选项对比
.venv/Scripts/python.exe crossing.py                             # 交叉数统计
```

图源：`samples/huge.json`（52 节点 / 10 背景板 / 60 边 / 2 个 EXPORT 终点）。nodegraph json → `.mmd` + 对照坐标的生成器在 `.tmp/mermaid/gen.py`（`gen.py <json> <outdir> [nogroups]`）。

实验脚本已随本文档落到仓库 `.tmp/elk-research/`（`elk_run.py`、`ports_test.py`、`port_real.py`、`model_order.py`、`crossing.py`、`jscheck` 侧的 `dump.js`/`ports.js`/`mo.js`）；`.tmp/` 不入版本库，若 ADR 决定长期保留对照能力，须移入 `scripts/`（按项目惯例：独立入口 + 使用手册，不接 CI）。

---

## 11. 尚未验证（下个会话要补的）

1. Nuitka standalone 打包下 `spawn` worker 是否可用（R3）。
2. 端口坐标采集在离屏/缩放视图下的精确性（§5.3）。
3. 更大规模图（>200 节点）的性能与内存。
4. `FIXED_POS` 与背景板（`INCLUDE_CHILDREN`）同时启用时的交互行为（本次端口实验均在无组图上做）。
5. 垂直方向（`elk.direction=DOWN`）下「左边界基准」是否与顶部基准对称成立。
6. py-elk 在 `considerModelOrder` 下与 elkjs 的逐位一致性（本次只对 base/force/consider 的**次序**做了断言，未做逐坐标比对）。

---

## 12. 补充实测（决策前夜 2026-12-10，本节改写 §6 的路线取舍）

探针：`probe2.py` / `probe4.py` / `probe5.py`（scratch，不入库；图源同 §10）。图：`huge.json`
无组（52 节点 / 60 边）与有组（52 节点 / 10 组 / 60 边）两个变体。

### 12.1 路线 B 不可行：ELK 不接受分层输入

| 选项 | 官方原文 / 取值 | 结论 |
|---|---|---|
| `elk.layered.layering.layerId` | 「Layer identifier that **was calculated** by ELK Layered ... This option is **not usable as an input**」 | 只能读，不能钉 |
| `elk.layered.layering.layerConstraint` | `NONE / FIRST / FIRST_SEPARATE / LAST / LAST_SEPARATE` | 只能钉首尾层 |
| `elk.layered.priority.direction` | 「evaluated during the **cycle breaking** phase」 | 不参与分层 |

所以「ELK 只负责分层、坐标/打包自研」无法实现：外部算好的层号喂不进去。路线只剩
**A 全量** 或 **C 参照**；#152 选 A。

### 12.2 「顶部基准」只有 `FIXED_POS` 一条路（`bk.fixedAlignment` 被证否）

`huge.json` 无组：

| 变体 | 画布 | 链式边 Δy 中位/最大 | 完全顶对齐(<1px) |
|---|---|---|---|
| base | 3841 × 6306 | 43 / 84 | 0/7 |
| `bk.fixedAlignment=LEFTUP`（+ 每节点 `elk.alignment=TOP`） | 3841 × 7204（高 +14%） | 43 / 84 | 0/7 |
| `portConstraints=FIXED_POS` + 真实端口坐标（每节点单端口） | 3911 × 6813（高 +8%、宽 +1.8%） | **0 / 0** | **7/7** |
| 上两者叠加 | 3911 × 6813 | 0 / 0 | 7/7 |

- `leftup` / `elk.alignment=TOP` **对链式边的 y 差毫无影响**，只是把画布撑高；
- §5.2 的 **+28%** 是「一个节点摊开 7 个端口」的上界；每节点只挂 1 个端口时膨胀只有 **+8%**。
  接线时按「只需要端口序/顶对齐的节点才给端口」可把代价压到这一档。

### 12.3 语义代价量化（`huge.json` 有组 10 个）

| 变体 | 画布 | 终点直连输入同列率 | 顶层带次序 = 存档 y 序 |
|---|---|---|---|
| base | 4420 × 6377 | 4/7（57%） | 1/10 |
| FIXED_POS 端口 | 4500 × 6298 | 4/7（57%） | 2/10 |
| + `considerModelOrder` + children 按存档 y 序 | 4420 × 6227 | 4/7（57%） | 3/10 |
| 参照：v2（§9 基线） | 5067 × 5743 | **6/7（86%）** | v2 在 logo 上全错位 |
| 参照：v3-B（logo） | — | 100%（构造保证） | **6/6** |

「同列率」的缺口与端口序无关：§9 已记 v2 的第 7 个输入（`A通道合并 2`，扇出到 4 个下游）
会被最长路推到前一列，ELK 则在 7 个里推走 3 个。

### 12.4 「反向边 + x 镜像」复现反向最长路，仍不恢复同列

把全部边反向、`layering.strategy=LONGEST_PATH`（或 `NETWORK_SIMPLEX`）布局后镜像 x：

| 策略 | 方向违例 | 同列率 | 列数 |
|---|---|---|---|
| LONGEST_PATH | 0 | 4/7（57%） | 19 |
| NETWORK_SIMPLEX | 0 | 4/7（57%） | 28 |

原因不是分层方向：一个「既喂终点、又喂其他下游」的节点在 DAG 里只有唯一层位，要它同时落
在终点前一列，必须在分层之后**强制**该列（v2 的 `_apply_port_order` + 保护层做法），
这已属于自研范畴。**结论：A 拿不到 #151 缺陷 2/缺陷 4 的缓解手段，降级是决策而非疏漏**
（见 #152 决策 3）。

