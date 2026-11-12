"""智能布局核心（core.graph_layout）纯计算测试：无 Qt、无 QApplication。

验证契约：
- 确定性：同输入两次结果逐坐标一致（barycenter 固定轮数 + 稳定排序）；
- 互不遮挡：任意两节点矩形不相交，且间距不小于对应 gap（紧凑）；
- 方向保持：跨层边在主轴上单调（source 列 < target 列）；
- 方形化：链式图被合并为接近方形（列数 ≈ round(sqrt(N))，宽高比有界）；
- 多连通分量：各自布局、互不相交；
- 垂直方向与水平方向对称。

布局为纯函数，不需要 QApplication（offscreen 字体陷阱与本模块无关）。
"""

from __future__ import annotations

import math

import pytest

from gif_node_studio.core.graph_layout import GraphNode, layout_graph

pytestmark = pytest.mark.decision("108")


def _chain(n: int, w: float = 180.0, h: float = 90.0) -> tuple[list[GraphNode], list[tuple[str, str]]]:
    nodes = [GraphNode(f"n{i}", w, h) for i in range(n)]
    edges = [(f"n{i}", f"n{i + 1}") for i in range(n - 1)]
    return nodes, edges


def _assert_no_overlap(pos, nodes, label: str = "") -> None:
    by = {node.id: node for node in nodes}
    rects = {
        node_id: (x, y, x + by[node_id].width, y + by[node_id].height)
        for node_id, (x, y) in pos.items()
    }
    for a_id, (ax1, ay1, ax2, ay2) in rects.items():
        for b_id, (bx1, by1, bx2, by2) in rects.items():
            if a_id >= b_id:
                continue
            overlap = ax1 < bx2 and bx1 < ax2 and ay1 < by2 and by1 < ay2
            assert not overlap, f"{label}: 节点 {a_id} 与 {b_id} 重叠 {rects[a_id]} vs {rects[b_id]}"


def _assert_direction(pos, edges) -> None:
    for source, target in edges:
        assert pos[source][0] <= pos[target][0] + 0.5, (
            f"边 {source}->{target} 方向错误: {pos[source]} -> {pos[target]}"
        )


def _bbox(pos, nodes) -> tuple[float, float]:
    by = {node.id: node for node in nodes}
    return (
        max(x + by[node_id].width for node_id, (x, _) in pos.items()),
        max(y + by[node_id].height for node_id, (_, y) in pos.items()),
    )


def test_deterministic() -> None:
    nodes, edges = _chain(12)
    pos1 = layout_graph(nodes, edges)
    pos2 = layout_graph(nodes, edges)
    assert pos1 == pos2


def test_chain_squarified() -> None:
    n = 10
    nodes, edges = _chain(n)
    pos = layout_graph(nodes, edges)
    columns = sorted({x for x, _ in pos.values()})
    # 方形化：列数收敛到尺寸比例目标附近（不再 10 列长条）。
    # 测试节点 180×90（宽>高）→ avg_h/avg_w=0.5 → T≈2，列数应 ≤ 3。
    assert len(columns) <= 3, f"链仍过长条: {len(columns)} 列"
    width, height = _bbox(pos, nodes)
    assert 0.5 < width / height < 2.5, f"链宽高比异常: {width}×{height}"
    _assert_no_overlap(pos, nodes)
    _assert_direction(pos, edges)


def test_chain_no_overlap_and_compact() -> None:
    nodes, edges = _chain(20)
    pos = layout_graph(nodes, edges)
    _assert_no_overlap(pos, nodes, "chain20")
    by = {node.id: node for node in nodes}
    # 同列（x 相同）节点间距 = v_gap 附近（紧凑，不超 1.5×v_gap + 节点高）。
    columns: dict[float, list[str]] = {}
    for node_id, (x, _) in pos.items():
        columns.setdefault(x, []).append(node_id)
    for x, col in columns.items():
        col_sorted = sorted(col, key=lambda nid: pos[nid][1])
        for a, b in zip(col_sorted, col_sorted[1:]):
            gap = pos[b][1] - (pos[a][1] + by[a].height)
            assert 0 <= gap <= 1.5 * 24 + 1, f"同列间距异常: {a}->{b} gap={gap}"


def test_fan_in_split_columns() -> None:
    # 6 输入 → 1 输出：源节点就近下放后输入层聚集，列拆分把超限列切开，
    # 每列不超过上限（不再要求全部同列——那会把列撑成极端高条）。
    nodes = [GraphNode(f"in{i}", 180, 90) for i in range(6)] + [GraphNode("out", 200, 120)]
    edges = [(f"in{i}", "out") for i in range(6)]
    pos = layout_graph(nodes, edges)
    by = {node.id: node for node in nodes}
    columns: dict[float, list[str]] = {}
    for node_id, (x, _) in pos.items():
        columns.setdefault(x, []).append(node_id)
    assert max(len(col) for col in columns.values()) <= 4, "列高超出上限"
    _assert_no_overlap(pos, nodes, "fanin")
    _assert_direction(pos, edges)
    # 输出端在输入右侧（方向保持）。
    assert pos["out"][0] > max(pos[f"in{i}"][0] for i in range(6))


