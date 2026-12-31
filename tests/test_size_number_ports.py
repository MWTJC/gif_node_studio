"""尺寸 / 尺寸百分比数值端口测试（ADR-0193）。

覆盖：百分比端口（`%`）与像素尺寸端口（`宽度` / `高度`）的声明绑定、等值解释与钳制、
端到端连线覆盖、参数行置灰、生成型节点加可选数值端口后的自动运行判定。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from gif_node_studio.nodes.definitions import PortType
from gif_node_studio.nodes.registry import definition_by_kind


PERCENT_PORTS = {
    # kind -> 目标参数名（端口名都是单个「%」）
    "gif_export": "size_percent",
    "gif_export_ffmpeg": "size_percent",
    "webp_export": "size_percent",
    "apng_export": "size_percent",
    "percent_scale": "percent",
    "format": "scale_percent",
}


@pytest.mark.decision("193")
def test_percent_ports_declared_and_bound(qt_app):
    """百分比类节点：输入端口名就是「%」（不带「尺寸」二字），绑定对应 IntParam。"""
    for kind, param in PERCENT_PORTS.items():
        definition = definition_by_kind(kind)
        ports = {p.name: p for p in definition.inputs}
        assert "%" in ports, kind
        assert ports["%"].type is PortType.NUMBER, kind
        assert ports["%"].param == param, kind
        assert param in {p.name for p in definition.params}, kind


@pytest.mark.decision("193")
def test_pixel_size_ports_declared_and_bound(qt_app):
    """像素尺寸端口：gifski 指定宽高（0 = 跟随输入）、生成型节点宽高。"""
    gifski = {p.name: p for p in definition_by_kind("gif_export_gifski").inputs}
    assert gifski["宽度"].type is PortType.NUMBER and gifski["宽度"].param == "out_width"
    assert gifski["高度"].type is PortType.NUMBER and gifski["高度"].param == "out_height"
    for kind in ("blank_sequence", "gradient_sequence"):
        ports = {p.name: p.param for p in definition_by_kind(kind).inputs}
        assert ports == {"宽度": "img_width", "高度": "img_height"}, kind


@pytest.mark.decision("193")
def test_percent_value_is_equivalence_with_declared_clamp():
    """等值解释：端口值即参数值（50 = 50%）；取整/下限/上限由参数声明决定。"""
    from gif_node_studio.runner.plan import resolve_step_inputs

    override = ("size_percent", True, 1, 100)

    def resolved(value):
        step = ("n", None, {"size_percent": 100}, [("value", value, "数值", override)])
        _inputs, params = resolve_step_inputs(step, {})
        return params["size_percent"]

    assert resolved(50.0) == 50
    assert resolved(50.6) == 51
    assert resolved(150.0) == 100  # 超过参数上限 → 钳制（预期设计）
    assert resolved(-5.0) == 1
    # gifski 宽度下限 0（0 = 跟随输入）合法
    w = ("out_width", True, 0, 10000)
    step = ("n", None, {"out_width": 0}, [("value", 0.0, "数值", w)])
    assert resolve_step_inputs(step, {})[1]["out_width"] == 0


@pytest.mark.decision("193")
def test_end_to_end_percent_port_scales_gif_output(window):
    """端到端：数值常数 50 →「%」→ GIF 合成输出 80×40 的 50%（40×20），面板值不动。"""
    from gif_node_studio.media.media_info import gif_export_summary

    window.graph.clear_session()
    blank = window.graph.create_node("anime_gif.BlankSequenceNode", name="端到端空白")
    blank.params.update({"img_width": 80, "img_height": 40, "frames": 1, "key_color": "#ffffff"})
    for key, value in blank.params.items():
        blank.set_property(key, value)
    constant = window.graph.create_node("anime_gif.NumberConstantNode", name="端到端常数")
    constant.params["value"] = 50.0
    constant.set_property("value", 50.0)
    gif = window.graph.create_node("anime_gif.GifExportNode", name="端到端GIF合成")
    blank.outputs()["序列图片"].connect_to(gif.inputs()["序列图片"])
    constant.outputs()["数值"].connect_to(gif.inputs()["%"])

    plan = window._execution_plan([constant, blank, gif])
    produced = {}
    for step in plan:
        produced[step[0]] = window._execute_step(step, produced, lambda *_args: None)
    preview = produced[gif.id].ports["格式化清单"].sources[0]
    assert gif_export_summary(preview)["尺寸"] == "40 × 20"
    assert gif.get_property("size_percent") == 100  # 模型参数未被覆盖写改


@pytest.mark.decision("193")
def test_size_widget_greys_out_when_percent_port_connected(window):
    """接线时「尺寸 %」参数行置灰，断开恢复（通用端口驱动置灰逻辑，ADR-0170）。"""
    window.graph.clear_session()
    constant = window.graph.create_node("anime_gif.NumberConstantNode", name="常数")
    gif = window.graph.create_node("anime_gif.GifExportNode", name="GIF 合成")
    widget = gif.panel.widgets["size_percent"]
    assert widget.isEnabled() is True

    constant.outputs()["数值"].connect_to(gif.inputs()["%"])
    assert widget.isEnabled() is False
    assert "连线" in widget.toolTip()
    constant.outputs()["数值"].disconnect_from(gif.inputs()["%"])
    assert widget.isEnabled() is True


@pytest.mark.decision("193")
def test_generator_nodes_stay_auto_runnable_with_optional_size_ports(window):
    """生成型节点（空白/渐变序列）的可选数值端口未接线时仍满足自动运行判定。"""
    window.graph.clear_session()
    blank = window.graph.create_node("anime_gif.BlankSequenceNode", name="空白")
    assert blank.definition.inputs  # 已有宽度/高度数值输入端口
    assert window._auto_can_run(blank) is True
    # 对照：数据输入端口未接线的节点不可自动运行（避免误报“节点无输入”）
    gif = window.graph.create_node("anime_gif.GifExportNode", name="GIF 合成")
    assert window._auto_can_run(gif) is False
