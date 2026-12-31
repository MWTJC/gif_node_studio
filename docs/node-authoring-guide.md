# 新增一个节点：作者指南

> 面向「像这次新增 颜色键 / 百分比缩放 一样」的新节点全流程操作指南。
> 规范细节（声明形态 / 面板分派 / 注册机制 / 参数→控件映射）以
> [节点体系约定](node-conventions.md) 为准；本文把 **设计 → 后端 → 节点类 →
> 注册 → 测试 → 文档 → 收尾** 串成可照做的步骤，并记录本项目实际踩过的
> 方法与注意事项。示例对照：`ColorKeyNode`（`nodes/process_nodes.py`）、
> `PercentScaleNode`（`nodes/sequence_nodes.py`），决策记录 ADR-0129。

## 0. 设计先行：先理清语义，再动代码

- **同名/同族功能先确认行为模型**：新节点若与其它软件（PR/PS/AE 等）同名或
  同族，先厘清"参考对象到底做什么"。例：颜色键 = PR Color Key 的**同向键出**
  （主色相近 → 透明），而 PS 色相/饱和度是"范围蒙版 + 调色"、不产生透明——
  两者不是一回事，做错方向整节点返工。
- **拿不准先问用户，让用户拍板**：关键参数构成、默认值、度量方式、分组位置
  等由用户拍板后再实现（本次四项特性均经对话澄清后才动手，见 ADR-0129）。
- **找"最近等价物"做形式参照**：颜色键 → 超级键（同款色块选色 + 图标）；
  百分比缩放 → 分辨率统一（同款缩放算法下拉），只增差异点，不做全新发明。
- **文档可能滞后于代码**：以 `src/` 代码为事实源；落地的同步义务见第 6 节。

## 1. 改动清单（按序，全部在此）

| 步骤 | 文件 | 做什么 |
|---|---|---|
| 1 后端 | `media/backend_<区段>.py` | 新增纯函数处理 |
| 2 转发 | `media/backend.py` | 对应区段薄转发（ADR-0120，API 零改动） |
| 3 节点类 | `nodes/<分类>_nodes.py` | 具体节点类（声明 + execute + docstring） |
| 4 注册 | `nodes/registry.py` | import + 插入 `NODE_CLASSES`（唯一有序注册表） |
| 5 测试 | `tests/test_<节点>.py` | 后端语义 + 节点定义/execute + 注册 |
| 6 文档 | `docs/nodes/<分类>.md`（与 `docs/nodes/README.md`）/ `README.md` / `docs/decisions/*` / `docs/decisions/README.md` | 节点行与计数、特性、决策条目、索引行 |
| 7 收尾 | — | 全量 pytest + 自检 SMOKE_OK + 行尾 CRLF |

> UI 零改动：面板完全由节点声明驱动，新增普通节点不需要碰 `ui/`。

## 2. 后端处理函数（`media/backend_*.py`）

- 纯函数签名约定：`(workspace, progress, artifact/manifest…, **参数)`；
  产物写 `_job_dir(workspace, "<prefix>")`（随机 job 目录，天然参与缓存淘汰），
  逐帧变换走 `_parallel_pil_export(progress, total, output, label, process)`，
  进度用模块版 `_progress(progress, fraction, label)`（ADR-0120 拆分约定）。
- 非法参数抛**清晰中文** `ValueError`（本项目测试常按错误文案断言）。
- 逐像素运算一律 **numpy 向量化**（ADR-0073 实测：PIL 纯 Python 逐像素对
  1080p 不可接受）；wand 高层接口没有逐像素柔和过渡时不要硬凑。
- **不要改既有函数**：语义不同就新增命名清晰的函数（颜色键 =
  `color_key_tolerance_sequence`，不动超级键的 `color_key_sequence`），旧节点
  行为与测试零回归。
- 返回 `SequenceArtifact(paths, w, h, has_alpha, str(output))`；输出宽高
  （若变化）由本函数算出并在返回值携带（百分比缩放的目标 = `round(原×%/100)`）。

## 3. 节点类（`nodes/<分类>_nodes.py`）

骨架（对照 [node-conventions.md](node-conventions.md)「空白节点基线」）：

```python
class 某Node(SequenceNode):   # 族基类只提供 require_input/sequence 校验
    NODE_NAME = "显示标题"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "kind_机器键", self.NODE_NAME, NodeCategory.PROCESS,
                icon=category_icon(NodeCategory.PROCESS, "mdi.<glyph>"),  # 或 qta.icon 多层
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(FloatParam(...), ChoiceParam(...)),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=("输入图片序列\n" "...\n" "输出图片序列"),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.<fn>(cls.sequence(inputs), ...)
```

