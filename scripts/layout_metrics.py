"""智能布局指标对照（手动入口，不接 CI；见 docs/testing.md）。

对同一份节点方案跑 v2（复合分级）与 ELK（layered）两套后端，打印**同口径**指标，
需要时离屏渲染三张对照图（手排 / v2 / ELK）。用于调 `node_gap` / `layer_gap` /
后续 `wrapping` 时判断得失，不作为验收闸门（外观验收归目检，见 ADR-0152）。

用法：
    uv run python scripts/layout_metrics.py                       # 默认 node_presets/logo.json
    uv run python scripts/layout_metrics.py --preset 超级键.json   # 指定方案（node_presets/ 或绝对路径）
    uv run python scripts/layout_metrics.py --render .tmp/lm      # 追加三张 PNG

指标口径（与 docs/research/compound-layout-feasibility.md 一致）：
- 尺寸 / 高宽比：全部节点与组框的包围盒；
- 跨列交叉：两条边的 x 次序相反即计一次（全局成对）；
- 终点输入列数：终点直连输入落在几个不同的 x 上；
- 带次序命中：顶层组按布局 y 的次序与按存档 y 的次序逐项比较（**只作记录**：
  用户已裁定手排次序不再作为参照）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from gif_node_studio.core.compound_layout import GroupBox, layout_compound  # noqa: E402
from gif_node_studio.core.elk_layout import layout_elk  # noqa: E402
from gif_node_studio.core.graph_layout import GraphNode  # noqa: E402

PRESET_DIR = ROOT / "src" / "gif_node_studio" / "node_presets"
EXPORT_SUFFIXES = ("IconComposeNode", "GifExportNode")
PORT_OFF = 26.0
PORT_STEP = 49.0


def load_preset(path: Path):
    """读 NodeGraphQt 方案 → (节点, 边, 组框, 存档位置, 锚, 名字, 端口表)。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    nodes: list[GraphNode] = []
    groups: list[GroupBox] = []
    saved: dict[str, tuple[float, float]] = {}
    names: dict[str, str] = {}
    anchors: set[str] = set()
    for nid, nd in data["nodes"].items():
        x, y = nd["pos"]
        names[nid] = nd.get("name") or nid
        type_name = str(nd.get("type_", ""))
        if "BackdropNode" in type_name:
            groups.append(GroupBox(nid, x, y, nd["width"], nd["height"]))
        else:
            nodes.append(GraphNode(nid, nd["width"], nd["height"]))
            saved[nid] = (x, y)
            if type_name.rsplit(".", 1)[-1] in EXPORT_SUFFIXES:
                anchors.add(nid)
    edges = [(c["out"][0], c["in"][0]) for c in data["connections"]]
    return data, nodes, edges, groups, saved, anchors, names


def synth_ports(nodes, data) -> tuple[dict, dict]:
    """按「端口定义序 + 每级 49px」合成端口几何与终点接线表。

    方案文件只存尺寸与连线端口名，不含端口坐标；真机由 UI 层从 view 采集。
    这里只要求**次序**正确（数字端口按数值降序 = 定义序，如 ICO 的 512→16）。
    """
    ins: dict[str, list[str]] = {}
    outs: set[str] = set()
    for c in data["connections"]:
        ins.setdefault(c["in"][0], []).append(str(c["in"][1]))
        outs.add(c["out"][0])
    offsets: dict[str, dict[str, list[tuple[str, float]]]] = {}
    for n in nodes:
        geom: dict[str, list[tuple[str, float]]] = {}
        if n.id in ins:
            ports = sorted(set(ins[n.id]), key=lambda p: -(int(p) if p.isdigit() else 0))
            geom["inputs"] = [(p, PORT_OFF + i * PORT_STEP) for i, p in enumerate(ports)]
        if n.id in outs:
            geom["outputs"] = [("序列图片", PORT_OFF)]
        if geom:
            offsets[n.id] = geom
    sink_ports: dict[str, list[tuple[str, str]]] = {}
    for nid, ports in ins.items():
        if len(ports) > 1:
            pairs = [(c["out"][0], str(c["in"][1])) for c in data["connections"] if c["in"][0] == nid]
            pairs.sort(key=lambda t: -(int(t[1]) if t[1].isdigit() else 0))
            sink_ports[nid] = pairs
    return offsets, sink_ports


