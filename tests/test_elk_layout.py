"""ELK 布局后端（ADR-0152）纯计算测试。

守护的是 ADR-0152 里**仍然成立**的语义层契约，不涉及它明确放弃的两条
（终点直连输入同列率、带次序 = 存档 y 序）：

1. 无遮挡、方向单调（任意边 ``x(u)+w(u) <= x(v)``）；
2. 巢套组的包含关系与组框互不遮挡；空背景框按固定尺寸参与布局；
3. 单端口链式边的**端口对齐**（顶部基准：Δy < 1px）——这是换 ELK 的直接动因；
4. 终点扇入：直连输入同列（星形图上成立）、列内 y 序 = 端口定义序；
5. 确定性：同输入两次逐坐标一致。
"""

from __future__ import annotations

import asyncio

import pytest

from gif_node_studio.core.compound_layout import GroupBox
from gif_node_studio.core.elk_layout import layout_elk
from gif_node_studio.core.graph_layout import GraphNode

pytestmark = pytest.mark.decision("152")

PORTS = [256, 128, 64, 48, 32, 24, 16]
PORT_OFF = 26.0
PORT_STEP = 49.0


def _overlaps(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _assert_no_overlap(pos, nodes, label: str) -> None:
    by_id = {n.id: n for n in nodes}
    ids = list(pos)
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            a, b = ids[i], ids[j]
            ra = (pos[a][0], pos[a][1], pos[a][0] + by_id[a].width, pos[a][1] + by_id[a].height)
            rb = (pos[b][0], pos[b][1], pos[b][0] + by_id[b].width, pos[b][1] + by_id[b].height)
            assert not _overlaps(ra, rb), f"{label}: {a} 与 {b} 重叠"


def test_chain_ports_top_aligned_and_direction() -> None:
    """单端口链 a→b→c：两端端口都在 y=26，顶部基准成立（Δy < 1px）。

    中心对齐会让高矮不同的节点端口错开（实测 §5.1：Δcenter = 150px）；ELK 的
    ``FIXED_POS`` 端口约束把节点顶对齐，这是本项目连线的视觉前提。
    """
    a, b, c = GraphNode("a", 200.0, 300.0), GraphNode("b", 300.0, 600.0), GraphNode("c", 260.0, 420.0)
    offsets = {"outputs": [("out", PORT_OFF)], "inputs": [("in", PORT_OFF)]}
    pos, _ = layout_elk(
        [a, b, c], [("a", "b"), ("b", "c")], [], {"a": (0.0, 0.0), "b": (400.0, 0.0), "c": (800.0, 0.0)},
        port_offsets={"a": {"outputs": [("out", PORT_OFF)]},
                      "b": offsets,
                      "c": {"inputs": [("in", PORT_OFF)]}},
    )
    assert abs(pos["a"][1] - pos["b"][1]) < 1.0, f"a/b 端口错开：{pos['a']} vs {pos['b']}"
    assert abs(pos["b"][1] - pos["c"][1]) < 1.0, f"b/c 端口错开：{pos['b']} vs {pos['c']}"
    assert pos["a"][0] + a.width <= pos["b"][0], "方向违例 a→b"
    assert pos["b"][0] + b.width <= pos["c"][0], "方向违例 b→c"


def test_fan_in_same_column_and_port_order() -> None:
    """7 源 → ICO 终点：直连输入同列，列内 y 序 = 端口定义序（512→16）。"""
    ports = [512] + PORTS
    offsets = [(str(p), PORT_OFF + i * PORT_STEP) for i, p in enumerate(ports)]

    sources = [GraphNode(f"s{i}", 265.0, 378.0) for i in range(7)]
    ico = GraphNode("ico", 300.0, 430.0)
    edges = [(f"s{i}", "ico") for i in range(7)]
    saved = {f"s{i}": (float(i * 120), float(i * 70)) for i in range(7)}
    saved["ico"] = (900.0, 300.0)
    port_offsets = {f"s{i}": {"outputs": [("序列图片", PORT_OFF)]} for i in range(7)}
    port_offsets["ico"] = {"inputs": offsets}

    pos, _ = layout_elk(
        sources + [ico], edges, [], saved,
        anchors={"ico"},
        sink_input_order={"ico": [f"s{i}" for i in range(7)]},
        sink_input_ports={"ico": [(f"s{i}", str(ports[i])) for i in range(7)]},
        port_offsets=port_offsets,
    )
    xs = {round(pos[f"s{i}"][0], 1) for i in range(7)}
    assert len(xs) == 1, f"直连输入不在同列：x = {sorted(xs)}"
    assert pos["ico"][0] >= max(pos[f"s{i}"][0] for i in range(7)), "终点不在输入右侧"
    by_y = sorted(range(7), key=lambda i: pos[f"s{i}"][1])
    assert by_y == list(range(7)), f"同列 y 序 ≠ 端口定义序：{by_y}"
    _assert_no_overlap(pos, sources + [ico], "fan-in")


def test_groups_nesting_and_empty_group() -> None:
    """嵌套组：成员被父框包含、两框不交叉；空背景框保留存档尺寸参与布局。"""
    a, b = GraphNode("a", 265.0, 378.0), GraphNode("b", 265.0, 378.0)
    inner = GroupBox("inner", 100.0, 100.0, 800.0, 600.0)
    outer = GroupBox("outer", 0.0, 0.0, 1200.0, 900.0)
    empty = GroupBox("empty", 2000.0, 0.0, 420.0, 260.0)
    saved = {"a": (150.0, 150.0), "b": (450.0, 150.0)}

    pos, rects = layout_elk(
        [a, b], [("a", "b")], [inner, outer, empty], saved,
    )
    for gid in ("inner", "outer"):
        x, y, w, h = rects[gid]
        for nid in ("a", "b"):
            nx, ny = pos[nid]
            n = {"a": a, "b": b}[nid]
            assert x <= nx and y <= ny and nx + n.width <= x + w and ny + n.height <= y + h, (
                f"{nid} 逃出 {gid}：({nx},{ny}) vs ({x},{y},{w},{h})"
            )
    ix, iy, iw, ih = rects["inner"]
    ox, oy, ow, oh = rects["outer"]
    assert ox <= ix and oy <= iy and ix + iw <= ox + ow and iy + ih <= oy + oh, "inner 未嵌在 outer 内"
    assert "empty" in rects, "空背景框必须返回矩形"
    ex, ey, ew, eh = rects["empty"]
    assert ew >= 120.0 and eh >= 80.0, f"空背景框尺寸被压小：{ew}×{eh}"
    assert not _overlaps((ex, ey, ex + ew, ey + eh),
                         (ox, oy, ox + ow, oy + oh)), "空背景框与组框重叠"


def test_deterministic() -> None:
    """确定性：同输入两次逐坐标一致（``elk.randomSeed`` 固定）。"""
    nodes = [GraphNode(f"n{i}", 265.0, 378.0) for i in range(6)]
    edges = [("n0", "n3"), ("n1", "n3"), ("n2", "n4"), ("n3", "n5"), ("n4", "n5")]
    saved = {f"n{i}": (float(i * 100), float((i % 3) * 200)) for i in range(6)}
    first, _ = layout_elk(nodes, edges, [], saved)
    second, _ = layout_elk(nodes, edges, [], saved)
    assert first == second


def test_layout_elk_inside_running_event_loop() -> None:
    """调用线程已有 asyncio 循环时（QtAsyncio 常驻）仍能出结果。

    回归：实测日志 2026-12-10 20:28 抛
    ``asyncio.run() cannot be called from a running event loop``，布局静默回退 v2。
    热键回调总是处在 ``QtAsyncio.run`` 的循环里，所以这条路径是生产主路径。
    """
    nodes = [GraphNode("a", 265.0, 378.0), GraphNode("b", 265.0, 378.0)]

    async def inside_loop():
        return layout_elk(nodes, [("a", "b")], [], {"a": (0.0, 0.0), "b": (400.0, 0.0)})

    pos, _ = asyncio.run(inside_loop())
    assert set(pos) == {"a", "b"}, f"运行中的循环里没拿到布局结果：{pos}"
    assert pos["a"][0] + nodes[0].width <= pos["b"][0], "方向违例（循环内路径）"