def test_fan_out_split_columns() -> None:
    nodes = [GraphNode("src", 200, 120)] + [GraphNode(f"out{i}", 180, 90) for i in range(5)]
    edges = [("src", f"out{i}") for i in range(5)]
    pos = layout_graph(nodes, edges)
    columns: dict[float, list[str]] = {}
    for node_id, (x, _) in pos.items():
        columns.setdefault(x, []).append(node_id)
    assert max(len(col) for col in columns.values()) <= 4, "列高超出上限"
    _assert_no_overlap(pos, nodes, "fanout")
    _assert_direction(pos, edges)


def test_multi_components_disjoint() -> None:
    nodes = [
        GraphNode("a1", 100, 50), GraphNode("a2", 100, 50),
        GraphNode("b1", 120, 60), GraphNode("b2", 120, 60), GraphNode("b3", 120, 60),
    ]
    edges = [("a1", "a2"), ("b1", "b2"), ("b2", "b3")]
    pos = layout_graph(nodes, edges)
    _assert_no_overlap(pos, nodes, "components")
    # 两个分量 y 区间互不相交（水平方向分量沿 y 堆叠）。
    a_ys = [pos[nid][1] for nid in ("a1", "a2")]
    b_ys = [pos[nid][1] for nid in ("b1", "b2", "b3")]
    assert max(a_ys) < min(b_ys) or max(b_ys) < min(a_ys)


def test_isolated_nodes_stacked() -> None:
    nodes = [GraphNode(f"i{n}", 120, 60) for n in range(4)]
    pos = layout_graph(nodes, [])
    ys = sorted(pos[f"i{n}"][1] for n in range(4))
    assert len(set(ys)) == 4, "孤立节点应各自成行"
    _assert_no_overlap(pos, nodes, "isolated")


def test_vertical_direction() -> None:
    nodes, edges = _chain(8)
    pos_h = layout_graph(nodes, edges, direction="horizontal")
    pos_v = layout_graph(nodes, edges, direction="vertical")
    _assert_no_overlap(pos_v, nodes, "vertical")
    # 垂直方向：跨层边 y 递增。
    for source, target in edges:
        assert pos_v[source][1] <= pos_v[target][1] + 0.5
    # 垂直方向同样确定性。
    assert pos_v == layout_graph(nodes, edges, direction="vertical")
    # 非退化：布局后节点不是全部堆在原点。
    assert any(pos_v[nid] != (0.0, 0.0) for nid, _ in pos_v.items() if nid != "n0")


def test_varying_sizes() -> None:
    # 大节点撑列宽，邻居列不被遮挡。
    nodes = [
        GraphNode("big", 400, 400),
        GraphNode("a", 100, 50),
        GraphNode("b", 100, 50),
        GraphNode("c", 100, 50),
    ]
    edges = [("big", "a"), ("big", "b"), ("big", "c")]
    pos = layout_graph(nodes, edges)
    _assert_no_overlap(pos, nodes, "varying")
    # big 的列宽应容纳 400px 宽节点。
    big_x = pos["big"][0]
    for nid in ("a", "b", "c"):
        assert pos[nid][0] >= big_x + 400 + 79, f"下游列被大节点遮挡: {nid}"


def test_empty_and_single() -> None:
    assert layout_graph([], []) == {}
    pos = layout_graph([GraphNode("a", 100, 50)], [])
    assert pos == {"a": (0.0, 0.0)}


def test_unknown_edge_ignored() -> None:
    nodes, edges = _chain(3)
    edges.append(("ghost", "n0"))
    edges.append(("n2", "ghost2"))
    pos = layout_graph(nodes, edges)
    assert set(pos) == {"n0", "n1", "n2"}
    _assert_no_overlap(pos, nodes, "ghost")


def test_logo_preset_scene() -> None:
    """logo.json 真实场景（50 节点、19 输入源、多并行链）回归：
    无重叠、近方形、源节点就近（非全部堆第一列）、无反向边。

    用预设的节点尺寸与边（纯计算，不需要 QApplication）。
    """
    import json
    from pathlib import Path

    preset = Path(__file__).resolve().parent.parent / "src" / "gif_node_studio" / "node_presets" / "logo.json"
    data = json.loads(preset.read_text(encoding="utf-8"))
    studio = {nid: v for nid, v in data["nodes"].items() if "Backdrop" not in v["type_"]}
    edges = [(c["out"][0], c["in"][0]) for c in data["connections"]]
    edges = [(s, t) for s, t in edges if s in studio and t in studio]
    nodes = [GraphNode(nid, v["width"], v["height"]) for nid, v in studio.items()]
    pos = layout_graph(nodes, edges)

    _assert_no_overlap(pos, nodes, "logo")
    _assert_direction(pos, edges)
    # 近方形：宽高比在 0.5~2.2 之间（不再极端高长条/宽长条）。
    width, height = _bbox(pos, nodes)
    assert 0.5 < width / height < 2.2, f"logo 布局宽高比异常: {width}×{height}"
    # 输入源就近：第一列节点数远少于 19 个源（源分散到各自下游前列）。
    first_col = min(x for x, _ in pos.values())
    first_col_count = sum(1 for (x, _) in pos.values() if x == first_col)
    assert first_col_count < 10, f"第一列仍聚集 {first_col_count} 个输入源"
