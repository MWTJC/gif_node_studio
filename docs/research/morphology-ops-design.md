# 形态学运算节点设计（评审稿）

> **状态：已落地（2026-12-30，ADR-0179）。**
>
> 需求来源：2026-12-30 用户提出——「添加一种节点，实际原理类似传统图形形态学里的开/闭运算，
> 下拉菜单可选择具体算法（如腐蚀、先开后闭等）」。
>
> 前置：ADR-0138（现有「形态学清理」节点 `morph_clean`：仅开 / 仅闭 /
> 先开后闭 LULU，Diamond 结构元，半径 1–3，带真实素材实测）；
> [源侧伪影调查 §5 / §7 N3](gif-source-artifacts-and-node-candidates.md)（形态学进候选清单的实测依据）；
> 流程与硬约束见 [新增节点：作者指南](../node-authoring-guide.md) 与
> [节点体系约定](../node-conventions.md)。

## 0. 结论速览

- **不新建第二个形态学节点**：把现有 `morph_clean`（形态学清理）扩成通用「形态学运算」——
  `mode` 下拉 3 项 → **9 项**（腐蚀 / 膨胀 / 开 / 闭 / 先开后闭 / 先闭后开 / 形态学梯度 /
  白顶帽 / 黑顶帽），**新增「结构元形状」下拉**（菱形 / 方形 / 八边形），`radius` 仍 1–3。
  `kind`（`morph_clean`）、参数键（`mode` / `radius`）、**旧三项的显示标签原样保留** →
  旧存档零迁移、零语义漂移。
- **算法口径 = 教科书形态学算子**：OpenCV `morphologyEx` 的七项（腐蚀 / 膨胀 / 开 / 闭 / 梯度 /
  白顶帽 / 黑顶帽）+ 顺序算子两种顺序（先开后闭、先闭后开）。**全部命中 ImageMagick 原生方法**
  （`erode` / `dilate` / `open` / `close` / `edge` / `tophat` / `bottom_hat`），不自己写逐像素循环。
- **本期不做**（已否决，见 §6.2）：Intensity 变体（按亮度取整像素颜色）、`thinning` / `thicken` /
  `distance` / `voronoi` / `hit_and_miss`、`smooth`（与先开后闭重复）、`edgein` / `edgeout`、
  圆盘 / 十字 / 环结构元。
- 代价：后端 1 个函数扩分支、`core/options.py` 扩一组 + 新增一组、节点 1 个新参数、
  测试扩 1 个文件、文档 3 处 + 新 ADR。**节点库计数不变**（`NODE_CLASSES` 不变，仍 62 个节点）。
- **拍板记录（2026-12-30）**：扩展既有节点（A）· 标题改「形态学运算」并同步文案（B）· 9 项全要（C）· 半径 1–3（D）——见 §6.1。

## 1. 参考对象与口径（取证）

