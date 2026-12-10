"""复合布局 v3 原型：v2 分块递归 + 标准件排序/坐标（纯计算，无 Qt）。

## 为什么不是「全局列网格」

v3 的第一版尝试过「全局分层 → 列网格全图共享 → 组只决定纵向排布」
（即 ADR-0151 设想的「跨组同级别对齐」的硬解）。**实测否掉**（logo.json）：

| 路线 | 整体尺寸 | 高宽比 | 说明 |
|---|---|---|---|
| 手排基准 | 4905×5535 | 1.13 | 用户重排后的 logo.json |
| v2（分块递归） | 5033×5730 | 1.14 | 组各自分层、各自列宽 |
| v3-A（全局列网格 + 货架打包） | 3771×11062 | 2.93 | 硬约束全绿但高度翻倍 |
| v3-A（+ 天际线打包 + 单列子带并入列栈） | 3771×10807 | 2.87 | 只压回 2% |

原因不是打包写得不好，而是**结构性**：全局分层下每个组都拥有深度最大的
成员，于是每个组都横跨 4~6 列，任意两个顶层组在 x 上必然相交——矩形
不相交 ⇒ 只能纵向堆叠 ⇒ 高度 ≈ 各组高度之和。要让组紧凑，组必须有自己的
横向压缩（各自分层），这与「全图共享列网格」互斥。

## v3-B（本模块）：保留分块递归，换掉三个标准件

分块递归（组内独立布局 → 组=超节点参与父级）保留 v2 的紧凑性，只把决策
ADR-0151 认定的缺陷逐条对准：

1. **层内排序 = median + local transposition**（``_median_order``）：dot 的
   成熟组合；v2 只有 barycenter 且无局部交换，交叉更多、镜像更多。
2. **model order 作排序主键（缺陷 2 主治）**：所有排序的同分情况按**存档 y 序**
   （用户手排 = 用户意图序）决胜，而不是按 id 或输入容器序。于是「带的垂直
   次序」「列内次序」向用户手排收敛，不再出现 barycenter 自洽的镜像。
   确定性同样成立（无 id 决胜，见 ADR-0151 经验 5）。
3. **坐标 = 顶对齐 + 邻居中位松弛**（``_assign_columns_v3``）：先按列顶对齐
   堆叠（用户偏好「顶对齐 + 相邻贴靠」），再做若干轮「整列平移、贴近邻居
   中位重心」——汇合节点（如 ico合成）自动居中到其输入带，而不是 v2 的
   「整列硬居中」（缺陷 2 后半）。
4. **垂直方向**：结果 (x, y) 转置（缺陷 3，低成本）。

**未解决**（交 v3 决策）：跨组的「硬」对齐（缺陷 1）。分块递归下同层节点在
不同组里仍可能 y 不同；缓解靠 model order（次序保真）+ 列宽量化，而不是
全局列网格（已实测否决）。跨组对齐误差可作为横向对照指标，但不设绝对门槛。

本模块以子类方式复用 v2 的分解/递归/组块缓存（``_CompoundLayout``），只覆写
「层内排序 + 坐标分配」；v2 冻结不动（ADR-0151）。

.. note:: 这是 v3 评审用的原型，**尚未接入 UI**；入口仍是 v2 的
   ``node.layout.smart``。接入须经 v3 决策（ADR-0151 规定）。
"""

from __future__ import annotations

import math

from .compound_layout import (
    GroupBox,
    _CompoundLayout,
    _apply_port_order,
    _longest_path_floor,
    _source_sink,
    _sink_anchored_layers,
)
from .graph_layout import (
    GraphNode,
    _longest_path_layers,
    _split_oversized_columns,
    _squarify_layers,
)

ALIGN_TOP = "top"
ALIGN_MEDIAN = "median"
ALIGN_CENTER = "center"


