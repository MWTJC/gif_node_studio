"""ELK 分层布局后端（纯计算，无 Qt；ADR-0152）。

## 为什么是这个文件

ADR-0151 把 v2（``compound_layout``）冻结、v3 未达观感线；ADR-0152 改用
``py-visactor-elk``（ELK layered 的原生 Python 移植，与 mermaid 所用 elkjs 逐坐标
一致）做**全量替换**：本模块是核心，UI 适配层只负责快照与回写。

与 ``layout_compound``（v2）的关系：输入/返回签名对齐（节点尺寸、边、组框、
存档位置、锚与端口序），便于 UI 层与测试在两者之间切换对照。

## 选项集（全部有实测依据，见 docs/research/elk-migration-feasibility.md §12）

| 选项 | 取值 | 依据 |
|---|---|---|
| ``elk.algorithm`` | ``layered`` | Sugiyama 家族标准件 |
| ``elk.hierarchyHandling`` | ``INCLUDE_CHILDREN`` | 单次全层级布局；跨组同层由全局分层构造对齐（v3 分块递归做不到） |
| ``elk.portConstraints`` | 每节点 ``FIXED_POS`` + 真实端口坐标 | 「顶部基准」唯一可行路径：链式边 Δy 实测 43→0px（``bk.fixedAlignment`` 无效） |
| ``considerModelOrder.strategy`` | ``NODES_AND_EDGES`` + ``semiInteractive`` | 按 children 出现顺序保序（children 按存档 y 排）+ 交叉 7.6%→5.4% |
| ``nodePlacement.strategy`` | ``BRANDES_KOEPF`` | 默认最优组合 |
| ``randomSeed`` | 固定 | 确定性 |

## 明确的语义放弃项（ADR-0152 决策 3，不是 bug）

- **终点直连输入同列率**：实测 4/7（v2 为 6/7）。ELK 的层号由 DAG 拓扑决定且
  **不接受外部输入**（``layerId`` 官方标注 not usable as an input），扇出节点无法
  被强制落在终点前一列；要恢复只能回到自研分层。
- **带次序 = 存档 y 序**：children 按存档 y 排序只是让 model order「有据可依」，
  ELK 仍按交叉最小化排层，实测 hit 3/10（v3 在 logo 上 6/6）。

## 组框

- 内边距由**存档几何**派生（框 − 直属内容 bbox，下限 ``MIN_FRAME_PAD``），
  而不是用 ELK 默认 padding——保住用户手调框的包裹风格（ADR-0151 缺陷 5）。
- 空背景框（无成员、无嵌套）：按一件固定尺寸的内容块参与布局（与 v2 修法一致）。
"""

from __future__ import annotations

import asyncio
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .compound_layout import GroupBox
from .graph_layout import GraphNode

MIN_FRAME_PAD = 40.0
"""组框内边距下限（像素）；低于此值 ELK 会把子节点贴到边框上。"""

EDGE_ROUTING = "ORTHOGONAL"
"""本项目连线由 NodeGraphQt 自绘，routing 只影响 ELK 内部占位与层间距计算。"""


# ---------------------------------------------------------------------------
# 层级与组框内边距
# ---------------------------------------------------------------------------


def _frame(g: GroupBox) -> tuple[float, float, float, float]:
    return (g.x, g.y, g.x + g.width, g.y + g.height)


def _contains(outer: tuple[float, float, float, float], inner: tuple[float, float, float, float]) -> bool:
    return outer[0] <= inner[0] and outer[1] <= inner[1] and inner[2] <= outer[2] and inner[3] <= outer[3]


def _nesting(groups: list[GroupBox]) -> dict[str, str | None]:
    """``{组 id: 直接父组 id}``：按存档矩形取**最小**的包含者（嵌套框父链）。"""
    nested: dict[str, str | None] = {}
    for g in groups:
        a = _frame(g)
        parent, best = None, math.inf
        for h in groups:
            if h.id == g.id:
                continue
            b = _frame(h)
            if _contains(b, a):
                area = (b[2] - b[0]) * (b[3] - b[1])
                if area < best:
                    parent, best = h.id, area
        nested[g.id] = parent
    return nested


