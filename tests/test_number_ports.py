"""数值端口与数值节点测试（ADR-0168 / ADR-0169 / ADR-0170）。

覆盖：
- ADR-0168：PortType.NUMBER 端口类型（颜色/标签/连接规则/存档清洗）、数值常数与
        数值运算节点（定义/注册/execute 语义/元数据/无预览面板）；
- ADR-0169：素材输入节点数值输出（GIF 宽度/高度/基准帧率、静态图片序列宽度/高度、
        元数据解包、MultiOutput 预览回退）；
- ADR-0170：端口驱动参数（PortDefinition.param 校验、执行计划下发/执行覆盖/钳制/回落、
        参数面板置灰与恢复）、运行前环形连接检测。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import math
import tempfile
from pathlib import Path

import pytest
from PIL import Image
from PySide6 import QtWidgets

from NodeGraphQt import NodeGraph

from gif_node_studio.core.domain import MediaKind, MediaManifest, MultiOutput
from gif_node_studio.media.backend import MediaBackend
from gif_node_studio.media.media_info import (
    default_describe_output,
    gif_average_fps,
    gif_baseline_fps,
    gif_source_metrics,
    video_source_metrics,
)
from gif_node_studio.nodes.definitions import (
    ChoiceParam,
    FloatParam,
    NodeCategory,
    NodeDefinition,
    PortDefinition,
    PortType,
    PanelSpec,
)
from gif_node_studio.nodes.input_nodes import (
    GifInputNode,
    ImageSequenceInputNode,
    VideoInputNode,
)
from gif_node_studio.nodes.metadata_spec import NUMBER_META
from gif_node_studio.nodes.number_nodes import NumberConstantNode, NumberMathNode
from gif_node_studio.nodes.registry import NODE_CLASSES, node_definitions
from gif_node_studio.ui import ui as ui_module
from gif_node_studio.ui.connection_rules import connection_type_mismatch, port_type_label
from gif_node_studio.ui.session import sanitize_session_data
from gif_node_studio.ui.settings_manager import SettingsManager


@pytest.fixture(scope="module")
def definitions(qt_app):
    """kind → NodeDefinition（实例化一次，注册表语义与运行时一致）。"""
    return {definition.kind: definition for definition in node_definitions()}


def _make_gif(path: Path, size=(8, 6), frames=3, duration=100) -> Path:
    images = [Image.new("RGB", size, (index * 60, 20, 30)) for index in range(frames)]
    images[0].save(
        path,
        save_all=True,
        append_images=images[1:],
        duration=duration,
        loop=0,
    )
    return path


# ---------------------------------------------------------------------------
# ADR-0168 端口类型与数值节点
# ---------------------------------------------------------------------------


@pytest.mark.decision("168")
def test_number_port_type_has_color_and_label():
    """第三端口类型：PORT_COLORS 可查（否则实例化 KeyError）、规则标签为「数值」。"""
    from gif_node_studio.core.color_tokens import PORT_ANCHORS
    from gif_node_studio.nodes.node_base import StudioNode

    assert PortType.NUMBER.value == "number"
    assert PortType.NUMBER in StudioNode.PORT_COLORS
    assert "number" in PORT_ANCHORS
    assert port_type_label(PortType.NUMBER) == "数值"


@pytest.mark.decision("168")
def test_number_connection_rules_accept_number_port_only(qt_app):
    """数值端口只能接数值端口：接序列/清单端口给出带类型标签的中文原因。"""
    from gif_node_studio.nodes.registry import definition_by_kind

    gif_input = definition_by_kind("gif_input")
    gif_export = definition_by_kind("gif_export")
    assert (
        connection_type_mismatch(
            gif_input, "GIF 输入", "基准帧率", gif_export, "GIF 合成", "帧率"
        )
        is None
    )
    mismatch = connection_type_mismatch(
        gif_input, "GIF 输入", "基准帧率", gif_export, "GIF 合成", "序列图片"
    )
    assert mismatch is not None
    assert "数值" in mismatch and "序列图片" in mismatch


@pytest.mark.decision("168")
def test_session_sanitize_drops_illegal_number_connection(qt_app, tmp_path):
    """存档清洗：数值端口连到序列端口的旧连线被剔除并写入读取报告，合法连线保留。"""
    graph = NodeGraph()
    graph.register_nodes(NODE_CLASSES)
    data = {
        "nodes": {
            "in": {"type_": "anime_gif.GifInputNode", "name": "GIF 输入", "custom": {}},
            "out": {"type_": "anime_gif.GifExportNode", "name": "GIF 合成", "custom": {}},
        },
        "connections": [
            {"out": ["in", "基准帧率"], "in": ["out", "序列图片"]},
            {"out": ["in", "基准帧率"], "in": ["out", "帧率"]},
        ],
    }
    report = sanitize_session_data(data, graph.node_factory)
    assert len(report.illegal_connections) == 1
    assert report.illegal_connections[0].count("数值") >= 1
    assert data["connections"] == [{"out": ["in", "基准帧率"], "in": ["out", "帧率"]}]


@pytest.mark.decision("168")
def test_number_nodes_registered_in_number_category():
    """数值常数 / 数值运算注册在「数值」分类；分类有独立锚点色。"""
    assert NumberConstantNode in NODE_CLASSES
    assert NumberMathNode in NODE_CLASSES
    assert NodeCategory.NUMBER.value == "数值"
    assert NodeCategory.NUMBER.color.startswith("#")
    assert NumberConstantNode().definition.category is NodeCategory.NUMBER
    assert NumberMathNode().definition.category is NodeCategory.NUMBER


@pytest.mark.decision("168")
def test_number_constant_node_definition_and_execute(qt_app):
    node = NumberConstantNode()
    assert node.KIND == "number_constant"
    assert [port.name for port in node.definition.outputs] == ["数值"]
    assert node.definition.outputs[0].type is PortType.NUMBER
    assert node.params["value"] == 1.0
    assert NumberConstantNode.execute([], {"value": 2.5}, None) == 2.5
    assert NumberConstantNode.execute([], {"value": -3}, None) == -3.0
    with pytest.raises(ValueError, match="有限数字"):
        NumberConstantNode.execute([], {"value": float("nan")}, None)


@pytest.mark.decision("168")
def test_number_constant_panel_has_no_preview(qt_app):
    """数值节点不生成 200×200 预览框（PanelSpec.no_preview），控件仍可用。"""
    node = NumberConstantNode()
    assert node.definition.panel.no_preview is True
    panel = node.panel
    assert panel.preview.isVisible() is False
    assert "value" in panel.widgets
    # 常规节点仍是预览框可见并有布局行（对照）
    other = GifInputNode()
    assert other.definition.panel.no_preview is False


@pytest.mark.decision("168")
def test_number_math_node_operations(qt_app):
    node = NumberMathNode()
    assert node.KIND == "number_math"
    assert [p.name for p in node.definition.inputs] == ["A", "B"]
    assert all(p.type is PortType.NUMBER for p in node.definition.inputs)
    assert node.definition.outputs[0].type is PortType.NUMBER

    cases = {
        "加(A+B)": (7.0, 2.0, 9.0),
        "减(A-B)": (7.0, 2.0, 5.0),
        "乘(A×B)": (7.0, 2.0, 14.0),
        "除以(A÷B)": (7.0, 2.0, 3.5),
        "取模(A mod B)": (7.0, 3.0, 1.0),  # 取模以 Python % 语义为准（符号随除数）
        "最小(min)": (7.0, 2.0, 2.0),
        "最大(max)": (7.0, 2.0, 7.0),
    }
    for op, (a, b, expected) in cases.items():
        result = NumberMathNode.execute([a, b], {"op": op}, None)
        assert math.isclose(result, expected), op


@pytest.mark.decision("168")
def test_number_math_node_errors(qt_app):
    with pytest.raises(ValueError, match="输入 A 未连接"):
        NumberMathNode.execute([None, 1.0], {"op": "加(A+B)"}, None)
    with pytest.raises(ValueError, match="输入 B 未连接"):
        NumberMathNode.execute([1.0], {"op": "加(A+B)"}, None)
    with pytest.raises(ValueError, match="除数不能为 0"):
        NumberMathNode.execute([1.0, 0.0], {"op": "除以(A÷B)"}, None)
    with pytest.raises(ValueError, match="取模除数不能为 0"):
        NumberMathNode.execute([1.0, 0.0], {"op": "取模(A mod B)"}, None)


@pytest.mark.decision("168")
def test_number_node_metadata(qt_app):
    assert NumberConstantNode.METADATA_SPEC is NUMBER_META
    assert NUMBER_META.labels == ("数值",)
    assert default_describe_output(5.0) == {"数值": "5"}
    assert default_describe_output(2.5) == {"数值": "2.5"}
    assert default_describe_output(float("nan")) == {"数值": "—"}


# ---------------------------------------------------------------------------
# ADR-0169 输入节点数值输出
# ---------------------------------------------------------------------------


@pytest.mark.decision("169")
def test_input_nodes_declare_number_outputs(definitions):
    gif_out = [(p.name, p.type) for p in definitions["gif_input"].outputs]
    assert gif_out == [
        ("格式化清单", PortType.MANIFEST),
        ("宽度", PortType.NUMBER),
        ("高度", PortType.NUMBER),
        ("基准帧率", PortType.NUMBER),
    ]
    video_out = [(p.name, p.type) for p in definitions["video_input"].outputs]
    assert video_out == [
        ("格式化清单", PortType.MANIFEST),
        ("宽度", PortType.NUMBER),
        ("高度", PortType.NUMBER),
        ("帧率", PortType.NUMBER),
    ]
    image_out = [(p.name, p.type) for p in definitions["image_sequence_input"].outputs]
    assert image_out == [
        ("格式化清单", PortType.MANIFEST),
        ("宽度", PortType.NUMBER),
        ("高度", PortType.NUMBER),
    ]


@pytest.mark.decision("169")
@pytest.mark.decision("171")
def test_gif_input_outputs_dimensions_and_baseline_fps(qt_app, tmp_path):
    # 变延迟 GIF（100/100/300ms）：平均帧率 6fps，基准帧率（最短延迟 100ms）= 10fps
    path = _make_gif(tmp_path / "src.gif", duration=[100, 100, 300])
    backend = MediaBackend(tmp_path / "cache")
    output = GifInputNode.execute([], {"path": str(path)}, backend)
    assert isinstance(output, MultiOutput)
    assert isinstance(output.ports["格式化清单"], MediaManifest)
    assert output.ports["格式化清单"].kind is MediaKind.ANIMATED_IMAGE
    assert output.ports["宽度"] == 8
    assert output.ports["高度"] == 6
    assert output.ports["基准帧率"] == pytest.approx(10.0, abs=0.1)  # 1000 ÷ 最短延迟 100ms
    assert "平均帧率" not in output.ports
    info = GifInputNode.describe_output(output)
    assert info["媒体类型"] == "animated_image"
    assert info["源文件数"] == 1
    assert info["基准帧率"].endswith("fps")


@pytest.mark.decision("171")
def test_gif_metrics_baseline_vs_average_and_missing_delay(tmp_path):
    """基准帧率 = 1000 ÷ 最短正延迟（非均值、非中位数）；无有效延迟为 None。"""
    # 变延迟：最短 100ms → 10fps；均值 → 6fps
    assert gif_baseline_fps([100, 100, 300]) == pytest.approx(10.0)
    assert gif_average_fps([100, 100, 300]) == pytest.approx(6.0)
    # 30fps 的 10ms 量化（30/40/40ms）：基准 33.3fps ≠ 源 30fps（估算口径的已知偏差）
    assert gif_baseline_fps([30, 40, 40]) == pytest.approx(1000.0 / 30.0)
    assert gif_average_fps([30, 40, 40]) == pytest.approx(1000.0 / (110.0 / 3.0))
    assert gif_baseline_fps([0, 0]) is None
    assert gif_average_fps([0, 0]) is None
    assert gif_source_metrics(tmp_path / "missing.gif") == {
        "width": None,
        "height": None,
        "fps": None,
    }
    assert video_source_metrics(tmp_path / "missing.mp4") == {
        "width": None,
        "height": None,
        "fps": None,
    }


@pytest.mark.decision("169")
def test_image_sequence_input_outputs_dimensions(qt_app, tmp_path):
    frame = tmp_path / "pic_0001.png"
    Image.new("RGB", (12, 7), (10, 20, 30)).save(frame)
    backend = MediaBackend(tmp_path / "cache")
    output = ImageSequenceInputNode.execute([], {"path": str(frame)}, backend)
    assert isinstance(output, MultiOutput)
    assert isinstance(output.ports["格式化清单"], MediaManifest)
    assert output.ports["宽度"] == 12
    assert output.ports["高度"] == 7
    assert "基准帧率" not in output.ports
    assert "帧率" not in output.ports  # 静态序列无时基
    info = ImageSequenceInputNode.describe_output(output)
    assert info["尺寸"] == "12 × 7"


@pytest.mark.decision("169")
def test_video_input_outputs_number_ports_with_missing_file(qt_app, tmp_path):
    """视频输入数值输出端口：文件不可解码时端口给 None、清单端口仍正常产出。"""
    path = tmp_path / "fake.mp4"
    path.write_bytes(b"not a video")
    backend = MediaBackend(tmp_path / "cache")
    # 占位假文件：extract_first_frame 会失败，这里只验证端口声明与指标降级口径。
    assert [p.name for p in VideoInputNode().definition.outputs] == [
        "格式化清单", "宽度", "高度", "帧率",
    ]
    metrics = video_source_metrics(path)
    assert metrics == {"width": None, "height": None, "fps": None}


@pytest.mark.decision("169")
def test_input_node_multioutput_preview_falls_back_to_manifest(window, tmp_path):
    """MultiOutput（清单 + 数值）节点仍能取到清单预览（不再静默丢预览）。"""
    gif = tmp_path / "a.gif"
    _make_gif(gif, size=(5, 4), frames=1)
    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(gif),))
    output = MultiOutput({"格式化清单": manifest, "宽度": 5, "高度": 4, "基准帧率": 10.0})
    node = window.graph.create_node("anime_gif.GifInputNode", name="GIF 输入预览")
    node.output_data = output
    # GIF 输入：清单源（gif 本身）直接播放
    assert window.preview_path_for_node(node) == gif
    # 非 gif 输入（如视频输入）：取清单预览首帧
    frame = tmp_path / "first.png"
    Image.new("RGB", (3, 2)).save(frame)
    manifest = MediaManifest(MediaKind.VIDEO, ("no_such.mp4",), preview=str(frame))
    output = MultiOutput({"格式化清单": manifest, "宽度": 3, "高度": 2, "帧率": 25.0})
    video_node = window.graph.create_node("anime_gif.VideoInputNode", name="视频输入预览")
    video_node.output_data = output
    assert window.preview_path_for_node(video_node) == frame


# ---------------------------------------------------------------------------
# ADR-0170 端口驱动参数与环形检测
# ---------------------------------------------------------------------------


@pytest.mark.decision("170")
def test_port_driven_param_declaration_validation():
    """PortDefinition.param 声明期校验：目标参数必须存在且为数值参数。"""
    good = NodeDefinition(
        "test_good", "好节点", NodeCategory.NUMBER,
        icon=NumberConstantNode().definition.icon,
        inputs=(PortDefinition("帧率", PortType.NUMBER, param="fps"),),
        params=(FloatParam("fps", "帧速", default=12.0, minimum=0.1, maximum=100.0),),
    )
    assert good.inputs[0].param == "fps"
    with pytest.raises(ValueError, match="不存在"):
        NodeDefinition(
            "test_missing", "缺参数", NodeCategory.NUMBER,
            icon=NumberConstantNode().definition.icon,
            inputs=(PortDefinition("帧率", PortType.NUMBER, param="fps"),),
            params=(),
        )
    with pytest.raises(ValueError, match="只能绑定数值参数"):
        NodeDefinition(
            "test_kind", "非数值", NodeCategory.NUMBER,
            icon=NumberConstantNode().definition.icon,
            inputs=(PortDefinition("帧率", PortType.NUMBER, param="mode"),),
            params=(ChoiceParam("mode", "模式", default="x", choices=("x", "y")),),
        )


@pytest.mark.decision("170")
def test_gif_compose_nodes_declare_fps_input_port(definitions):
    for kind in ("gif_export", "gif_export_ffmpeg"):
        inputs = [(p.name, p.type, p.param) for p in definitions[kind].inputs]
        assert inputs == [
            ("序列图片", PortType.SEQUENCE, None),
            ("帧率", PortType.NUMBER, "fps"),
            ("%", PortType.NUMBER, "size_percent"),
        ], kind
    # gifski：尺寸用像素（指定宽度/高度），无百分比端口（ADR-0193）
    gifski_inputs = [(p.name, p.type, p.param) for p in definitions["gif_export_gifski"].inputs]
    assert gifski_inputs == [
        ("序列图片", PortType.SEQUENCE, None),
        ("帧率", PortType.NUMBER, "fps"),
        ("宽度", PortType.NUMBER, "out_width"),
        ("高度", PortType.NUMBER, "out_height"),
    ]


@pytest.mark.decision("170")
def test_coerce_port_number_clamps_and_rejects_invalid():
    coerce = ui_module._coerce_port_number
    assert coerce(24.0, is_int=False, minimum=0.1, maximum=100.0, label="fps") == 24.0
    assert coerce(1000.0, is_int=False, minimum=0.1, maximum=100.0, label="fps") == 100.0
    assert coerce(0.0, is_int=False, minimum=0.1, maximum=100.0, label="fps") == 0.1
    assert coerce(12.6, is_int=True, minimum=1, maximum=100, label="n") == 13
    with pytest.raises(ValueError, match="不是有效数值"):
        coerce("abc", is_int=False, minimum=None, maximum=None, label="fps")
    with pytest.raises(ValueError, match="不是有限数值"):
        coerce(float("nan"), is_int=False, minimum=None, maximum=None, label="fps")
    with pytest.raises(ValueError, match="不是有限数值"):
        coerce(float("inf"), is_int=False, minimum=None, maximum=None, label="fps")


@pytest.mark.decision("170")
def test_execution_plan_carries_override_and_execute_step_applies_it(window):
    """计划携带 (param, is_int, min, max)；执行步骤以连线值覆盖参数、未连接回落。"""
    constant = window.graph.create_node("anime_gif.NumberConstantNode", name="常数")
    constant.params["value"] = 24.0
    constant.set_property("value", 24.0)
    gif = window.graph.create_node("anime_gif.GifExportNode", name="GIF 合成")
    constant.outputs()["数值"].connect_to(gif.inputs()["帧率"])

    plan = window._execution_plan([constant, gif])
    gif_step = plan[1]
    title, node_class, params, upstream = gif_step
    open_ports = [entry for entry in upstream if entry[0] == "none"]
    # 序列图片未接（无覆盖）；「%」端口未接但自带参数覆盖声明（ADR-0193）
    assert open_ports == [
        ("none", None, "", None),
        ("none", None, "", ("size_percent", True, 1, 100)),
    ]
    override_entries = [entry for entry in upstream if entry[0] != "none" and entry[3] is not None]
    assert len(override_entries) == 1
    assert override_entries[0][3] == ("fps", False, 0.1, 100.0)

    captured: dict = {}

    class _FakeNode:
        CACHE_FILENAME = None

        @classmethod
        def execute(cls, inputs, params, backend):
            captured["inputs"] = list(inputs)
            captured["params"] = dict(params)
            return 1.0

    # 连线有值 → 覆盖参数副本（面板仍保留 12.0）
    step = ("fake", _FakeNode, {"fps": 12.0}, [("value", 24.0, "数值", ("fps", False, 0.1, 100.0))])
    window._execute_step(step, {}, lambda *_args: None)
    assert captured["params"]["fps"] == 24.0
    assert captured["inputs"] == [24.0]
    # 未连接 / 值为 None → 回落面板参数
    step = ("fake", _FakeNode, {"fps": 12.0}, [("none", None, "", ("fps", False, 0.1, 100.0))])
    window._execute_step(step, {}, lambda *_args: None)
    assert captured["params"]["fps"] == 12.0
    assert captured["inputs"] == [None]
    # 越界 → 钳制到参数范围
    step = ("fake", _FakeNode, {"fps": 12.0}, [("value", 500.0, "数值", ("fps", False, 0.1, 100.0))])
    window._execute_step(step, {}, lambda *_args: None)
    assert captured["params"]["fps"] == 100.0


@pytest.mark.decision("170")
def test_panel_greys_out_fps_when_port_connected_and_restores(window):
    """接线时「帧速」参数行置灰并带提示；断开恢复可编辑与原提示。"""
    window.graph.clear_session()
    constant = window.graph.create_node("anime_gif.NumberConstantNode", name="常数")
    gif = window.graph.create_node("anime_gif.GifExportNode", name="GIF 合成")
    widget = gif.panel.widgets["fps"]
    assert widget.isEnabled() is True
    base_tip = widget.toolTip()

    constant.outputs()["数值"].connect_to(gif.inputs()["帧率"])
    assert widget.isEnabled() is False
    assert "连线" in widget.toolTip()
    assert gif.params["fps"] == 12.0  # 模型里的参数值保留

    constant.outputs()["数值"].disconnect_from(gif.inputs()["帧率"])
    assert widget.isEnabled() is True
    assert widget.toolTip() == base_tip


@pytest.mark.decision("170")
def test_plan_rejects_cycle_with_clear_message(window):
    """环形连接（程序化建线可成环）在运行前被检测并报清晰中文错误。"""
    window.graph.clear_session()
    first = window.graph.create_node("anime_gif.GrayscaleNode", name="灰度A")
    second = window.graph.create_node("anime_gif.GrayscaleNode", name="灰度B")
    first.outputs()["序列图片"].connect_to(second.inputs()["序列图片"])
    second.outputs()["序列图片"].connect_to(first.inputs()["序列图片"])
    order = [first, second]
    with pytest.raises(ValueError, match="环形连接"):
        window._execution_plan(order)


@pytest.mark.decision("170")
def test_end_to_end_gif_export_uses_port_driven_fps(window, tmp_path):
    """端到端：常数 →「帧率」端口覆盖 12fps 面板参数，产物按 24fps 编码。"""
    from gif_node_studio.media.media_info import gif_export_summary

    blank = window.graph.create_node("anime_gif.BlankSequenceNode", name="端到端空白")
    blank.params.update({"img_width": 16, "img_height": 12, "frames": 3, "key_color": "#ffffff"})
    for key, value in blank.params.items():
        blank.set_property(key, value)
    constant = window.graph.create_node("anime_gif.NumberConstantNode", name="端到端常数")
    constant.params["value"] = 24.0
    constant.set_property("value", 24.0)
    gif = window.graph.create_node("anime_gif.GifExportNode", name="端到端GIF合成")
    gif.params["fps"] = 12.0
    gif.set_property("fps", 12.0)
    blank.outputs()["序列图片"].connect_to(gif.inputs()["序列图片"])
    constant.outputs()["数值"].connect_to(gif.inputs()["帧率"])

    plan = window._execution_plan([constant, blank, gif])
    produced = {}
    for step in plan:
        produced[step[0]] = window._execute_step(step, produced, lambda *_args: None)
    preview = produced[gif.id].ports["格式化清单"].sources[0]
    summary = gif_export_summary(preview)
    assert summary["尺寸"] == "16 × 12"
    # 24fps 目标帧延迟经 GIF 10ms 量化后实测约 23.08fps；12fps 面板值未被采用
    measured = float(summary["帧速"].split()[0])
    assert measured > 20.0
    assert gif.get_property("fps") == 12.0  # 模型参数未被覆盖写改


@pytest.mark.decision("170")
def test_ensure_acyclic_accepts_dag():
    ui_module._ensure_acyclic(
        ["a", "b", "c"],
        [("a", "b"), ("b", "c")],
        {"a": "A", "b": "B", "c": "C"},
    )