def layout_compound_v3(
    nodes: list[GraphNode],
    edges: list[tuple[str, str]],
    groups: list[GroupBox],
    saved_positions: dict[str, tuple[float, float]],
    *,
    anchors: set[str] | None = None,
    sink_input_order: dict[str, list[str]] | None = None,
    eps: float = 20.0,
    h_gap: float = 80.0,
    v_gap: float = 24.0,
    max_h_gap: float = 160.0,
    nest_inset: float = 100.0,
    iterations: int = 8,
    max_aspect_ratio: float = 2.2,
    align: str = ALIGN_CENTER,
    align_rounds: int = 4,
    order_mode: str = "model",
    vertical: bool = False,
) -> tuple[dict[str, tuple[float, float]], dict[str, tuple[float, float, float, float]]]:
    """v3 布局：返回 ``(节点坐标, 组框矩形)``（左上角坐标）。

    Args:
        nodes/edges/groups/saved_positions: 与 ``layout_compound``（v2）同。
        anchors: 语义终点 id 集（EXPORT 类节点）。
        sink_input_order: ``{终点: [直连输入，按端口定义序]}``。
        align: 列内纵向对齐——``center``（默认，实测带次序与手排逐项一致）/
            ``top`` 纯顶对齐 / ``median`` 顶对齐后按邻居中位松弛（实验性，实测
            会把高度撑高，见 docs/research/smart-layout-v3-design.md §3.2）。
        align_rounds: 松弛轮数（``0`` 等价 top）。
        order_mode: 层内排序口径——``model``（默认，直接按存档 y 序 = 用户意图序，
            零交叉优化）/ ``median``（median + local transposition）。ADR-0108 的教训是
            几何最优 ≠ 直观，v3 默认让**用户次序**优先，交叉数只作横向对照。
        vertical: True 时对结果做 (x, y) 转置（垂直布局方向）。

    其余参数与 v2 同名同义。
    """
    return _V3Layout(
        nodes,
        edges,
        groups,
        saved_positions,
        anchors=anchors,
        sink_input_order=sink_input_order,
        eps=eps,
        h_gap=h_gap,
        v_gap=v_gap,
        max_h_gap=max_h_gap,
        nest_inset=nest_inset,
        iterations=iterations,
        max_aspect_ratio=max_aspect_ratio,
        align=align,
        align_rounds=align_rounds,
        order_mode=order_mode,
        vertical=vertical,
    ).run()


# ---------------------------------------------------------------------------
# 排序：median + local transposition（dot 组合）+ model order 破局
# ---------------------------------------------------------------------------


def _model_order(
    layers: list[list[str]],
    model_rank: dict[str, int],
) -> list[list[str]]:
    """model order 排序：每列按存档 y 序（用户手排意图）排列，不做交叉优化。

    ADR-0108 的败因是「几何指标全绿但用户判定费解」；ADR-0151 把它总结为
    「布局的第一优先级应是语义保真」。用户手排的次序本身就是最强的语义
    信息，故 v3 默认用它作层内序，交叉数只当对照指标而不当优化目标。
    """
    return [sorted(col, key=lambda n: model_rank.get(n, 10**6)) for col in layers]