def _padding(
    g: GroupBox,
    contents: list[tuple[float, float, float, float]],
    saved: dict[str, tuple[float, float]],
) -> tuple[float, float, float, float]:
    """由存档几何派生 ``elk.padding``（top, left, bottom, right）。

    ``contents`` 是直属内容（成员节点与嵌套子框）在**存档坐标**下的矩形；
    内边距 = 框边到内容 bbox 的距离，下限 ``MIN_FRAME_PAD``（框跟着内容走，
    但不会把子节点顶到边框上）。
    """
    if not contents:
        return (MIN_FRAME_PAD, MIN_FRAME_PAD, MIN_FRAME_PAD, MIN_FRAME_PAD)
    fx0, fy0, fx1, fy1 = _frame(g)
    cx0 = min(c[0] for c in contents)
    cy0 = min(c[1] for c in contents)
    cx1 = max(c[2] for c in contents)
    cy1 = max(c[3] for c in contents)
    return (
        max(MIN_FRAME_PAD, cy0 - fy0),
        max(MIN_FRAME_PAD, cx0 - fx0),
        max(MIN_FRAME_PAD, fy1 - cy1),
        max(MIN_FRAME_PAD, fx1 - cx1),
    )


# ---------------------------------------------------------------------------
# ELK JSON
# ---------------------------------------------------------------------------


def _port_id(node_id: str, side: str, name: str) -> str:
    return f"{node_id}__{side}__{name}"