- **逐帧查看（ADR-0144）**：序列型节点默认
  `panel=PanelSpec(scrub_frames=True)`——预览区下方带帧滑条。只有两类可豁免，且必须在
  本节点 docstring 的「组件」行写明原因：① **产物本身可播放**（用播放代替滑条，且必须
  播放真实产物，不是上游首帧）；② **接管控件占据预览区**且本节点参数在整条序列上逐帧
  同构（首帧锚定即可定参，如画面裁剪）。豁免清单与待补清单见 ADR-0144 的登记表。
- 分类模块：输入 `input_nodes` / 预格式化+格式化 `manifest_nodes` /
  序列处理 `sequence_nodes` / 画面处理（原一般处理）`process_nodes` / 动效 `motion_nodes` /
  通道 `channel_nodes` / 输出 `export_nodes` / 分析 `analysis_nodes`。
- 端口类型 `PortType.MANIFEST`（红橙清单）/ `SEQUENCE`（蓝序列）/ `NUMBER`（紫数值，ADR-0168）；多输入 /
  多输出端口 `PortDefinition(..., show_name=True)`；端口类型不符的连线会被
  拒绝（`_connection_type_mismatch`），不要提供跨类型直连能力。输入端口可选
  `param="fps"`（或 `param="size_percent"` 等）绑定目标 `IntParam`/`FloatParam`：连线值**等值**覆盖该参数（未连接/值为 None 回落、越界钳制到参数声明范围、非法值报错；参数行置灰，ADR-0170 / ADR-0193）。端口名与参数 label 可不同（如端口 `%` 绑定 `size_percent`「尺寸 %」）。
- `ChoiceParam` 的选项：整组选项跨节点共享时收进 `core/options.py`（单一源头，
  `RESAMPLE` / `SCALE_STRATEGY` 等）；节点 execute 用
  `RESAMPLE.key_of(params["resample"])` **标签 → 机器键**传给后端——后端只认
  机器键，显示标签改名不漂移。
- 参数标签尽量带上单位风格（「容差 %」「羽化 %」「缩放百分比 %」）。
- **检索关键词 `keywords`（可选，非必要项，ADR-0180）**：`NodeDefinition(..., keywords=(...))` ——
  用户可能说出口的别名 / 同义词 / 英文名 / 算法名，供节点库检索框命中（如「开闭」搜到形态学运算）；
  规则：全小写、无重复、**不得是标题的子串**（标题已在语料里，构造期校验会拦）、不写其它节点标题；
  只用于检索，不进存档 / 不显示 / 不参与执行；每条 2–10 个。
- 类 docstring 必须按三行自述（node-conventions.md「docstring 自述约定」）：
  处理 / 参数 / 组件，复杂语义补在后方。
- 输出元数据基础字段（ADR-0142）：族基类已给默认（`SequenceNode` /
  `ManifestNode`），**只有**产物形态与族默认不一致（如清单→序列）或仅展示关键信息时
  才覆写 `METADATA_SPEC`（`nodes/metadata_spec.py`）；漏声明会被
  `tests/test_metadata_spec_contract.py` 拦下。

### help 文案：面向使用者，别背文档（本次用户强制约定）

- **对用户只说"输入什么 → 输出什么" + 每个参数一句直观效果**，例如
  「羽化 %：越大边缘越虚」「容差 %：越大抠得越多」；
- **不写算法细节、不列下拉菜单内容**（不说 0.25/0.5、过渡带方向、归一化距离，
  也不枚举"最近邻/双线性/双三次/Lanczos"），
  这些细节归属 `docs/`（`docs/nodes/` 分类页 / 决策记录）；
- 其它软件也有的通用名词（容差、羽化、缩放算法）默认用户认识，
  不要展开教学。

### help 配图：`data/help/<kind>.png`（ADR-0207）

节点说明面板（右侧「用法说明/元数据」）除文案外可按节点配图，**放文件即生效**，
不用改节点代码、不用重新编译资源：

- 目录：`src/gif_node_studio/data/help/`（`core/paths.help_images_dir()`；随
  Nuitka `--include-data-dir data/` 一起进发行包，无额外打包指令）。