def metrics(pos, grects, nodes, edges, groups, saved, anchors, names) -> dict:
    by = {n.id: n for n in nodes}
    rect = {n: (x, y, x + by[n].width, y + by[n].height) for n, (x, y) in pos.items()}

    def overlap(a, b):
        return a[0] < b[2] - 0.5 and b[0] < a[2] - 0.5 and a[1] < b[3] - 0.5 and b[1] < a[3] - 0.5

    ids = list(rect)
    node_overlaps = sum(
        1 for i in range(len(ids)) for j in range(i + 1, len(ids))
        if overlap(rect[ids[i]], rect[ids[j]])
    )
    dir_violations = sum(
        1 for u, v in edges if u in pos and v in pos and pos[u][0] >= pos[v][0] - 0.5
    )

    gr = {g: (r[0], r[1], r[0] + r[2], r[1] + r[3]) for g, r in grects.items()}
    gb = {g.id: g for g in groups}
    ancestors = set()
    for a in gr:
        for b in gr:
            if a != b and a in gb and b in gb:
                ga, gbb = gb[a], gb[b]
                ra = (ga.x, ga.y, ga.x + ga.width, ga.y + ga.height)
                rb = (gbb.x, gbb.y, gbb.x + gbb.width, gbb.y + gbb.height)
                if ra[0] <= rb[0] and ra[1] <= rb[1] and ra[2] >= rb[2] and ra[3] >= rb[3]:
                    ancestors.add((a, b))
    gl = list(gr)
    group_overlaps = sum(
        1 for i in range(len(gl)) for j in range(i + 1, len(gl))
        if (gl[i], gl[j]) not in ancestors and (gl[j], gl[i]) not in ancestors
        and overlap(gr[gl[i]], gr[gl[j]])
    )

    # 成员是否留在其存档判定的最深框内
    depth = {}
    for g in groups:
        rg = (g.x, g.y, g.x + g.width, g.y + g.height)
        depth[g.id] = sum(
            1 for g2 in groups if g2.id != g.id and (
                g2.x <= rg[0] and g2.y <= rg[1]
                and g2.x + g2.width >= rg[2] and g2.y + g2.height >= rg[3])
        )
    escapes = 0
    for n in nodes:
        x, y = saved[n.id]
        r = (x, y, x + by[n.id].width, y + by[n.id].height)
        best, best_depth = None, -1
        for g in groups:
            if (g.x <= r[0] and g.y <= r[1] and g.x + g.width >= r[2]
                    and g.y + g.height >= r[3] and depth[g.id] > best_depth):
                best, best_depth = g.id, depth[g.id]
        if best and best in gr:
            box, nr = gr[best], rect[n.id]
            if not (box[0] <= nr[0] and box[1] <= nr[1] and nr[2] <= box[2] and nr[3] <= box[3]):
                escapes += 1

    xs = [p[0] for p in pos.values()] + [r[0] for r in grects.values()]
    ys = [p[1] for p in pos.values()] + [r[1] for r in grects.values()]
    w = max([p[0] + by[n].width for n, p in pos.items()] + [r[0] + r[2] for r in grects.values()]) - min(xs)
    h = max([p[1] + by[n].height for n, p in pos.items()] + [r[1] + r[3] for r in grects.values()]) - min(ys)

    E = [(u, v) for u, v in edges if u in pos and v in pos]
    crossings = sum(
        1 for i in range(len(E)) for j in range(i + 1, len(E))
        if (pos[E[i][0]][0] - pos[E[j][0]][0]) * (pos[E[i][1]][0] - pos[E[j][1]][0]) < 0
    )

    fan_cols = None
    for a in anchors:
        ins = [u for u, v in edges if v == a]
        if len(ins) > 1:
            fan_cols = len({round(pos[i][0]) for i in ins if i in pos})
            break

    band = None
    # 顶层组 = 不被任何其它组框包含（ancestors 记的是 (祖先, 后代)）
    top = [g for g in gb if g in gr and not any((h, g) in ancestors for h in gr)]
    if top:
        got = [names.get(g, g) for g in sorted(top, key=lambda g: gr[g][1])]
        hand = [names.get(g, g) for g in sorted(top, key=lambda g: gb[g].y)]
        band = f"{sum(1 for a, b in zip(got, hand) if a == b)}/{len(got)}"

    return {
        "size": f"{w:.0f} x {h:.0f}",
        "aspect": round(max(w, h) / max(1.0, min(w, h)), 2),
        "crossings": crossings,
        "node_overlaps": node_overlaps,
        "dir_violations": dir_violations,
        "group_overlaps": group_overlaps,
        "escapes": escapes,
        "fan_cols": fan_cols,
        "band_hit": band,
    }