def _build_graph(
    nodes: list[GraphNode],
    edges: list[tuple[str, str]],
    groups: list[GroupBox],
    saved: dict[str, tuple[float, float]],
    *,
    anchors: set[str],
    sink_input_order: dict[str, list[str]],
    sink_input_ports: dict[str, list[tuple[str, str]]],
    port_offsets: dict[str, dict[str, list[tuple[str, float]]]],
    node_gap: float,
    layer_gap: float,
    direction: str,
    seed: int,
) -> tuple[dict[str, Any], dict[str, tuple[float, float, float, float]]]:
    """构造 ELK 图；返回 ``(graph, 组框的存档内容矩形表)``。"""
    by_id = {n.id: n for n in nodes}
    nested = _nesting(groups)
    group_by_id = {g.id: g for g in groups}

    # 节点归属：取几何上**最小的**包含框（嵌套时挂到最内层）。
    owner: dict[str, str | None] = {}
    for n in nodes:
        x, y = saved.get(n.id, (0.0, 0.0))
        r = (x, y, x + n.width, y + n.height)
        best, best_area = None, math.inf
        for g in groups:
            if _contains(_frame(g), r):
                area = g.width * g.height
                if area < best_area:
                    best, best_area = g.id, area
        owner[n.id] = best

    children_of: dict[str, list[str]] = {g.id: [] for g in groups}
    root_groups: list[str] = []
    for g in groups:
        parent = nested[g.id]
        (children_of[parent] if parent else root_groups).append(g.id)

    members: dict[str, list[str]] = {g.id: [] for g in groups}
    root_members: list[str] = []
    for n in nodes:
        gid = owner[n.id]
        (members[gid] if gid else root_members).append(n.id)

    # 存档内容矩形（用于派生 padding 与 model order 排序）
    content_rect: dict[str, tuple[float, float, float, float]] = {}
    for n in nodes:
        x, y = saved.get(n.id, (0.0, 0.0))
        content_rect[n.id] = (x, y, x + n.width, y + n.height)
    for g in groups:
        content_rect[g.id] = _frame(g)

    def model_key(item_id: str) -> tuple[float, float]:
        r = content_rect[item_id]
        return (r[1], r[0])

    port_offset_map = port_offsets or {}

    def node_json(nid: str) -> dict[str, Any]:
        n = by_id[nid]
        d: dict[str, Any] = {"id": nid, "width": n.width, "height": n.height}
        ports = port_offset_map.get(nid)
        if ports:
            items: list[dict[str, Any]] = []
            for side, key in (("in", "inputs"), ("out", "outputs")):
                for index, (name, offset) in enumerate(ports.get(key, [])):
                    x = 0.0 if side == "in" else n.width
                    items.append({
                        "id": _port_id(nid, side, name),
                        "x": x,
                        "y": offset,
                        "width": 4.0,
                        "height": 4.0,
                        "layoutOptions": {
                            "elk.port.side": "WEST" if side == "in" else "EAST",
                            "elk.port.index": str(index),
                        },
                    })
            if items:
                d["ports"] = items
                d["layoutOptions"] = {"elk.portConstraints": "FIXED_POS"}
        return d

    # 空组（无成员、无嵌套）：没有内容可排，按固定尺寸内容块参与布局，
    # 布局后回填为组框矩形（与 v2 修法一致）。它们**不再**作为容器出现，
    # 否则同一 id 会在 ELK 图里出现两次（DUPLICATE_ID）。
    empty_groups: dict[str, tuple[float, float, float, float]] = {
        g.id: (g.x, g.y, g.width, g.height)
        for g in groups
        if not members[g.id] and not children_of[g.id]
    }

    def group_json(gid: str) -> dict[str, Any]:
        g = group_by_id[gid]
        kids = members[gid] + children_of[gid]
        pad = _padding(g, [content_rect[k] for k in kids], saved)
        return {
            "id": gid,
            "layoutOptions": {
                "elk.padding": "[top={:.0f},left={:.0f},bottom={:.0f},right={:.0f}]".format(*pad),
                "elk.direction": direction,
            },
            "children": [node_json(m) for m in sorted(members[gid], key=model_key)]
                        + [group_json(c) for c in sorted(children_of[gid], key=model_key)
                           if c not in empty_groups],
        }

    root_children = [node_json(m) for m in sorted(root_members, key=model_key)]
    root_children += [group_json(g) for g in sorted(root_groups, key=model_key)
                      if g not in empty_groups]
    for gid, (_x, _y, w, h) in empty_groups.items():
        root_children.append({
            "id": gid,
            "width": max(w, 120.0),
            "height": max(h, 80.0),
        })

    # 边：锚的输入按**端口定义序**接线（端口名 → 该端点的端口 id），
    # 其余按节点到节点接（ELK 允许 edge 端点混用节点与端口）。
    port_name_of: dict[tuple[str, str], str] = {}
    for a, pairs in (sink_input_ports or {}).items():
        for src, name in pairs:
            port_name_of.setdefault((a, src), name)
    order_index: dict[str, dict[str, int]] = {}
    for a, order in (sink_input_order or {}).items():
        order_index[a] = {src: i for i, src in enumerate(order)}
    offset_by_name = {
        nid: {name: y for name, y in ports.get("inputs", [])}
        for nid, ports in port_offset_map.items()
    }

    edge_json: list[dict[str, Any]] = []
    for i, (u, v) in enumerate(edges):
        if u not in by_id or v not in by_id:
            continue
        target = v
        name = port_name_of.get((v, u))
        if name is not None and name in offset_by_name.get(v, {}):
            target = _port_id(v, "in", name)
        elif name is None and v in order_index and u in order_index[v]:
            # 只给了顺序没给端口名：按该节点输入端口定义序取第 idx 个
            idx = order_index[v][u]
            offs = port_offset_map.get(v, {}).get("inputs", [])
            if idx < len(offs):
                target = _port_id(v, "in", offs[idx][0])
        edge_json.append({"id": f"e{i}", "sources": [u], "targets": [target]})

    root: dict[str, Any] = {
        "id": "root",
        "layoutOptions": {
            "elk.algorithm": "layered",
            "elk.direction": direction,
            "elk.hierarchyHandling": "INCLUDE_CHILDREN",
            "elk.spacing.nodeNode": str(node_gap),
            "elk.layered.spacing.nodeNodeBetweenLayers": str(layer_gap),
            "elk.layered.nodePlacement.strategy": "BRANDES_KOEPF",
            "elk.layered.considerModelOrder.strategy": "NODES_AND_EDGES",
            "elk.layered.crossingMinimization.semiInteractive": "true",
            "elk.edgeRouting": EDGE_ROUTING,
            "elk.randomSeed": str(seed),
        },
        "children": root_children,
        "edges": edge_json,
    }
    return root, empty_groups