- 命名：文件名 = 节点 `kind`。主图 `<kind>.png`（静态）或 `<kind>.gif`（动图，
  QMovie 播放）；追加图 `<kind>_2.png`、`<kind>_3.png` … 按序号排列。无文件 →
  面板照旧只显示文字（`core/help_media.help_media_for` 返回空）。
- 尺寸约定：**512×256（2×）**，即示例方案 `samples/一对一.json` 把
  「单倍高度」设成 **256** 出的图（该参数带动画布与素材缩放链，128 时是 256×128）。
  面板固定 280 宽、可用宽约 238 逻辑 px，加载时「**只缩不放**」并按设备像素比换算
  物理目标宽（175% 屏 = 416 物理 px）——所以 2× 源图在 175%/200% 屏上仍清晰，
  256 宽的图会被放大 1.68 倍发虚（实测）。
- 文件名拼错是静默无图：`tests/test_help_media.py` 的资产对账用例会把
  `data/help/` 里的每个文件与 `NODE_CLASSES` 的 kind 对照，拼错即失败。
- **缺失 / 损坏安全降级**：`data/help/` 整个不存在、某张 png 损坏、或 gif 解不出帧，
  都只是该节点不出配图（损坏文件记一条 warning，gif 解不出在构造时抛错被 `_set_media`
  兜住跳过）——不抛异常、说明文字照常、面板其余功能不受影响（ADR-0207 修订 2）。

#### 单图处理类配图的批量渲染（ADR-0209）

「左原图 → 绿箭头 → 右效果」版式的母本与演示参数在 git 里（**改 json / 改参数即可重出图**）：

| 文件 | 作用 |
|---|---|
| `build_src/help_illustration/单图处理.json` | 参数化母本：「单倍高度」= 256 带动 512×256 画布、两张素材缩放百分比与箭头缩放系数；效果分支上的「锐化（USM）」是占位效果节点 |
| `build_src/help_illustration/specs.json` | kind → 该节点的**演示参数**（下拉写显示标签）；加一行 = 多一张配图 |
| `build_src/help_illustration/{photo,arrow}.png` | 母本引用的两张素材（相对路径） |
| `scripts/render_help_illustrations.py` | 按 specs 替换占位效果节点 → 临时方案 → `--cli` 渲染 → 复制为 `data/help/<kind>.png` |

版式不是「左原图 → 右效果」的节点（通道分离/合并、A 通道分离/合并、格式化），直接放一份
**完整方案** `build_src/help_illustration/<kind>.json`（文件名 stem = 节点 kind）即可：
脚本对这类「整图族」原样渲染，只改写「输出到路径」到临时目录（ADR-0211）。这些方案沿用
同目录 `photo.png` / `arrow.png`，并同样带「单倍高度 256 + 箭头缩放链」。

```bash
uv run python scripts/render_help_illustrations.py                 # specs.json 里全部 kind
uv run python scripts/render_help_illustrations.py brightness invert  # 只渲染指定 kind
uv run python scripts/render_help_illustrations.py --out DIR --keep DIR  # 换输出目录 / 保留中间文件
```

选参数的经验（实测）：差异要肉眼可辨、版式不许溢出——例如「形态学运算」用
`仅膨胀(亮区变粗)`（`形态学梯度` 出来是黑底彩边、`白顶帽` 几乎全黑）、「颜色量化」
用 `colors=6` 才看得出色阶断层、「画面裁剪」用 `25/20/75/80`（裁一半）才明显；
「像素放大」放大后超出两侧版式（右图会压到箭头）——**需专用版式，暂不在本族出图**。

## 4. 注册（唯一有序注册表）

- `nodes/registry.py`：`NODE_CLASSES` 里 import 与 tuple 均按分类就近插入
  （本次：超级键后插 颜色键、分辨率统一后插 百分比缩放）。
- 节点库按钮总数 = `len(NODE_CLASSES) + 1`（背景框），由测试自动派生
  （`test_node_library_panel.py`），**不需要手工改测试**。
- 禁止平行注册表 / 平行 kind→class 映射 / 平行缓存文件名常量（ADR-0051/ADR-0053/ADR-0124）。

## 5. 测试（`tests/test_<节点>.py`）

按既有测试风格（`tests/test_flip_node.py` 等）：

```python
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # 模块顶部，先于 Qt
```