def _median_order(
    layers: list[list[str]],
    layer_of: dict[str, int],
    edges: list[tuple[str, str]],
    model_rank: dict[str, int],
    iterations: int = 8,
) -> list[list[str]]:
    """层内排序：交替上/下扫描取邻居**中位数**，再做相邻交换局部搜索。

    - 下扫（左→右）用**前驱**在上一列的位置；上扫（右→左）用**后继**在下一列
      的位置（Gansner 的 median 启发式，即 dot 顺序阶段的做法）；
    - 同分按 ``model_rank``（存档 y 序 = 用户手排意图）决胜——barycenter 的
      「自洽镜像」正是缺少这层意图约束的产物（ADR-0151 缺陷 2）；
    - 局部交换只接受降交叉的相邻互换（local transposition），稳定遍历 +
      严格小于判定 → 确定性。
    """
    cols = [list(c) for c in layers]
    pred: dict[str, list[str]] = {n: [] for n in layer_of}
    succ: dict[str, list[str]] = {n: [] for n in layer_of}
    for u, v in edges:
        if u in layer_of and v in layer_of:
            succ[u].append(v)
            pred[v].append(u)

    for it in range(max(0, iterations)):
        downward = it % 2 == 0
        pos = {n: i for c in cols for i, n in enumerate(c)}
        seq = range(len(cols)) if downward else range(len(cols) - 1, -1, -1)
        for ci in seq:
            col = cols[ci]
            if not col:
                continue
            adj = ci - 1 if downward else ci + 1
            keyed: list[tuple[int, float, int, str]] = []
            for n in col:
                mr = model_rank.get(n, 10**6)
                nb = [pos[m] for m in (pred[n] if downward else succ[n]) if layer_of.get(m) == adj]
                if nb:
                    nb.sort()
                    k = len(nb)
                    med = float(nb[k // 2]) if k % 2 else (nb[k // 2 - 1] + nb[k // 2]) / 2.0
                    keyed.append((0, med, mr, n))
                else:
                    keyed.append((1, 0.0, mr, n))
            # 末位 n 仅用于取出节点；它不在排序语义里（前面三元已确定序），
            # 但为避免 id 参与比较，排序时显式去掉末位。
            keyed.sort(key=lambda t: t[:3])
            cols[ci] = [t[3] for t in keyed]
        _transpose(cols, layer_of, edges)
    return cols


def _crossings(
    cols: list[list[str]],
    layer_of: dict[str, int],
    edges: list[tuple[str, str]],
    ci: int | None = None,
) -> int:
    """相邻列对的交叉数；``ci`` 给定时只算涉及该列的两对（局部判定用）。"""
    pos = {n: i for c in cols for i, n in enumerate(c)}
    total = 0
    pairs = range(len(cols) - 1) if ci is None else [c for c in (ci - 1, ci) if 0 <= c < len(cols) - 1]
    for left in pairs:
        seg = [
            (pos[u], pos[v])
            for u, v in edges
            if u in pos and v in pos and layer_of.get(u) == left and layer_of.get(v) == left + 1
        ]
        for i in range(len(seg)):
            a0, a1 = seg[i]
            for j in range(i + 1, len(seg)):
                b0, b1 = seg[j]
                if (a0 - b0) * (a1 - b1) < 0:
                    total += 1
    return total


def _transpose(cols: list[list[str]], layer_of: dict[str, int], edges: list[tuple[str, str]]) -> None:
    """相邻交换局部搜索：只接受降交叉的互换（最多两轮，直到无改进）。"""
    for _ in range(2):
        improved = False
        for ci, col in enumerate(cols):
            for k in range(len(col) - 1):
                before = _crossings(cols, layer_of, edges, ci)
                col[k], col[k + 1] = col[k + 1], col[k]
                after = _crossings(cols, layer_of, edges, ci)
                if after < before:
                    improved = True
                else:
                    col[k], col[k + 1] = col[k + 1], col[k]
        if not improved:
            break


# ---------------------------------------------------------------------------
# 坐标：顶对齐 + 邻居中位松弛
# ---------------------------------------------------------------------------


def _assign_columns_v3(
    columns: list[list[str]],
    sizes: dict[str, tuple[float, float]],
    edges: list[tuple[str, str]],
    h_gap: float,
    v_gap: float,
    max_h_gap: float,
    align: str = ALIGN_CENTER,
    align_rounds: int = 4,
) -> dict[str, tuple[float, float]]:
    """坐标分配：列宽 = 该列最宽项；列内堆叠后按 ``align`` 对齐。

    - ``top``：每列从 y=0 起堆（用户偏好「顶对齐 + 相邻贴靠」）；
    - ``median``：top 之后做若干轮「整列平移、使节点贴近邻居中位重心」——
      汇合节点所在列会下移对齐到输入带中间，源列留在顶部；
    - ``center``：v2 行为（整列在最高列内垂直居中）。
    """
    result, width, height = _pack_v3(columns, sizes, h_gap, v_gap)
    if height > width and max_h_gap > h_gap and len(columns) > 1:
        col_w = sum(max(sizes[i][0] for i in col) for col in columns)
        gap = min(max_h_gap, max(h_gap, (height - col_w) / (len(columns) - 1)))
        if gap != h_gap:
            result, width, height = _pack_v3(columns, sizes, gap, v_gap)

    if align == ALIGN_CENTER:
        col_heights = [sum(sizes[i][1] for i in col) + v_gap * max(0, len(col) - 1) for col in columns]
        max_h = max(col_heights, default=0.0)
        for ci, col in enumerate(columns):
            dy = (max_h - col_heights[ci]) / 2.0
            for n in col:
                x, y = result[n]
                result[n] = (x, y + dy)
        return result

    if align != ALIGN_MEDIAN or align_rounds <= 0:
        return result

    pred: dict[str, list[str]] = {n: [] for n in sizes}
    succ: dict[str, list[str]] = {n: [] for n in sizes}
    for u, v in edges:
        if u in pred and v in pred:
            succ[u].append(v)
            pred[v].append(u)
    col_of = {n: ci for ci, col in enumerate(columns) for n in col}

    for _ in range(align_rounds):
        changed = False
        for ci, col in enumerate(columns):
            wants: list[float] = []
            for n in col:
                centers = [
                    result[m][1] + sizes[m][1] / 2.0
                    for m in pred[n] + succ[n]
                    if m in result and col_of.get(m) != ci
                ]
                if centers:
                    centers.sort()
                    k = len(centers)
                    med = centers[k // 2] if k % 2 else (centers[k // 2 - 1] + centers[k // 2]) / 2.0
                    wants.append(med - sizes[n][1] / 2.0)
            if not wants:
                continue
            wants.sort()
            k = len(wants)
            target = wants[k // 2] if k % 2 else (wants[k // 2 - 1] + wants[k // 2]) / 2.0
            col_top = min(result[n][1] for n in col)
            delta = target - col_top  # 整列平移（双向；最终由 run() 统一平移到非负）
            if abs(delta) > 0.5:
                for n in col:
                    x, y = result[n]
                    result[n] = (x, y + delta)
                changed = True
        if not changed:
            break
    return result


def _pack_v3(
    columns: list[list[str]],
    sizes: dict[str, tuple[float, float]],
    gap_x: float,
    v_gap: float,
) -> tuple[dict[str, tuple[float, float]], float, float]:
    """顶对齐打包：列宽 = 列内最宽项，列内自 y=0 顺次堆叠。"""
    col_widths = [max(sizes[i][0] for i in col) for col in columns]
    x_offsets: list[float] = []
    x = 0.0
    for w in col_widths:
        x_offsets.append(x)
        x += w + gap_x
    result: dict[str, tuple[float, float]] = {}
    max_height = 0.0
    for ci, col in enumerate(columns):
        y = 0.0
        for n in col:
            result[n] = (x_offsets[ci], y)
            y += sizes[n][1] + v_gap
        max_height = max(max_height, y - v_gap if col else 0.0)
    width = x_offsets[-1] + col_widths[-1] if columns else 0.0
    return result, width, max_height


# ---------------------------------------------------------------------------
# v3 状态机：复用 v2 的分解/递归/组块缓存，只覆写排序与坐标
# ---------------------------------------------------------------------------


class _V3Layout(_CompoundLayout):
    """v2 递归骨架 + v3 排序/坐标（覆写 ``_layout_level`` 与 ``run``）。"""

    def __init__(
        self,
        *args,
        align: str = ALIGN_CENTER,
        align_rounds: int = 4,
        order_mode: str = "model",
        vertical: bool = False,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.align = align
        self.align_rounds = align_rounds
        self.order_mode = order_mode
        self.vertical = vertical
        # model order：存档 y 序（次 x、次输入顺序）——用户意图序，作破局键。
        # 组（超节点）也有模型序：取其成员存档 bbox 的左上角，使父级的
        # 「带次序」同样服从用户手排，而不是同分后落到输入容器序。
        seq = list(self.by_id) + list(self.groups)
        keys: dict[str, tuple[float, float]] = {}
        for nid in self.by_id:
            keys[nid] = self.saved_positions.get(nid, (0.0, 0.0))
        for gid in self.groups:
            pts = [
                self.saved_positions[m]
                for m in self._all_members(gid)
                if m in self.saved_positions
            ]
            keys[gid] = (min(p[1] for p in pts), min(p[0] for p in pts)) if pts else (0.0, 0.0)
        self.model_rank = {k: i for i, k in enumerate(sorted(seq, key=lambda k: (keys[k][0], keys[k][1], seq.index(k))))}

    def _all_members(self, gid: str) -> list[str]:
        """组的所有（传递）成员节点 id。"""
        out = list(self.tree[gid]["exclusive"])
        for nb in self.tree[gid]["nested"]:
            out.extend(self._all_members(nb))
        return out

    def _order(self, layers: list[list[str]], layer_of: dict[str, int], edges: list[tuple[str, str]]) -> list[list[str]]:
        """按 ``order_mode`` 分派层内排序。"""
        if self.order_mode == "median":
            return _median_order(layers, layer_of, edges, self.model_rank, self.iterations)
        return _model_order(layers, self.model_rank)

    def _layout_level(self, g: dict, out_edges: list[tuple[str, str]], max_aspect: float) -> dict[str, tuple[float, float]]:
        items = self._level_items(g)
        item_ids = [i[0] for i in items]
        sizes = {i[0]: (i[1], i[2]) for i in items}
        owner = self._owner_map(g)
        local_edges = [
            (owner[u], owner[v])
            for u, v in out_edges
            if owner.get(u) is not None and owner.get(v) is not None and owner[u] != owner[v]
        ]

        anchors = [i for i in item_ids if i in self.anchors]
        anchors += [nb for nb in g["nested"] if self.group_has_anchor[nb]]
        if not anchors:
            anchors = sorted(self._external_out(owner))

        if anchors:
            layers, layer_of = _sink_anchored_layers(item_ids, local_edges, set(anchors))
        else:
            layers, layer_of = _longest_path_layers(item_ids, local_edges)
        original_layer_of = dict(layer_of)

        protected: set[str] = set()
        for a in anchors:
            if a in layer_of:
                protected.add(a)
                for u, v in local_edges:
                    if v == a and u in layer_of:
                        protected.add(u)
        super_items = set(g["nested"])
        for u, v in local_edges:
            if (u in super_items or v in super_items) and u in layer_of and v in layer_of and layer_of[u] != layer_of[v]:
                protected.add(u)
                protected.add(v)

        pred_local: dict[str, list[str]] = {i: [] for i in item_ids}
        succ_local: dict[str, list[str]] = {i: [] for i in item_ids}
        for u, v in local_edges:
            pred_local[v].append(u)
            succ_local[u].append(v)
        sources = {i for i in item_ids if not pred_local[i]}
        terminals = set(anchors) | {i for i in item_ids if not succ_local[i]}
        floor_pairs = _longest_path_floor(item_ids, local_edges, sources, terminals)

        if len(layers) > 1:
            layers = _squarify_layers(
                layers,
                len(item_ids),
                [(i[1], i[2]) for i in items],
                max_aspect_ratio=max_aspect,
                protected=protected,
                floor_pairs=floor_pairs,
            )
            layer_of = {n: i for i, col in enumerate(layers) for n in col}

        layers = self._order(layers, layer_of, local_edges)
        layers = _apply_port_order(layers, layer_of, local_edges, anchors, self.sink_input_order)

        if len(item_ids) > 1:
            avg_w = sum(i[1] for i in items) / len(items) or 1.0
            avg_h = sum(i[2] for i in items) / len(items) or 1.0
            target_cols = max(2, round(math.sqrt(len(item_ids) * avg_h / avg_w)))
            max_per_column = max(2, math.ceil(len(item_ids) / target_cols))
        else:
            max_per_column = len(item_ids)
        if len(layers) > 1 and any(len(col) > max_per_column for col in layers):
            layers = _split_oversized_columns(layers, original_layer_of, max_per_column, protected=protected)
            layer_of = {n: i for i, col in enumerate(layers) for n in col}
            layers = self._order(layers, layer_of, local_edges)
            layers = _apply_port_order(layers, layer_of, local_edges, anchors, self.sink_input_order)

        layers, layer_of = _source_sink(layers, layer_of, local_edges)
        layers = self._order(layers, layer_of, local_edges)
        layers = _apply_port_order(layers, layer_of, local_edges, anchors, self.sink_input_order)

        return _assign_columns_v3(
            layers,
            sizes,
            local_edges,
            self.h_gap,
            self.v_gap,
            self.max_h_gap,
            align=self.align,
            align_rounds=self.align_rounds,
        )

    def run(self):
        pos, rects = super().run()
        if self.vertical:
            pos = {n: (y, x) for n, (x, y) in pos.items()}
            rects = {g: (y, x, h, w) for g, (x, y, w, h) in rects.items()}
        return pos, rects