# ---------------------------------------------------------------------------
# 运行与回灌
# ---------------------------------------------------------------------------


def _flatten(
    res: dict[str, Any],
    ox: float = 0.0,
    oy: float = 0.0,
    out_nodes: dict[str, tuple[float, float, float, float]] | None = None,
    out_groups: dict[str, tuple[float, float, float, float]] | None = None,
) -> tuple[dict[str, tuple[float, float, float, float]], dict[str, tuple[float, float, float, float]]]:
    out_nodes = {} if out_nodes is None else out_nodes
    out_groups = {} if out_groups is None else out_groups
    for ch in res.get("children") or []:
        x = ox + float(ch.get("x", 0.0))
        y = oy + float(ch.get("y", 0.0))
        w = float(ch.get("width", 0.0))
        h = float(ch.get("height", 0.0))
        if ch.get("children"):
            out_groups[ch["id"]] = (x, y, w, h)
            _flatten(ch, x, y, out_nodes, out_groups)
        else:
            out_nodes[ch["id"]] = (x, y, w, h)
    return out_nodes, out_groups


async def _run(graph: dict[str, Any], timeout: float) -> dict[str, Any]:
    from pyelk import ELK  # 延迟导入：未装依赖时不影响其它布局路径

    async with ELK(timeout=timeout) as elk:
        return await elk.layout(graph)


def _new_plain_loop() -> asyncio.AbstractEventLoop:
    """建一个**非 Qt** 的事件循环（绕开 QtAsyncio 的 event-loop policy）。

    ``QtAsyncio.run`` 会全局安装 ``QAsyncioEventLoopPolicy``，此后
    ``asyncio.run`` / ``asyncio.new_event_loop`` 造出来的都是 ``QAsyncioEventLoop``；
    它靠 Qt 事件源驱动，在没有 Qt 事件循环的线程里 ``run_until_complete`` 会立刻
    返回并抛 ``Event loop stopped before Future completed``（实测日志
    2026-12-10 20:35）。这里直接实例化系统默认的循环类型，不受 policy 影响。
    """
    if sys.platform == "win32":
        return asyncio.ProactorEventLoop()
    return asyncio.SelectorEventLoop()


def _run_sync(graph: dict[str, Any], timeout: float) -> dict[str, Any]:
    """同步跑一次布局，兼容「调用线程已有事件循环」与 QtAsyncio 的 policy。

    本应用的 ``app.py`` 用 ``QtAsyncio.run`` 把 asyncio 循环骑在 Qt 事件循环上，
    所以热键回调**总是**处在运行中的循环里——同线程再起一个循环是不可能的，
    此时把这次布局丢到独立线程里用自己的（非 Qt）循环跑；没有运行中的循环
    （CLI/测试）就地跑。
    """
    def go() -> dict[str, Any]:
        loop = _new_plain_loop()
        try:
            return loop.run_until_complete(_run(graph, timeout))
        finally:
            loop.close()

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return go()
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="elk-layout") as pool:
        return pool.submit(go).result()