- **后端语义**：用 `tmp_path` 造小图 → `MediaBackend(tmp_path)` → 调用后端，
  打开产物逐像素断言（颜色键的 2×2 各色像素 alpha 期望值、百分比缩放尺寸与
  最近邻复制语义）；**和"最近等价物"对照断言差异点**（颜色键容差 30% 保留灰
  像素而超级键键出，直接证明"滤色逻辑不同"）。
- **边界与报错**：非法百分比 / 非法缩放算法 → `pytest.raises(ValueError, match=...)`。
- **节点级**：`qt_app` fixture（module scope）后实例化节点断言
  `definition.kind` / `NODE_NAME` / 默认 `params` / `node_class_by_kind(kind)`
  解析 / `ColorKeyNode in NODE_CLASSES`；再直接调 `Node.execute(inputs, params, backend)`
  验证 标签→机器键→后端 整条链路。
- 需要真实 MainWindow + NodeGraphQt 的集成场景（启动/存档/面板绑定），参考
  `tests/test_razor_chain_preview.py` / `tests/test_autosave.py` 的 fixture
  模式：`MainWindow(workspace=tmp, settings=临时SettingsManager)`，teardown
  调 `worker.shutdown()`；弹窗用 monkeypatch 放行。

## 6. 文档同步（四件套，缺一不可）

1. `docs/nodes/<分类>.md`：在所属分类页（`NodeCategory` 10 类之一，文件名见 `docs/nodes/README.md` 总览表链接）的表里加一行——
   列为 `kind` / `类` / `名称` / `端口（入 → 出）` / `说明`（一句话 + 直观参数效果），
   并同步更新该页标题计数、`docs/nodes/README.md` 的标题计数与分类总览表节点数；
2. 根 `README.md`：特性列表补上节点名（一行内加词，别展开）；
3. 决策记录：新条目新建 `docs/decisions/NNNN.md`（编号连续、4 位零填充、不重排不删号；
   首行 `<a id="dN"></a>` 短锚点，标题为 H1 `# N. 标题`）——写清 背景/改动/验证，引用
   测试文件与项数；配套在 `docs/decisions/README.md` 索引末尾追加一行；
4. 涉及文档中心目录引用（新增指南页、节点计数等）时同步 `docs/README.md`。

## 7. 收尾验证

- 全量：`PYTHONPATH=src <venv>/python -m pytest -q`——基线已知唯一失败
  `test_render_colorbar_and_icon`（离屏图标白形渲染环境问题，ADR-0121/ADR-0128
  已记录，改动前即失败），其余必须全绿；
- 生产初始化同路径自检：`PYTHONPATH=src QT_QPA_PLATFORM=offscreen python -m
  gif_node_studio --test` 应打印 `SMOKE_OK`；
- **行尾 CRLF**：工作区约定（ADR-0082，git 索引 LF、`core.autocrlf=true`）——
  patch/write 产生 LF 的新文件最后统一转 CRLF（新增测试与决策条目最容易漏）。

## 注意事项速查（本次实际踩过 / 项目沉淀）

- **kind 稳定、显示名可改**：存档按 kind + 参数键持久化；kind 与参数键是
  兼容边界（ADR-0055 先例），title/标签可自由改。
- **新增参数不影响旧存档读取**：缺失参数走模型默认值；删除/改名参数会被
  旧存档兼容清洗（`sanitize_session_data`）丢弃并提示（ADR-0080）——清洗的
  合法键集合由节点模型派生，**新参数自动兼容**，无需额外注册。
- **图标 glyph 先探测**：`qta.icon("未知.glyph")` 会抛错；不确定时先跑一次
  `qta.icon(name)` 探活；「形式类似」可复用同款图标（颜色键与超级键同款），
  不必追求视觉独创。
- **enabled_when 置灰**：参数依赖另一 Bool/Choice 取值时声明
  `enabled_when=(依赖参数, 允许取值集)`（例：gifski 的 fixed_color 先例），
  面板自动禁用，不用手写 UI。
- **ColorParam 持久化格式是 `#rrggbb`**：execute 里自行 hex → (r,g,b)
  （超级键/颜色键同款），不要存 tuple。
- **导出终端节点**才需要 `EXPORT_KIND` + `CACHE_FILENAME` 类属性（ui 按类
  派生导出按钮与固定缓存保留）；普通处理节点不需要。
- **逐帧 PNG 物化统一命名** `frame_{index:06d}.png`（gifski glob、序列产物
  解析等依赖字典序 = 帧序）。
- **帮助文本别用 emoji/特殊符号**（会拖慢带该文本控件的软件初始化），状态栏
  文案同理（ADR-0130）。
