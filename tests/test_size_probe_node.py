"""「取尺寸」节点（size_probe，ADR-0202）+ 自动连线规则按目标首个输入端口优先。

- 节点：序列进 → 序列原样透传（零拷贝 MultiOutput）+ 宽度 / 高度 数值端口；
  串在链任意位置测量该处产物真值尺寸；宽度/高度接下游「宽度」「高度」等参数端口；
- 元数据：METADATA_SPEC = 序列图片 帧数 / 序列图片 尺寸 / 宽度 / 高度；
- 自动连线：源同时有序列+数值输出时，优先取与目标首个输入端口同类型的唯一源输出
  （取尺寸 → GIF 合成 仍连「序列图片」）；回退旧口径保留多输出歧义不连。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image

from gif_node_studio.core.domain import MultiOutput, SequenceArtifact
from gif_node_studio.media.media_info import default_describe_output
from gif_node_studio.nodes.definitions import PortType
from gif_node_studio.nodes.registry import definition_by_kind
from gif_node_studio.ui.auto_connect import pick_auto_connection

pytestmark = pytest.mark.decision("202")


def _artifact(tmp_path, width=16, height=12):
    frame = tmp_path / "frame_000000.png"
    Image.new("RGBA", (width, height), (10, 20, 30, 255)).save(frame)
    return SequenceArtifact((str(frame),), width, height, True, str(tmp_path))


def test_definition_ports_and_spec(qt_app):
    definition = definition_by_kind("size_probe")
    assert definition.title == "取尺寸"
    assert definition.category.value == "序列处理"
    assert [(p.name, p.type) for p in definition.inputs] == [("序列图片", PortType.SEQUENCE)]
    assert [(p.name, p.type) for p in definition.outputs] == [
        ("序列图片", PortType.SEQUENCE),
        ("宽度", PortType.NUMBER),
        ("高度", PortType.NUMBER),
    ]
    assert definition.params == ()
    assert definition.panel.scrub_frames is True

    from gif_node_studio.nodes.sequence_nodes import SizeProbeNode

    summary = default_describe_output(
        MultiOutput({"序列图片": _artifact_for_meta(), "宽度": 16.0, "高度": 12.0})
    )
    assert SizeProbeNode.METADATA_SPEC.labels == tuple(summary)


def _artifact_for_meta():
    return SequenceArtifact(("a.png",), 16, 12, True, "cache")


def test_execute_passes_sequence_through_and_exposes_size(qt_app, tmp_path):
    from gif_node_studio.nodes.sequence_nodes import SizeProbeNode

    artifact = _artifact(tmp_path, 40, 30)
    result = SizeProbeNode.execute([artifact], {}, None)
    assert isinstance(result, MultiOutput)
    assert list(result.ports) == ["序列图片", "宽度", "高度"]
    assert result.ports["序列图片"] is artifact, "序列原样透传（零拷贝）"
    assert result.ports["宽度"] == 40.0 and isinstance(result.ports["宽度"], float)
    assert result.ports["高度"] == 30.0

    empty = SequenceArtifact((), 0, 0, False, "cache")
    with pytest.raises(ValueError, match="空"):
        SizeProbeNode.execute([empty], {}, None)


def test_size_outputs_drive_downstream_dimension_ports(make_window):
    """端到端：空白序列(32×20) → 取尺寸 → 宽度/高度 → 空白序列2 的宽度/高度端口。"""
    window = make_window()
    source = window.graph.create_node("anime_gif.BlankSequenceNode", name="源")
    source.params["img_width"] = 32
    source.params["img_height"] = 20
    source.set_property("img_width", 32)
    source.set_property("img_height", 20)
    probe = window.graph.create_node("anime_gif.SizeProbeNode", name="取尺寸")
    target = window.graph.create_node("anime_gif.BlankSequenceNode", name="目标")
    target.set_property("img_width", 4)
    target.set_property("img_height", 4)
    target.params["img_width"] = 4
    target.params["img_height"] = 4

    source.outputs()["序列图片"].connect_to(probe.inputs()["序列图片"])
    probe.outputs()["宽度"].connect_to(target.inputs()["宽度"])
    probe.outputs()["高度"].connect_to(target.inputs()["高度"])

    produced = {}
    for step in window._execution_plan([source, probe, target]):
        produced[step[0]] = window._execute_step(step, produced, lambda *_args: None)
    result = produced[target.id]
    assert (result.width, result.height) == (32, 20)
    assert produced[probe.id].ports["宽度"] == 32.0
    assert produced[probe.id].ports["高度"] == 20.0


def test_preview_uses_passthrough_sequence_port(make_window, tmp_path):
    window = make_window()
    probe = window.graph.create_node("anime_gif.SizeProbeNode")
    artifact = _artifact(tmp_path)
    probe.output_data = MultiOutput({"序列图片": artifact, "宽度": 16.0, "高度": 12.0})
    from pathlib import Path

    assert window.preview_path_for_node(probe) == Path(artifact.frames[0])


def test_auto_connect_prefers_first_input_port_type(qt_app):
    size_probe = definition_by_kind("size_probe")
    # 取尺寸(序列+宽度+高度) → GIF 合成(序列图片+帧率+%)：仍按首个输入端口连「序列图片」
    assert pick_auto_connection(size_probe, definition_by_kind("gif_export")) == (
        "序列图片", "序列图片",
    )
    assert pick_auto_connection(size_probe, definition_by_kind("webp_export")) == (
        "序列图片", "序列图片",
    )
    assert pick_auto_connection(size_probe, definition_by_kind("invert")) == (
        "序列图片", "序列图片",
    )
    # 目标是纯数值输入（数值运算 A/B）→ 宽度/高度 两个数值输出歧义 → 不连
    assert pick_auto_connection(size_probe, definition_by_kind("number_math")) is None
    # 旧口径保留：源多输出同类型（通道分离/剃刀）→ 不连
    assert pick_auto_connection(definition_by_kind("channel_split"), definition_by_kind("levels")) is None
    assert pick_auto_connection(definition_by_kind("sequence_razor"), definition_by_kind("levels")) is None
    # 素材输入（清单+数值）→ 格式化（首个输入 格式化清单）：按首个输入连清单
    assert pick_auto_connection(definition_by_kind("video_input"), definition_by_kind("format")) == (
        "格式化清单", "格式化清单",
    )


def test_enter_auto_connect_from_size_probe_to_gif_export(make_window):
    from PySide6 import QtCore, QtGui

    from gif_node_studio.nodes.node_base import StudioNode
    from gif_node_studio.ui.session_import import select_nodes_view_only

    window = make_window()
    probe = window.create_node("size_probe")
    select_nodes_view_only(window.graph, [probe])
    window.library_filter.setText("GIF 合成")
    event = QtGui.QKeyEvent(QtCore.QEvent.Type.KeyPress, QtCore.Qt.Key.Key_Return,
                            QtCore.Qt.KeyboardModifier.NoModifier)
    window.library_filter.keyPressEvent(event)
    nodes = [n for n in window.graph.all_nodes() if isinstance(n, StudioNode)]
    assert len(nodes) == 2
    gif = next(n for n in nodes if n is not probe)
    assert gif.definition.kind == "gif_export"
    assert gif.inputs()["序列图片"].connected_ports(), "应自动连到序列图片（不是数值端口）"
    assert not gif.inputs()["帧率"].connected_ports()