def layout_elk(
    nodes: list[GraphNode],
    edges: list[tuple[str, str]],
    groups: list[GroupBox],
    saved_positions: dict[str, tuple[float, float]],
    *,
    anchors: set[str] | None = None,
    sink_input_order: dict[str, list[str]] | None = None,
    sink_input_ports: dict[str, list[tuple[str, str]]] | None = None,
    port_offsets: dict[str, dict[str, list[tuple[str, float]]]] | None = None,
    direction: str = "RIGHT",
    node_gap: float = 40.0,
    layer_gap: float = 80.0,
    seed: int = 1,
    timeout: float = 60.0,
) -> tuple[dict[str, tuple[float, float]], dict[str, tuple[float, float, float, float]]]:
    """ELK 分层布局：返回 ``(节点坐标, 组框矩形)``（左上角坐标，已平移到非负）。

    Args:
        nodes: 普通节点（非背景板）与实际尺寸。
        edges: ``(source_id, target_id)``；端点不在 nodes 内的边忽略。
        groups: 背景板及其存档几何（内边距由存档几何派生）。
        saved_positions: 普通节点存档位置（归属判定、model order、内边距）。
        anchors: 语义终点 id 集（EXPORT 类节点）；只用于给输入接线到具体端口。
        sink_input_order: ``{终点: [直连输入 id，按端口定义序]}``。
        sink_input_ports: ``{终点: [(直连输入 id, 端口名)]}``，按端口定义序；
            给了它就用端口名精确接线（优先于 ``sink_input_order``）。
        port_offsets: ``{节点 id: {"inputs": [(port_name, y)], "outputs": [...]}}``，
            端口相对节点左上角的 y 偏移与实际定义序。**有端口的节点**才会拿到
            ``FIXED_POS``——这是「顶部基准」的唯一实现路径。
        direction: ``RIGHT``（默认，水平）。``DOWN`` 仅作 ELK 透传、**UI 不使用**：
            本项目节点端口固定左右、竖直形态节点已废弃，DOWN 下连线效果费解
            （ADR-0152 落地记录，用户 2026-12-10 裁定）。
        node_gap/layer_gap: 同层间距 / 层间距（像素）。
        seed: ``elk.randomSeed``，固定以保证确定性。
        timeout: 单次布局超时（秒）；worker 冷启动约 0.5–1.5 s。

    Returns:
        ``(positions, group_rects)``；空背景框也会出现在 ``group_rects`` 里。
    """
    anchors = set(anchors or ())
    sink_input_order = dict(sink_input_order or {})
    if not nodes and not groups:
        return {}, {}

    graph, empty_groups = _build_graph(
        nodes, edges, groups, saved_positions,
        anchors=anchors,
        sink_input_order=sink_input_order,
        sink_input_ports=dict(sink_input_ports or {}),
        port_offsets=port_offsets or {},
        node_gap=node_gap,
        layer_gap=layer_gap,
        direction=direction,
        seed=seed,
    )
    res = _run_sync(graph, timeout)
    rects_nodes, rects_groups = _flatten(res)

    pos: dict[str, tuple[float, float]] = {}
    for nid, (x, y, _w, _h) in rects_nodes.items():
        if nid in empty_groups:
            continue
        pos[nid] = (x, y)

    rects: dict[str, tuple[float, float, float, float]] = dict(rects_groups)
    for gid, (_sx, _sy, w, h) in empty_groups.items():
        flat = rects_nodes.get(gid)
        if flat is not None:
            rects[gid] = (flat[0], flat[1], flat[2], flat[3])
        else:  # 兜底：ELK 未返回时保留存档尺寸在原点
            rects[gid] = (0.0, 0.0, w, h)

    # 平移到非负（与 v2 的口径一致：结果直接 set_pos 到画布）。
    xs = [p[0] for p in pos.values()] + [r[0] for r in rects.values()]
    ys = [p[1] for p in pos.values()] + [r[1] for r in rects.values()]
    if xs and ys:
        dx, dy = min(xs), min(ys)
        if dx or dy:
            pos = {k: (x - dx, y - dy) for k, (x, y) in pos.items()}
            rects = {k: (x - dx, y - dy, w, h) for k, (x, y, w, h) in rects.items()}
    return pos, rects