| 参考 | 它提供什么 | 采信什么 |
|---|---|---|
| [ImageMagick 形态学文档](https://usage.imagemagick.org/morphology/)（官方示例站） | 方法全表与语义：Erode「吃白」、Dilate「扩白」、Open = 先腐蚀后膨胀、Close = 先膨胀后腐蚀、**Smooth = Open 后 Close**、**Edge = 形态学梯度（Dilate − Erode）**、TopHat = 被 Open 移除的像素、BottomHat = 被 Close 加上的像素；Intensity 变体语义；iteration 施加在复合方法的子步骤（`Open:2` = `Erode:2` + `Dilate:2`）；内建核语法 `Label[:radius]`，radius r → 边长 2r+1 的窗口 | 算法定义、IM 方法名、核形状与半径语义、逐通道偏色的官方说明 |
| wand 0.7.2 源码（`.venv/Lib/site-packages/wand/image.py`） | `MORPHOLOGY_METHODS`（IM7 分支共 23 项，含 `erode` / `dilate` / `open` / `close` / `smooth` / `edge` / `edgein` / `edgeout` / `tophat` / `bottom_hat`）；`KERNEL_INFO_TYPES`（全小写核名）；`morphology(method, kernel, iterations, channel)` 签名；method 必须在表内且**小写** | 可用的 IM 方法名与核名；`channel=` 存在但本节点不用（见 §3.1） |
| [OpenCV 形态学教程](https://docs.opencv.org/4.x/d9/d61/tutorial_py_morphological_ops.html) | 工业界标准七项：开 = 先腐蚀后膨胀、闭 = 膨胀后腐蚀、梯度 = 膨胀 − 腐蚀、顶帽 = 原图 − 开、黑帽 = 闭 − 原图；核形状矩形 / 椭圆 / 十字 | 下拉清单以这七项为骨架（用户说的「传统图形形态学」即这套） |
| 项目内 ADR-0138 | `morph_clean` 现有实现与真实素材实测（仅开过冲 6.64→−0.06 级；仅闭 6.64→9.25 级反向加重；LULU 2.24 级） | 现有三项继续作为前三个选项，**默认与实测结论不变** |

**口径结论**：下拉选项按「算子」组织（数学定义唯一），每个算子映射到一个 IM 方法（或两次调用），
`iterations` / `kernel` 的传参与现有代码保持同一公式（§3.3），不引入第二套几何参数。

## 2. 算法清单（`mode` 下拉，9 项）

> 约定：白 = 亮区 / 前景（IM 文档同此约定）；ε = 腐蚀，δ = 膨胀；γ = 开（δ∘ε），φ = 闭（ε∘δ）。
> 前 3 项=现有选项**原样不改**（标签即存档值，见 §4），新项 4–9 追加在后面，**默认仍 `lulu`**。

| 序 | 下拉标签（存档值） | 机器键 | 数学定义 | IM 调用（wand method） | 画面效果（直观） | 证据状态 |
|---|---|---|---|---|---|---|
| 1 | `先开后闭(LULU)` | `lulu` | φ∘γ：开 → 闭 | `open` 后 `close`（IM `smooth` 同义，见 §3.3） | 亮边、暗边一起收拾，最均衡 | **已实测**（ADR-0138）：过冲 6.64→2.24 级、过冲边缘 46.1%、平坦噪声 0.017（三档最低） |
| 2 | `仅开(去亮边)` | `open` | γ = δ∘ε | `open` | 去亮边（白边）最狠；不填暗洞 | **已实测**：过冲 6.64→−0.06 级、过冲边缘 49.5%→11.6%，暗缺口保持暗 |
| 3 | `仅闭(去暗边)` | `close` | φ = ε∘δ | `close` | 填暗缝 / 暗缺口；反向加重白边 | **已实测**：过冲 6.64→9.25 级（加重）、亮场 1 px 暗缺口被填平 |
| 4 | `仅腐蚀(亮区变细)` | `erode` | ε | `erode` | 亮区收细、暗区扩张、细亮线/小亮点消失、暗洞变大 | 未实测（IM 官方语义，推断） |
| 5 | `仅膨胀(亮区变粗)` | `dilate` | δ | `dilate` | 亮区变粗、暗缝/暗洞被填、孤立亮点长大 | 未实测（同上） |
| 6 | `先闭后开(去暗点)` | `close_open` | γ∘φ：闭 → 开 | `close` 后 `open`（IM 无单方法，两次调用） | 与 1 对偶：填暗点 / 暗隙最狠，压亮边力度弱于 1 | 未实测（推断） |
| 7 | `形态学梯度(取轮廓)` | `gradient` | δ − ε | `edge` | **提取类**：轮廓线，黑底；平坦区全黑 | 未实测（IM 文档：Edge = 形态学梯度） |
| 8 | `白顶帽(取亮细节)` | `tophat` | 原图 − γ | `tophat` | **提取类**：被开运算抹掉的亮细结构（细亮线 / 白边 / 亮噪点），黑底 | 未实测 |
| 9 | `黑顶帽(取暗细节)` | `blackhat` | φ − 原图 | `bottom_hat` | **提取类**：被闭运算填掉的暗细结构（暗缺口 / 暗点），黑底 | 未实测 |

标签命名沿用现有「名称(直观效果)」风格；新项未实测，括号里的效果描述按 IM 官方语义写，
实现后由 §5 的合成图断言背书，真实素材数字写入 ADR。

## 3. 语义与陷阱（实现前必须写清的四条）

### 3.1 逐通道方法 vs 强度方法（偏色）

- IM 的 `Erode` / `Dilate` / `Open` / `Close` / `TopHat` / `BottomHat` / `Edge` 都是**通道方法**
  （channel method）：R/G/B 各算各的，官方原话「用在彩色图上会产生偏色（off-color effects），
  它们本是为灰度与二值图设计的」（[IM 文档](https://usage.imagemagick.org/morphology/) §Intensity Variant）。
- 现有 `morph_clean` 走的就是逐通道路径，且已实测逐通道 `open` / `lulu` 对白边清理有效
  （ADR-0138），**本期保持逐通道、零回归**。彩色图上的偏色幅度是已登记风险（§6.3 V2）。
- IM 另有 Intensity 变体（`ErodeIntensity` / `DilateIntensity` / `OpenIntensity` / `CloseIntensity`）：
  按邻域亮度挑整像素、不产生新色，但会忽略 `-channel` 设置。**本期不做**（§6.2）。
- 二值图上的形态学不需要单独模式：通道方法作用在纯黑 / 纯白图上就是经典集合形态学，
  需要二值语义时上游接「二值化」节点即可。

### 3.2 方向表（本族最容易用错的一处）

- 亮语义下：**腐蚀让亮区变小、膨胀让亮区变大**；开 = 先腐蚀后膨胀 → 只削「凸出来的亮细节」（白边）；
  闭 = 先膨胀后腐蚀 → 只填「凹进去的暗细节」（暗缝）。
- 已实测的方向证据（ADR-0138）：`close` 把亮场上 1 px 暗缺口填平、`open` 不动它；
  同一个机制在源侧白边场景里表现为 `close` 反向加重白边（6.64→9.25 级）。
- 两两顺序：`先开后闭` 先削亮细节再填暗细节；`先闭后开` 反过来——去暗点更强、去亮边更弱。
  两者都是「交替顺序滤波」（ASF）的第一步，互不为难，按症状选。
- **提取类三项（7/8/9）不是清理**：输出是黑底上的差值图（梯度 / 亮细节 / 暗细节），
  接下游颜色量化会得到一张黑白蒙版图。help 与文档必须写明，避免当成清理接在主链上。

### 3.3 半径 / 迭代 / 结构元形状的传参公式

- 现有实现（ADR-0138）：`frame.morphology(method=..., kernel="Diamond", iterations=radius)`。
  IM 文档规定复合方法（Open / Close）的 iteration **施加在子步骤**：`Open:2` = `Erode:2` + `Dilate:2`，
  等效把有效结构元放大到半径 2（「same effect as doubling the size of the kernel, though its exact
  shape may not be exactly the same」）——所以「半径」这个标签的语义成立。
- 新形状参数只替换核名，**公式不变**：`kernel="<Shape>"` + `iterations=radius`
  （`<Shape>` ∈ `Diamond` / `Square` / `Octagon`；核名大写走 IM 自带解析路径——wand 的
  `KERNEL_INFO_TYPES` 是全小写，`"Diamond"` 不在其中，会走 `AcquireKernelInfo` 由 IM 解析，
  现有代码已实测可用）。
- **待验证点 V1**：`iterations` 施加在 `edge` / `tophat` / `bottom_hat` 这类 IM 原生复合方法上的
  语义，官方示例页没有明说。实现前用小图探针比对 `iterations=N` 与 `kernel="<Shape>:N"`
  是否等价；不等价就把 7/8/9 三项改成 `kernel=f"{shape}:{radius}"` + `iterations=1` 并记进 ADR。
  基础四项（erode / dilate / open / close）与 `close_open`、`lulu` 照旧走 `iterations=radius`。

### 3.4 结构元形状（新增 `shape` 下拉，3 项）

| 下拉标签 | 机器键 → IM 核名 | 半径 1 的形状 | 特点 |
|---|---|---|---|
| `菱形 Diamond`（默认） | `diamond` → `Diamond` | 中心 + 四邻（Z4，实为十字） | 半径加大才看出菱形；**与现有行为一致**（默认必须选它，否则旧存档结果会变） |
| `方形 Square` | `square` → `Square` | 3×3 八邻域（Z8） | 水平 / 垂直 / 直角方向最强，最常用的核 |
| `八边形 Octagon` | `octagon` → `Octagon` | **与菱形相同**（IM 文档：radius 1 时二者相同） | 半径 ≥2 才与菱形分道；圆滑一点、比圆盘便宜 |

被砍的核（§6.2）：`Disk` 需要浮点半径才有圆盘形状（IM 默认 4.3，文档建议加 0.3–0.5 小数；整数半径 1–3
会退化成单点或带缺口的近似圆）；`Plus` / `Cross` / `Ring` IM 文档明确说是「标记像素」专用的形状核、
不用于常规形态学；`Rectangle` 只是方形变体。

### 3.5 Alpha、边界与产物约定（与现有节点一致）

- Alpha：继续走 `_wand_alpha_safe_filter`（摘出灰度掩码 → 关帧 alpha → 算子 → `copy_alpha` 回填），
  **9 个算法 × 3 个形状都不改 Alpha**（空间算子会连带滤波 Alpha，ADR-0138 实测 60→174，
  所以这条是硬约束，不是优化）。
- 画面边界：IM 默认的 virtual-pixel（边缘复制）行为，不额外处理；不引入新参数。
- 产物：帧数、尺寸、`frame_{index:06d}.png` 命名与 `has_alpha` 不变（§5 断言）。

## 4. 参数、UI 与旧存档兼容

| 项 | 现状（ADR-0138） | 设计 |
|---|---|---|
| `kind` | `morph_clean` | **不变**（存档兼容边界） |
| 标题 | 形态学清理 | **改「形态学运算」**（已拍板 B；`kind` 不变，标题可改——ADR-0055 先例）；help / 节点库说明 / `docs/nodes/sequence.md` 行 / `README.md` 特性词同步改写 |
| `mode` | `ChoiceParam` 3 项，默认 `先开后闭(LULU)` | 扩到 9 项（§2），**旧三项标签与顺序原样保留**，默认不变 |
| `shape`（新增） | — | `ChoiceParam` 3 项（§3.4），默认 `菱形 Diamond`；选项收进 `core/options.py` 唯一源头（如 `MORPH_SHAPE`） |
| `radius` | `IntParam` 1–3，默认 1（滑条 + 数值框） | 不变（已拍板 D） |
| 面板 | `PanelSpec(scrub_frames=True)` | 不变（全是声明驱动，`ui/` 零改动） |
| 图标 | `mdi.vector-square` | 不变 |

**旧存档兼容（三条，均不需迁移代码）**：

1. `mode` 的存档值是**显示标签**；旧三项标签逐字符保留 → 旧存档的值仍在新选项内，
   `sanitize_session_data` 不会回退到默认（若改了标签，「仅开(去亮边)」会被静默改成默认 LULU，
   语义丢——这是本设计保留旧标签的唯一原因）。
2. 新增 `shape` 在旧 `custom` 里不存在 → 走参数默认 `菱形 Diamond`（「新增参数不影响旧存档」，
   ADR-0080）；旧存档读出来结果与现在逐像素一致。
3. `docs/decisions/README.md` 索引与 `docs/nodes/sequence.md` 行同步更新（作者指南 §6 四件套）。

**help 文案草案**（按作者指南「只说输入 → 输出 + 每个参数一句直观效果」，不写公式、不列数学名）：

```
输入图片序列
按结构元处理亮/暗细节（色块交界白边、细碎亮暗点、轮廓）：
算法：先开后闭最均衡；只开最能压掉亮边（白边）；只闭会加重亮边；
      腐蚀让亮区变细、膨胀让亮区变粗、先闭后开去暗点；
      梯度/顶帽/黑帽输出的是提取结果（黑底），不是清理画面
结构元形状：菱形 / 方形 / 八边形（方形更照顾直角，八边形在大半径时更圆滑）
半径：越大作用越强（1–3，默认 1）
输出图片序列
```

## 5. 测试设计与验收标准（实现时逐条落）

新增断言写进 `tests/test_morph_clean_node.py`（该文件已 `pytestmark = pytest.mark.decision("138")`，
新增决策另建 `tests/test_morph_ops.py` 绑定新 ADR 号），沿用既有合成图素材：

- **回归零变化**（硬门槛）：改前用现有代码对 `mode ∈ {lulu, open, close} × radius ∈ {1,2,3}` 的
  `_halo_artifact` / `_notch_artifact` 产物取像素 SHA-256 作基线；改后同输入逐字节一致
  （`shape` 默认 Diamond 路径）。
- **erode / dilate**（新增证据，方向）：
  - `erode`：暗底 1 px 亮线（255）→ 变暗或被吃掉；亮场 1 px 暗缺口 → 暗列从 1 px 变 3 px（半径 1，Diamond）。
  - `dilate`：暗底 1 px 亮线 → 亮列从 1 px 变 3 px；亮场 1 px 暗缺口 → 被填成亮。
  - 二者对 `_notch_artifact` 的作用与 `close` / `open` 的**包含关系**：`dilate` 填缺口 ⊇ `close` 填缺口；
    `erode` 吃亮线 ⊇ `open` 吃亮线（证明复合关系不是并列的四个效果）。
- **close_open**：`_notch_artifact`（亮场暗缺口）被填平（同 `close`），`_halo_artifact`（暗底亮过冲线）
  被抹掉但**平坦区亮度**与 `lulu` 有可断言差异（与 1 的「对偶」关系）。
- **gradient**：`_notch_artifact` 平坦区（远离缺口列）为 0；缺口两侧紧邻列 > 0；
  `_halo_artifact` 边界两侧各 1 列非 0，内部远离边界为 0。
- **tophat**：`_halo_artifact` 的 1 px 过冲亮线（255，宽 1）在 open 下被抹掉 → 顶帽在这列 > 0、
  其余平坦区 = 0；无细结构的平坦图 top-hat 全 0。
- **blackhat**：`_notch_artifact` 的 1 px 暗缺口列 > 0、平坦区 = 0。
- **shape 差异**：对同一素材断言对角偏移 (1,1) 的像素在 `Square` 半径 1 下被改、
  在 `Diamond` 半径 1 下不变；`Octagon` 半径 2 与 `Diamond` 半径 2 在「角距离 2」像素上有差异
  （IM 文档：Octagon r=1 ≡ Diamond，r≥2 才分）。
- **Alpha**：9 算法 × 3 形状，`np.array_equal(after[..., 3], source[..., 3])` 全部为真。
- **报错**：未知 `mode` / 未知 `shape` / `radius=0` → 清晰中文 `ValueError`（沿用现有文案模式）。
- **节点级**：默认 `params == {"mode": "先开后闭(LULU)", "shape": "菱形 Diamond", "radius": 1}`；
  `execute` 链路 label→key→后端 全 9 项映射正确；`morph_clean` 仍解析到 `MorphCleanNode`。
- **旧存档**：`sanitize_session_data` 对 `mode="仅开(去亮边)"` 的会话**不产生** `reset_choices`
  记录（证明旧标签保留有效）；旧存档缺 `shape` 时读出默认 `菱形 Diamond`。
- **真实素材慢测**（`@pytest.mark.slow`，motion.gif 7 采样帧）：新 6 项各跑一次，记录过冲 / 过冲边缘 /
  平坦噪声 / 耗时，写进新 ADR 的数据表（口径与 ADR-0138 相同，便于对照）。

## 6. 拍板结论、已否决与风险

### 6.1 拍板结论（2026-12-30 用户拍板）

| # | 问题 | 结论 | 原推荐与另一条的代价（保留为记录） |
|---|---|---|---|
| A | 扩展现有 `morph_clean`，还是新建节点？ | **扩展**（不新建）：`kind` / 参数键 / 旧三项标签均不变，改为通用「形态学运算」 | 推荐扩展（同族只看算法分支，同「中值去斑」算法下拉，ADR-0137）／新建会让两个节点参数 90% 重叠 |
| B | 标题 | **改「形态学运算」**，并同步改造文案与口径（help / 节点库说明 / `docs/nodes/sequence.md` / `README.md` / `docs/decisions/0138.md` 交叉引用） | 推荐改名（纳入梯度 / 顶帽 / 黑帽后「清理」不再涵盖）；`kind` 不变存档无影响（ADR-0055 先例） |
| C | 算法清单 | **9 项全要**（§2 表） | 推荐全要：7 项是 OpenCV 标准集合 + 两种顺序算子的对偶；提取类三项（梯度 / 白顶帽 / 黑顶帽）保留 |
| D | 半径范围 | **保持 1–3** | 推荐保持（现有实测只覆盖 1–3；形态学耗时随核面积涨，半径 5 是半径 1 的 25 倍核面积） |

**附带需求（同批提出，另立设计）**：节点增加「检索关键词」属性——只记得算法名（如「开闭」）也能搜到节点。
设计见 [节点「检索关键词」属性设计](node-search-keywords-design.md)。

### 6.2 已否决（不进本期）

| 项 | 理由 |
|---|---|
| Intensity 变体（`ErodeIntensity` 等） | 与通道方法并列的第二套语义，若加就是 4×2 的选项爆炸或第二个参数；先看逐通道偏色在真实素材上是否可接受（V2）再议 |
| `smooth` | = Open 后 Close，与现有 `lulu` 同一算子（IM 文档），重复 |
| `edgein` / `edgeout` | 与 `tophat` / `blackhat` / `gradient` 同为提取类变体，属同一族的第三、第四种写法；需要时用「二值化 + 形态学」或后续再加 |
| `thinning` / `thicken` / `hit_and_miss` | 需要模式核（HMT 核不是邻域）、语义是骨架化 / 膨胀命中，面向线条骨架与文字处理，不是本节点「邻域形态学」的主线；且收敛慢（文档：Thicken 骨架要 80 次迭代） |
| `distance` / `voronoi` / `iterative_distance` | 距离变换（测地线 / 距离图），产物是距离灰度图，属分析用途，与清理节点定位不同 |
| `Disk` / `Plus` / `Cross` / `Ring` / `Rectangle` 核 | Disk 需浮点半径（整数 1–3 退化成单点 / 有缺口近似圆）；Plus / Cross / Ring 官方说是标记像素的专用形状核；Rectangle 是方形变体 |

### 6.3 已登记风险（实现时验证）

| # | 风险 | 处置 |
|---|---|---|
| V1 | `iterations` 对 IM 复合方法（`edge` / `tophat` / `bottom_hat`）的语义无官方明文 | 实现前探针比对 `iterations=N` vs `kernel="<Shape>:N"`，按结果二选一并记 ADR |
| V2 | 逐通道 `erode` / `dilate` 在彩色图上的偏色幅度未实测（只有 `open` / `close` 有实测） | 慢测里补 `erode` / `dilate` 的目检与指标；若偏色明显，再评估把 Intensity 变体列为后续项（不阻塞本期） |
| V3 | 提取类三项输出黑底蒙版，可能被误接到主链 | help 明写「输出的是提取结果（黑底），不是清理画面」；`docs/nodes/sequence.md` 行首句写「形态学运算」并点名提取类 |
| V4 | `Octagon` 在半径 1 时等于 `Diamond`，用户会以为没生效 | 文档写明「八边形半径 ≥2 才与菱形不同」（IM 文档）；不额外做 UI 提示 |

## 7. 落地步骤（已拍板，按 [作者指南](../node-authoring-guide.md) §1 顺序）

| 步 | 文件 | 动作 |
|---|---|---|
| 1 | `media/backend_sequence.py` | `morphology_sequence(..., mode, radius, shape="diamond")`：校验 shape（中文报错）→ 核名映射（`diamond`→`Diamond` 等）→ `appliers` 扩 9 项（`gradient`→`edge`、`blackhat`→`bottom_hat`、`close_open`/`lulu` 复合两次调用）→ 全部复用 `_wand_alpha_safe_filter` |
| 2 | `media/backend.py` | 薄转发签名补 `shape` 默认值（ADR-0120，旧调用零改动） |
| 3 | `core/options.py` | `MORPH_MODE` 扩到 9 项（前三项原样、默认不变）；新增 `MORPH_SHAPE` 选项组（唯一源头） |
| 4 | `nodes/sequence_nodes.py` | `MorphCleanNode`：`params` 加 `ChoiceParam("shape", "结构元形状", options=MORPH_SHAPE)`、`execute` 传 `MORPH_SHAPE.key_of(...)`；类 docstring 三行自述与 help 文案同步；标题按拍板结果 |
| 5 | `nodes/registry.py` | 不改（不新增类） |
| 6 | `tests/test_morph_ops.py`（+ 旧文件补回归基线） | 按 §5 全部断言；慢测标 `@pytest.mark.slow` |
| 7 | 文档四件套 | `docs/nodes/sequence.md` 的 `morph_clean` 行重写（下拉清单 + 提取类提示）；`README.md` 特性行；新 ADR（`docs/decisions/NNNN.md`，编号取落地时最新连续号——当前最新 ADR-0178；含慢测数据）+ `docs/decisions/README.md` 索引行；`docs/decisions/0138.md` 加一句「已由 ADR-NNNN 扩展」交叉引用（落地时填号） |
| 8 | 收尾 | 全量 pytest（基线唯一既有失败 `test_render_colorbar_and_icon`）；`--test` 冒烟 `SMOKE_OK`；新增/改动文件 CRLF |

## 8. 来源链接

- ImageMagick Examples — Morphology of Shapes：https://usage.imagemagick.org/morphology/
  （Erode / Dilate / Open / Close / Smooth / Edge / EdgeIn / EdgeOut / TopHat / BottomHat /
  Intensity Variant / Flat Grey-scale / Kernel 半径与 Iteration 语义）
- OpenCV 4.x — Morphological Transformations：https://docs.opencv.org/4.x/d9/d61/tutorial_py_morphological_ops.html
- wand 0.7.2 源码 `wand/image.py`：`MORPHOLOGY_METHODS`（IM7 分支）、`KERNEL_INFO_TYPES`、
  `BaseImage.morphology(method, kernel, iterations, channel)`
- 项目内：ADR-0138、[源侧伪影调查](gif-source-artifacts-and-node-candidates.md) §5/§7 N3、
  [作者指南](../node-authoring-guide.md)、[节点体系约定](../node-conventions.md)