def render(pos, grects, nodes, edges, names, image: Path, cap: float = 2600.0) -> None:
    """离屏渲染对照图（PySide6 QPainter，项目既有依赖）。"""
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPen

    QGuiApplication.instance() or QGuiApplication([])
    by = {n.id: n for n in nodes}
    nr = {n: (x, y, x + by[n].width, y + by[n].height) for n, (x, y) in pos.items()}
    gr = {g: (r[0], r[1], r[0] + r[2], r[1] + r[3]) for g, r in grects.items()}
    xs = [v for r in list(nr.values()) + list(gr.values()) for v in (r[0], r[2])]
    ys = [v for r in list(nr.values()) + list(gr.values()) for v in (r[1], r[3])]
    x0, y0, x1, y1 = min(xs) - 40, min(ys) - 40, max(xs) + 40, max(ys) + 40
    s = min(1.0, cap / max(1.0, x1 - x0))
    img = QImage(int((x1 - x0) * s), int((y1 - y0) * s), QImage.Format_RGB32)
    img.fill(QColor(26, 26, 30))
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    font = QFont("Microsoft YaHei")
    font.setPixelSize(max(9, int(13 * s)))
    p.setFont(font)
    p.setPen(QPen(QColor(120, 120, 150), 1))
    p.setBrush(Qt.NoBrush)
    for r in gr.values():
        p.drawRect(QRectF((r[0] - x0) * s, (r[1] - y0) * s, (r[2] - r[0]) * s, (r[3] - r[1]) * s))
    p.setPen(QPen(QColor(80, 110, 80), 1))
    for u, v in edges:
        if u in nr and v in nr:
            ru, rv = nr[u], nr[v]
            p.drawLine(
                QPointF((ru[2] - x0) * s, ((ru[1] + ru[3]) / 2 - y0) * s),
                QPointF((rv[0] - x0) * s, ((rv[1] + rv[3]) / 2 - y0) * s),
            )
    for n, r in nr.items():
        p.setPen(QPen(QColor(150, 170, 200), 1))
        p.setBrush(QColor(48, 60, 80))
        p.drawRect(QRectF((r[0] - x0) * s, (r[1] - y0) * s, (r[2] - r[0]) * s, (r[3] - r[1]) * s))
        if s > 0.3:
            p.setPen(QColor(220, 225, 235))
            p.drawText(
                QRectF((r[0] - x0) * s + 1, (r[1] - y0) * s + 1, (r[2] - r[0]) * s, 14 * s),
                Qt.AlignLeft | Qt.AlignTop, names.get(n, n)[:10],
            )
    p.end()
    image.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(image))
    print(f"rendered {image}")


def main() -> int:
    ap = argparse.ArgumentParser(description="智能布局 v2 / ELK 指标对照（手动入口）")
    ap.add_argument("--preset", default="logo.json", help="node_presets/ 内的方案名或绝对路径")
    ap.add_argument("--render", default="", help="渲染对照图的输出目录（留空则不渲染）")
    args = ap.parse_args()

    path = Path(args.preset)
    if not path.is_absolute():
        path = PRESET_DIR / path
    if not path.exists():
        print(f"找不到方案：{path}", file=sys.stderr)
        return 2

    data, nodes, edges, groups, saved, anchors, names = load_preset(path)
    print(f"{path.name}: nodes={len(nodes)} groups={len(groups)} edges={len(edges)} anchors={len(anchors)}")
    offsets, sink_ports = synth_ports(nodes, data)

    pos2, rec2 = layout_compound(nodes, edges, groups, saved, anchors=anchors)
    posE, recE = layout_elk(
        nodes, edges, groups, saved,
        anchors=anchors, sink_input_ports=sink_ports, port_offsets=offsets,
    )
    res = {
        "v2": metrics(pos2, rec2, nodes, edges, groups, saved, anchors, names),
        "elk": metrics(posE, recE, nodes, edges, groups, saved, anchors, names),
    }
    keys = list(res["v2"])
    print(f"{'metric':16}" + "".join(f"{k:>16}" for k in res))
    for key in keys:
        print(f"{key:16}" + "".join(f"{str(res[b].get(key)):>16}" for b in res))

    if args.render:
        out = Path(args.render)
        render(pos2, rec2, nodes, edges, names, out / "v2.png")
        render(posE, recE, nodes, edges, names, out / "elk.png")
        hand = {g.id: (g.x, g.y, g.width, g.height) for g in groups}
        render(saved, hand, nodes, edges, names, out / "hand.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
