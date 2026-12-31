"""WebP / APNG 导出节点的「帧率」数值输入端口（ADR-0194）。

与三个 GIF 合成节点对齐：`PortDefinition("帧率", PortType.NUMBER, param="fps")`
（声明顺序排在 `%` 之前，自动连接取首个同类型输入端口时仍落在「帧率」上）。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image

from gif_node_studio.nodes.definitions import PortType
from gif_node_studio.nodes.registry import definition_by_kind


@pytest.mark.decision("194")
def test_webp_apng_declare_fps_input_port(qt_app):
    for kind in ("webp_export", "apng_export"):
        inputs = [(p.name, p.type, p.param) for p in definition_by_kind(kind).inputs]
        assert inputs == [
            ("序列图片", PortType.SEQUENCE, None),
            ("帧率", PortType.NUMBER, "fps"),
            ("%", PortType.NUMBER, "size_percent"),
        ], kind


@pytest.mark.decision("194")
@pytest.mark.parametrize("kind,cache_name", [
    ("WebpExportNode", "preview.webp"),
    ("ApngExportNode", "preview.apng"),
])
def test_end_to_end_fps_port_overrides_panel(window, tmp_path, kind, cache_name):
    """端到端：数值常数 24 →「帧率」→ 产物帧间隔 42ms（面板 12fps 的 83ms 未被采用）。"""
    window.graph.clear_session()
    # 两张颜色不同的单帧 PNG → 图片序列输入（重复帧会被 WebP/APNG 写出器合并）
    frames_dir = tmp_path / "src"
    frames_dir.mkdir()
    for index, color in enumerate(((255, 0, 0), (0, 255, 0))):
        Image.new("RGB", (16, 16), color).save(frames_dir / f"frame_{index:04d}.png")

    source = window.graph.create_node("anime_gif.ImageSequenceInputNode", name="图片序列输入")
    first_frame = frames_dir / "frame_0000.png"  # 首图路径，自动发现整段编号序列
    source.params["path"] = str(first_frame)
    source.set_property("path", str(first_frame))
    fmt = window.graph.create_node("anime_gif.FormatNode", name="格式化")
    constant = window.graph.create_node("anime_gif.NumberConstantNode", name="常数")
    constant.params["value"] = 24.0
    constant.set_property("value", 24.0)
    export = window.graph.create_node(f"anime_gif.{kind}", name="导出")
    export.params["fps"] = 12.0
    export.set_property("fps", 12.0)
    source.outputs()["格式化清单"].connect_to(fmt.inputs()["格式化清单"])
    fmt.outputs()["序列图片"].connect_to(export.inputs()["序列图片"])
    constant.outputs()["数值"].connect_to(export.inputs()["帧率"])

    plan = window._execution_plan([constant, source, fmt, export])
    produced = {}
    for step in plan:
        produced[step[0]] = window._execute_step(step, produced, lambda *_args: None)
    product = produced[export.id].ports["格式化清单"].sources[0]
    assert os.path.basename(product) == cache_name
    with Image.open(product) as im:
        assert getattr(im, "n_frames", 1) == 2
        im.seek(1)
        im.load()  # WebP 的 duration 要解码该帧后才在 info 里
        assert im.info.get("duration") == 42  # round(1000 / 24)
    assert export.get_property("fps") == 12.0  # 模型参数未被覆盖写改
