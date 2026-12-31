"""复合（分级）布局核心（core.compound_layout）纯计算测试：无 Qt。

验证契约：
- 几何分解：节点归最深包含框、组框嵌套成树；
- 终点锚定分层：终点直连输入同列（含菱形结构 A→B→锚 且 A→锚）、
  侧输出靠右、中游分叉叶子方向保持；
- 复合布局：节点/组框互不重叠、成员与嵌套框包含、方向单调
  （source 左 ≤ target 左）、端口序扇入、保护层不拆散终点输入列、
  nest_inset、确定性；
- 无锚退化：退回源侧最长路（平铺同款），方向保持；
- logo.json 真实场景回归（锚 = EXPORT 类节点，不依赖端口序）。

布局为纯函数，不需要 QApplication。
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from gif_node_studio.core.compound_layout import GroupBox, layout_compound
from gif_node_studio.core.graph_layout import GraphNode, _split_oversized_columns, _squarify_layers

pytestmark = pytest.mark.decision("151")  # 智能布局 v2（已归档，v3 另起）


def _gn(node_id: str, w: float = 180.0, h: float = 90.0) -> GraphNode:
    return GraphNode(node_id, w, h)


def _layout(nodes, edges, groups, saved, **kw):
    return layout_compound(nodes, edges, groups, saved, **kw)


def _rects(pos, by):
    return {nid: (x, y, x + by[nid].width, y + by[nid].height) for nid, (x, y) in pos.items()}


def _assert_no_overlap(pos, by, label: str = "") -> None:
    rects = _rects(pos, by)
    ids = list(rects)
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            a, b = rects[ids[i]], rects[ids[j]]
            overlap = a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
            assert not overlap, f"{label}: {ids[i]} × {ids[j]} 重叠"


def _assert_direction(pos, edges, label: str = "") -> None:
    for u, v in edges:
        if u in pos and v in pos:
            assert pos[u][0] <= pos[v][0] + 0.5, f"{label}: 边 {u}->{v} 方向反 {pos[u]} -> {pos[v]}"


def _contains(big, small):
    return big[0] <= small[0] and big[1] <= small[1] and small[2] <= big[2] and small[3] <= big[3]


def _rect_xywh(r):
    """(x, y, w, h) → (x1, y1, x2, y2)（组框矩形与 _contains 的坐标系对齐）。"""
    return (r[0], r[1], r[0] + r[2], r[1] + r[3])


# ---------------------------------------------------------------------------
# 终点锚定分层
# ---------------------------------------------------------------------------


def test_sink_fanin_diamond_strict_left() -> None:
    """菱形直连输入（A→B→S 且 A→S）：A 保持自然深度 2，严格位于 B 与 S 左侧。

    用户 2026-08 修订：不再把菱形输入钳制到与消费者同列——「节点恒位于
    所有输出目标左边」优先于扇入同列。
    """
    nodes = [_gn("a"), _gn("b"), _gn("s")]
    edges = [("a", "b"), ("a", "s"), ("b", "s")]
    pos, _ = _layout(nodes, edges, [], {}, anchors={"s"})
    assert pos["a"][0] < pos["b"][0], f"A 应在 B 左侧（不同列）: {pos['a']} vs {pos['b']}"
    assert pos["b"][0] < pos["s"][0], "终点应在最右"
    assert pos["a"][0] < pos["s"][0], "A 应在终点左侧"
    _assert_direction(pos, edges)


def test_sink_side_output_right_of_anchor() -> None:
    """终点下游侧输出（S→X 叶子）：X 在 S 右侧一列（不抢终点锚位）。"""
    nodes = [_gn("a"), _gn("s"), _gn("x")]
    edges = [("a", "s"), ("s", "x")]
    pos, _ = _layout(nodes, edges, [], {}, anchors={"s"})
    assert pos["s"][0] < pos["x"][0], f"侧输出应在终点右侧: {pos['s']} vs {pos['x']}"
    assert pos["a"][0] < pos["s"][0]
    _assert_direction(pos, edges)


def test_mid_pipeline_leaf_stays_right_of_ancestor() -> None:
    """中游分叉叶子（p→leaf，p 不达锚之外的边）：leaf 在核心祖先右侧。"""
    nodes = [_gn("c"), _gn("p"), _gn("leaf"), _gn("s")]
    edges = [("c", "p"), ("p", "s"), ("p", "leaf")]
    pos, _ = _layout(nodes, edges, [], {}, anchors={"s"})
    assert pos["p"][0] <= pos["leaf"][0], f"分叉叶子应在祖先右侧: {pos['p']} vs {pos['leaf']}"
    assert pos["leaf"][0] <= pos["s"][0] + 0.5 or pos["leaf"][0] >= pos["p"][0]
    _assert_direction(pos, edges)


def test_no_anchors_falls_back_to_longest_path() -> None:
    """无锚退化：退回源侧最长路（平铺同款），方向保持、不崩。"""
    nodes = [_gn(f"n{i}") for i in range(5)]
    edges = [(f"n{i}", f"n{i + 1}") for i in range(4)]
    pos, _ = _layout(nodes, edges, [], {})
    _assert_direction(pos, edges)
    _assert_no_overlap(pos, {n.id: n for n in nodes})


# ---------------------------------------------------------------------------
# 复合布局
# ---------------------------------------------------------------------------


def _nested_fixture():
    """外层 outer 含 inner；A 在 inner、B/C 在 outer；S 为终点（在 outer）。"""
    nodes = [_gn("a"), _gn("b"), _gn("c"), _gn("s")]
    # 存档几何：outer 包围 inner 与 b/c/s；inner 包围 a
    groups = [
        GroupBox("inner", 0, 0, 400, 300),
        GroupBox("outer", -20, -20, 900, 700),
    ]
    saved = {"a": (50, 50), "b": (50, 400), "c": (300, 400), "s": (500, 400)}
    edges = [("a", "b"), ("b", "c"), ("c", "s")]
    return nodes, edges, groups, saved


def test_compound_containment_and_direction() -> None:
    nodes, edges, groups, saved = _nested_fixture()
    pos, rects = _layout(nodes, edges, groups, saved, anchors={"s"})
    _assert_no_overlap(pos, {n.id: n for n in nodes})
    _assert_direction(pos, edges)
    # 成员包含：a 在 inner，b/c/s 在 outer，inner 在 outer
    inner = _rect_xywh(rects["inner"])
    outer = _rect_xywh(rects["outer"])
    assert _contains(inner, _rects(pos, {n.id: n for n in nodes})["a"]), "a 应含于 inner"
    for nid in ("b", "c", "s"):
        assert _contains(outer, _rects(pos, {n.id: n for n in nodes})[nid]), f"{nid} 应含于 outer"
    assert _contains(outer, inner), "inner 应含于 outer"


def test_compound_port_order_fanin() -> None:
    """终点输入列内次序 = sink_input_order（覆盖 barycenter）。"""
    nodes = [_gn(f"i{i}") for i in range(3)] + [_gn("s")]
    edges = [(f"i{i}", "s") for i in range(3)]
    # 端口序：i2、i0、i1（逆序）
    pos, _ = _layout(nodes, edges, [], {}, anchors={"s"}, sink_input_order={"s": ["i2", "i0", "i1"]})
    ys = {f"i{i}": pos[f"i{i}"][1] for i in range(3)}
    assert ys["i2"] < ys["i0"] < ys["i1"], f"端口序未生效: {ys}"
    xs = {pos[f"i{i}"][0] for i in range(3)}
    assert len(xs) == 1, "直连输入应同列"


def test_protected_fan_in_not_split() -> None:
    """保护层：终点直连输入列即使超过列高上限也不拆分。"""
    n = 12
    nodes = [_gn(f"i{i}") for i in range(n)] + [_gn("s")]
    edges = [(f"i{i}", "s") for i in range(n)]
    pos, _ = _layout(nodes, edges, [], {}, anchors={"s"})
    xs = {pos[f"i{i}"][0] for i in range(n)}
    assert len(xs) == 1, f"12 个直连输入应单列不拆: x 集合大小 {len(xs)}"
    assert pos["s"][0] > max(xs), "终点在输入列右侧"


def test_nest_inset_visible() -> None:
    """nest_inset：含嵌套子框的父框内边距加大 → 嵌套框明显内缩（非贴角）。

    直接断言绝对内缩不可靠（内容原点偏移 content_min 会吃掉一部分 pad），
    改为**单调性**断言：nest_inset 越大，嵌套框相对父框的左内缩越大。
    """

    def run(inset):
        nodes = [_gn("a"), _gn("b")]
        groups = [
            GroupBox("inner", 0, 0, 400, 300),
            GroupBox("outer", -20, -20, 900, 700),
        ]
        saved = {"a": (50, 50), "b": (50, 400)}
        edges = [("a", "b")]
        pos, rects = _layout(nodes, edges, groups, saved, nest_inset=inset)
        return rects["inner"][0] - rects["outer"][0], rects["inner"][1] - rects["outer"][1]

    left_small, top_small = run(30.0)
    left_big, top_big = run(160.0)
    assert left_big > left_small, f"nest_inset 应增大左内缩: {left_small} -> {left_big}"
    assert top_big > top_small, f"nest_inset 应增大上内缩: {top_small} -> {top_big}"
    assert left_big >= 60.0, f"大 nest_inset 下嵌套框应有明显左内缩: {left_big}"


def test_compound_deterministic() -> None:
    nodes, edges, groups, saved = _nested_fixture()
    kw = dict(anchors={"s"}, sink_input_order={"s": ["a", "b"]})
    p1, r1 = _layout(nodes, edges, groups, saved, **kw)
    p2, r2 = _layout(nodes, edges, groups, saved, **kw)
    assert p1 == p2 and r1 == r2


# ---------------------------------------------------------------------------
# 源节点下放（孤立节点贴近输出目标）+ 最短路径列数下限
# ---------------------------------------------------------------------------


def _columns(pos, ids):
    """按 x 坐标聚类为列索引（列差 = 几何列差）。"""
    xs = sorted({round(pos[n][0]) for n in ids})
    return {n: xs.index(round(pos[n][0])) for n in ids}


def test_fanout_node_strictly_left_of_all_consumers() -> None:
    """扇形扩散：同一节点输出到多种级别节点，恒位于所有输出目标左边。

    用户 2026-08 修订的核心诉求：f 同时喂浅层消费者 s1（近锚）与深层
    消费者 s2（远锚），f 必须严格位于两者左侧（无同列边）。
    """
    nodes = [_gn("f"), _gn("deep"), _gn("s1"), _gn("s2"), _gn("t")]
    # f → s1（浅，近锚）且 f → deep → s2 → t（深链）；s1/s2 都最终达锚。
    edges = [("f", "s1"), ("f", "deep"), ("deep", "s2"), ("s1", "t"), ("s2", "t")]
    pos, _ = _layout(nodes, edges, [], {}, anchors={"t"})
    xf = pos["f"][0]
    for c in ("s1", "s2"):
        assert xf < pos[c][0], f"f 应严格位于消费者 {c} 左侧: {xf} vs {pos[c][0]}"
    # 无同列边：任意边源 x < 目标 x
    for u, v in edges:
        assert pos[u][0] < pos[v][0], f"边 {u}->{v} 同列或反向: {pos[u]} vs {pos[v]}"
    _assert_direction(pos, edges)


def test_source_sink_isolated_node_near_consumer() -> None:
    """孤立源（入度 0）下放到消费者前一列：贴近输出目标（用户语义）。"""
    nodes = [_gn("s1"), _gn("s2"), _gn("s3"), _gn("mid"), _gn("t")]
    edges = [("s1", "t"), ("s2", "t"), ("s3", "mid"), ("mid", "t")]
    pos, _ = _layout(nodes, edges, [], {}, anchors={"t"})
    col = _columns(pos, [n.id for n in nodes])
    # 终点直连输入（s1/s2/mid）同列扇入；s3（孤立源）贴近 mid 前一列。
    assert col["s1"] == col["s2"] == col["mid"], f"终点直连输入应同列: {col}"
    assert col["s3"] == col["mid"] - 1, f"孤立源应贴近消费者前一列: {col}"
    assert col["t"] == col["mid"] + 1
    _assert_direction(pos, edges)
    _assert_no_overlap(pos, {n.id: n for n in nodes})


def test_source_sink_all_sources_join_consumer_prev_column() -> None:
    """logo 式多源扇入：全部源下放到消费者前一列（不堆层 0）。"""
    nodes = [_gn(f"src{i}") for i in range(4)] + [_gn("c1"), _gn("c2"), _gn("sink")]
    edges = [(f"src{i}", "c1") for i in range(2)] + [(f"src{i}", "c2") for i in range(2, 4)] + [("c1", "sink"), ("c2", "sink")]
    pos, _ = _layout(nodes, edges, [], {}, anchors={"sink"})
    col = _columns(pos, [n.id for n in nodes])
    # c1/c2 同为终点直连输入 → 同列；4 个源全部下放到其前一列。
    assert col["c1"] == col["c2"], f"消费者应同列: {col}"
    assert col["sink"] == col["c1"] + 1
    for i in range(4):
        assert col[f"src{i}"] == col["c1"] - 1, f"src{i} 应贴近消费者前一列: {col}"
    _assert_direction(pos, edges)


def test_longest_path_floor_not_compressed() -> None:
    """列数下限：层合并不得把源→终点链压到短于**最长**路径节点数。"""
    # 5 节点链 n0→n1→n2→n3→n4 + 旁路源 by→n2；锚 = n4。
    nodes = [_gn(f"n{i}", 80, 80) for i in range(5)] + [_gn("by", 80, 80)]
    edges = [(f"n{i}", f"n{i + 1}") for i in range(4)] + [("by", "n2")]
    pos, _ = _layout(nodes, edges, [], {}, anchors={"n4"}, max_aspect_ratio=2.2)
    col = _columns(pos, [n.id for n in nodes])
    # 链 n0→…→n4 最长路径 5 节点 → 5 列不可压缩（方形化目标列数仅 2）。
    xs = [col[f"n{i}"] for i in range(5)]
    assert len(set(xs)) == 5, f"链被压缩: {xs}"
    assert xs == sorted(xs), "链方向保持"
    _assert_direction(pos, edges)


def test_eps_membership_drift_tolerance() -> None:
    """几何容差：成员恰好越出框边几像素（视图尺寸漂移）仍归属原框。"""
    groups = [GroupBox("box", 0, 0, 200, 150)]
    a = GraphNode("a", 80, 40)
    b = GraphNode("b", 83, 40)  # 120+83=203 > 200：右缘越出框 3px
    saved = {"a": (20, 20), "b": (120, 20)}
    # eps=0：b 游离；eps=20：b 归属 box → 布局后 b 必在框内。
    _, rects1 = _layout([a, b], [], groups, saved, eps=20.0)
    pos1, _ = _layout([a, b], [], groups, saved, eps=20.0)
    box = rects1["box"]
    b1 = pos1["b"]
    assert box[0] - 1e-6 <= b1[0] and b1[0] + b.width <= box[0] + box[2] + 1e-6, "eps 模式下 b 应在框内"
    assert box[1] - 1e-6 <= b1[1] and b1[1] + b.height <= box[1] + box[3] + 1e-6, "eps 模式下 b 应在框内"


# ---------------------------------------------------------------------------
# graph_layout protected 参数（复合布局复用入口）
# ---------------------------------------------------------------------------


def test_squarify_protected_layer_not_merged() -> None:
    """_squarify_layers(protected=...)：含保护节点的层不与相邻层合并。"""
    layers = [["a"], ["p"], ["b", "c"], ["d"]]
    merged = _squarify_layers(
        layers,
        node_count=5,
        node_sizes=[(10.0, 10.0)] * 5,
        max_aspect_ratio=2.2,
        protected={"p"},
    )
    # 保护层 p 必须保持独立单层
    assert [col for col in merged if "p" in col] == [["p"]], f"保护层被合并: {merged}"
    # 其余层仍可合并（对比：无保护时 p 会被吞并）
    merged_free = _squarify_layers(layers, 5, [(10.0, 10.0)] * 5, max_aspect_ratio=2.2)
    assert [col for col in merged_free if "p" in col] != [["p"]], "无保护时应有合并发生"


def test_split_protected_column_not_split() -> None:
    """_split_oversized_columns(protected=...)：含保护节点的列不拆。"""
    layers = [["i0", "i1", "i2", "i3", "i4"]]
    layer_of = {"i0": 0, "i1": 0, "i2": 0, "i3": 0, "i4": 0}
    out = _split_oversized_columns(layers, layer_of, max_per_column=2, protected={"i0", "i1", "i2", "i3", "i4"})
    assert len(out) == 1 and len(out[0]) == 5, f"保护列被拆: {out}"
    out2 = _split_oversized_columns(layers, layer_of, max_per_column=2)
    assert len(out2) >= 3, f"无保护时应拆分: {out2}"


# ---------------------------------------------------------------------------
# logo.json 真实场景回归
# ---------------------------------------------------------------------------


def test_logo_preset_compound_scene() -> None:
    """logo.json（用户重排版：60 节点 / 10 背景框 / 2 组嵌套 / 59 边）回归。

    锚 = EXPORT 类节点（IconComposeNode / GifExportNode，与 registry
    EXPORT_KIND 对应）；不依赖端口序（端口序由合成场景覆盖）。
    """
    preset = Path(__file__).resolve().parent.parent / "src" / "gif_node_studio" / "node_presets" / "logo.json"
    data = json.loads(preset.read_text(encoding="utf-8"))
    export_types = {"anime_gif.IconComposeNode", "anime_gif.GifExportNode"}
    nodes: list[GraphNode] = []
    groups: list[GroupBox] = []
    saved: dict[str, tuple[float, float]] = {}
    anchors: set[str] = set()
    for nid, nd in data["nodes"].items():
        x, y = nd["pos"]
        if "BackdropNode" in str(nd.get("type_")):
            groups.append(GroupBox(nid, x, y, nd["width"], nd["height"]))
        else:
            nodes.append(GraphNode(nid, nd["width"], nd["height"]))
            saved[nid] = (x, y)
            if nd.get("type_") in export_types:
                anchors.add(nid)
    edges = [(c["out"][0], c["in"][0]) for c in data["connections"]]
    assert len(nodes) == 50 and len(groups) == 10 and len(edges) == 59
    assert len(anchors) == 2

    pos, rects = _layout(nodes, edges, groups, saved, anchors=anchors)

    by = {n.id: n for n in nodes}
    _assert_no_overlap(pos, by, "logo")
    _assert_direction(pos, edges, "logo")

    # 成员包含（最深归属）与嵌套框包含
    def _group_rect(g: GroupBox):
        return (g.x, g.y, g.x + g.width, g.y + g.height)

    depth = {}
    for g in groups:
        depth[g.id] = sum(1 for g2 in groups if g2.id != g.id and _contains(_group_rect(g2), _group_rect(g)))

    def deepest(nid):
        x, y = pos[nid]
        r = (x, y, x + by[nid].width, y + by[nid].height)
        best, bestd = None, -1
        for gid in rects:
            gr = _rect_xywh(rects[gid])
            if _contains(gr, r) and depth[gid] > bestd:
                best, bestd = gid, depth[gid]
        return best

    for nid in by:
        g = deepest(nid)
        assert g is not None, f"节点 {nid} 未落入任何组框"
        r = (pos[nid][0], pos[nid][1], pos[nid][0] + by[nid].width, pos[nid][1] + by[nid].height)
        assert _contains(_rect_xywh(rects[g]), r)

    # 嵌套框（depth>0）在父框内
    groups_by_id = {g.id: g for g in groups}
    for gid, gr_ in rects.items():
        if depth[gid] == 0:
            continue
        par = None
        for g2 in groups:
            if g2.id != gid and _contains(_group_rect(g2), _group_rect(groups_by_id[gid])):
                par = g2.id
        assert par is not None and _contains(_rect_xywh(rects[par]), _rect_xywh(rects[gid])), f"嵌套框 {gid} 逃出父框"

    # 终点扇入（用户 2026-08 修订）：7 直连输入全部严格位于 ICO 合成 左侧，
    # 呈扇入带（自然深度分层，≤3 列）；菱形节点 A 通道合并 2（自然深度 2）
    # 严格位于其消费者 分辨率统一 18/12/13/14 左侧。
    icon = next(nid for nid in anchors if data["nodes"][nid]["name"] == "ICO 合成")
    inputs = {c["out"][0] for c in data["connections"] if c["in"][0] == icon}
    assert len(inputs) == 7
    for i in inputs:
        assert pos[i][0] < pos[icon][0], f"直连输入 {i} 应在 ICO 合成 左侧"
    xs = {pos[i][0] for i in inputs}
    assert len(xs) <= 3, f"7 输入应为扇入带（≤3 列）: x 集合大小 {len(xs)}"
    merge2 = next(nid for nid in by if data["nodes"][nid]["name"] == "A 通道合并 2")
    for nm in ("分辨率统一 18", "分辨率统一 12", "分辨率统一 13", "分辨率统一 14"):
        cid = next(nid for nid in by if data["nodes"][nid]["name"] == nm)
        assert pos[merge2][0] < pos[cid][0], f"A 通道合并 2 应位于 {nm} 左侧"

def test_empty_group_treated_as_unconnected_node() -> None:
    """空背景框（无成员）不炸布局，按「未连接节点」参与排布并保留自己的尺寸。

    实测故障：空背景框进入布局时 ``_saved_member_bbox`` 对空成员集求 min →
    ValueError（logs/app.log 2026-11-12 13:58），用户表现为「有空的背景框就
    不能自动布局」。期望行为（用户裁定）：把它当作一个未连接的节点布置。
    """
    a, b = _gn("a"), _gn("b")
    nodes = [a, b]
    edges = [("a", "b")]
    # 空框必须**不含**任何节点（几何上远离），否则它就不是空框了
    empty = GroupBox("g_empty", 0.0, 900.0, 420.0, 260.0)
    saved = {"a": (0.0, 0.0), "b": (400.0, 0.0)}

    pos, rects = _layout(nodes, edges, [empty], saved, anchors={"b"})

    assert set(pos) == {"a", "b"}, "普通节点应全部排布"
    assert "g_empty" in rects, "空背景框也必须返回矩形"
    w, h = rects["g_empty"][2], rects["g_empty"][3]
    assert w >= 119.0 and h >= 79.0, f"空背景框应保留自身尺寸（≥120×80），实际 {w}x{h}"
    _assert_no_overlap(pos, {n.id: n for n in nodes}, "empty-group")
    _assert_direction(pos, edges, "empty-group")
    # 空框与节点不重叠（它被当作一个不连接的 item 单独摆放）
    gr = _rect_xywh(rects["g_empty"])
    for nid, (x, y) in pos.items():
        nr = (x, y, x + nodes[0].width, y + nodes[0].height)
        overlap = gr[0] < nr[2] and nr[0] < gr[2] and gr[1] < nr[3] and nr[1] < gr[3]
        assert not overlap, f"空背景框与节点 {nid} 重叠"
