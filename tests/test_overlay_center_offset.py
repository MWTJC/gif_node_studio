"""序列叠加中心偏移参数 + 可视化定位控件（ADR-0198）。

- 参数：offset_x / offset_y（百分比 ±100 默认 0，按画布宽/高计，正 X 右、正 Y 下），
  被 OverlayPositionParam 接管（可视化定位画布拖拽读写）；
- 后端：在 _scale_to_canvas 之后把整张叠加层画布平移再合成，默认 0 与旧行为一致；
- 接管数据源："overlay_frames" —— 两个输入（序列A / 叠加物）各取首帧喂给控件；
- 节点不再带帧滑条（接管画布占预览区，ADR-0144 豁免②，与画面裁剪同款）。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image
from PySide6 import QtCore, QtGui

from gif_node_studio.core.domain import SequenceArtifact
from gif_node_studio.media.backend_sequence import overlay_sequences
from gif_node_studio.nodes.definitions import FloatParam, OverlayPositionParam
from gif_node_studio.nodes.registry import definition_by_kind

pytestmark = pytest.mark.decision("198")


def _artifact(tmp_path, name, image, count=1):
    folder = tmp_path / name
    folder.mkdir(exist_ok=True)
    frames = []
    for index in range(count):
        frame = folder / f"frame_{index:06d}.png"
        image.save(frame)
        frames.append(str(frame))
    return SequenceArtifact(tuple(frames), image.width, image.height, True, str(folder))


def _pixel(artifact, x, y):
    return Image.open(artifact.frames[0]).convert("RGBA").getpixel((x, y))


class _Event:
    """最小鼠标事件桩（控件只读 position()/button()/accept()）。"""

    def __init__(self, x, y, button=QtCore.Qt.MouseButton.LeftButton):
        self._pos = QtCore.QPointF(x, y)
        self._button = button

    def position(self):
        return self._pos

    def button(self):
        return self._button

    def accept(self):
        pass


def test_definition_declares_offset_params_and_takeover(qt_app):
    definition = definition_by_kind("sequence_overlay")
    params = {p.name: p for p in definition.params}
    for name in ("offset_x", "offset_y"):
        param = params[name]
        assert isinstance(param, FloatParam)
        assert param.default == 0.0
        assert (param.minimum, param.maximum) == (-100, 100)
    takeover = params["position"]
    assert isinstance(takeover, OverlayPositionParam)
    assert takeover.owned == ("offset_x", "offset_y")
    assert takeover.linked == ("strategy",)
    assert takeover.data_source == "overlay_frames"
    assert definition.panel.scrub_frames is False


def test_backend_offset_moves_overlay_by_percent_of_canvas(tmp_path):
    base = Image.new("RGBA", (8, 8), (0, 0, 255, 255))
    top = Image.new("RGBA", (2, 2), (255, 0, 0, 255))
    a = _artifact(tmp_path, "a", base)
    b = _artifact(tmp_path, "b", top)

    centered = overlay_sequences(tmp_path / "w0", None, a, b, strategy="none")
    assert _pixel(centered, 3, 3) == (255, 0, 0, 255)  # 2×2 原尺寸居中放在 (3,3)
    assert _pixel(centered, 0, 0) == (0, 0, 255, 255)

    # +50% X = 右移 4px；-25% Y = 上移 2px → 落点左上角 (7, 1)
    shifted = overlay_sequences(
        tmp_path / "w1", None, a, b, strategy="none", offset_x=50.0, offset_y=-25.0
    )
    assert _pixel(shifted, 3, 3) == (0, 0, 255, 255), "原居中位置应露出底图"
    assert _pixel(shifted, 7, 1) == (255, 0, 0, 255)
    assert _pixel(shifted, 7, 2) == (255, 0, 0, 255)

    # +100% X：整层移出画布，只剩底图
    out = overlay_sequences(tmp_path / "w2", None, a, b, strategy="none", offset_x=100.0)
    assert _pixel(out, 0, 0) == (0, 0, 255, 255)
    assert _pixel(out, 7, 7) == (0, 0, 255, 255)


def test_backend_offset_applies_before_blend(tmp_path):
    base = Image.new("RGBA", (4, 4), (255, 255, 255, 255))
    top = Image.new("RGBA", (2, 2), (100, 100, 100, 255))
    a = _artifact(tmp_path, "a", base)
    b = _artifact(tmp_path, "b", top)
    out = overlay_sequences(
        tmp_path / "wm", None, a, b, strategy="stretch", blend="multiply", offset_x=50.0
    )
    image = Image.open(out.frames[0]).convert("RGBA")
    # stretch 铺满 4×4，右移 2px：左半透明（露出白底=255），右半 = 白×灰 =100
    assert image.getpixel((0, 0)) == (255, 255, 255, 255)
    assert image.getpixel((3, 3)) == (100, 100, 100, 255)


def test_widget_placement_matches_strategies(qt_app, tmp_path):
    from gif_node_studio.nodes.overlay_position import OverlayPositionWidget

    base_path = tmp_path / "base.png"
    overlay_path = tmp_path / "ov.png"
    Image.new("RGBA", (100, 50), (0, 0, 255, 255)).save(base_path)
    Image.new("RGBA", (20, 20), (255, 0, 0, 255)).save(overlay_path)
    widget = OverlayPositionWidget()
    widget.set_images(str(base_path), str(overlay_path))
    canvas = widget.canvas_rect()
    assert canvas.width() == pytest.approx(200.0)  # 100×50 适配 200×200 → 200×100
    assert canvas.height() == pytest.approx(100.0)

    widget.set_strategy("fit")  # 20×20 保比缩放进 100×50 画布：scale=min(5,2.5)=2.5 → 50×50 画布像素
    fit_rect = widget.placement_rect()
    assert fit_rect.width() == pytest.approx(100.0)  # 画布像素→控件单位 ×2（k=200/100）
    assert fit_rect.height() == pytest.approx(100.0)

    widget.set_strategy("stretch")
    assert widget.placement_rect().size() == canvas.size()

    widget.set_strategy("fill")
    fill_rect = widget.placement_rect()
    assert fill_rect.width() >= canvas.width() and fill_rect.height() >= canvas.height()

    widget.set_strategy("none")  # 原尺寸 20×20 相对画布 100×50 → 控件上 40×40
    none_rect = widget.placement_rect()
    assert none_rect.width() == pytest.approx(40.0)
    assert none_rect.height() == pytest.approx(40.0)


def test_widget_values_clamp_and_drag_updates_offsets(qt_app, tmp_path):
    from gif_node_studio.nodes.overlay_position import OverlayPositionWidget

    base_path = tmp_path / "base.png"
    overlay_path = tmp_path / "ov.png"
    Image.new("RGBA", (100, 100), (0, 0, 255, 255)).save(base_path)
    Image.new("RGBA", (20, 20), (255, 0, 0, 255)).save(overlay_path)
    widget = OverlayPositionWidget()
    widget.set_images(str(base_path), str(overlay_path))
    canvas = widget.canvas_rect()

    widget.set_values({"offset_x": 250.0, "offset_y": -250.0})
    assert widget.values() == {"offset_x": 100.0, "offset_y": -100.0}
    widget.set_values({"offset_x": 0.0, "offset_y": 0.0})

    events = []
    widget.values_changed.connect(lambda values: events.append(dict(values)))
    gestures = []
    widget.gesture_begin.connect(lambda: gestures.append("begin"))
    widget.gesture_end.connect(lambda: gestures.append("end"))

    center = canvas.center()
    widget.mousePressEvent(_Event(center.x(), center.y()))
    widget.mouseMoveEvent(_Event(center.x() + canvas.width() / 4.0, center.y() - canvas.height() / 5.0))
    widget.mouseReleaseEvent(_Event(center.x() + canvas.width() / 4.0, center.y() - canvas.height() / 5.0))

    offsets = widget.values()
    assert offsets["offset_x"] == pytest.approx(25.0, abs=0.1)
    assert offsets["offset_y"] == pytest.approx(-20.0, abs=0.1)
    assert events, "拖拽应实时发 values_changed"
    assert gestures == ["begin", "end"]


def test_overlay_node_ui_feeds_both_upstream_first_frames(make_window, tmp_path):
    window = make_window()
    base_frame = tmp_path / "base.png"
    overlay_frame = tmp_path / "overlay.png"
    Image.new("RGBA", (40, 20), (0, 0, 255, 255)).save(base_frame)
    Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(overlay_frame)

    base_node = window.graph.create_node("anime_gif.BrightnessNode")
    overlay_up = window.graph.create_node("anime_gif.InvertNode")
    base_node.output_data = SequenceArtifact((str(base_frame),), 40, 20, True, str(tmp_path))
    overlay_up.output_data = SequenceArtifact((str(overlay_frame),), 8, 8, True, str(tmp_path))
    target = window.graph.create_node("anime_gif.SequenceOverlayNode")
    base_node.outputs()["序列图片"].connect_to(target.inputs()["序列A"])
    overlay_up.outputs()["序列图片"].connect_to(target.inputs()["叠加物"])

    assert window.preview_path_for_node(target) is None
    widget = target.panel._takeover_widgets["position"]
    assert widget.canvas._base is not None and widget.canvas._overlay is not None
    assert not widget.canvas.placement_rect().isEmpty()

    # 断开叠加物后只剩底图，叠加物清空
    overlay_up.outputs()["序列图片"].disconnect_from(target.inputs()["叠加物"])
    window.preview_path_for_node(target)
    assert widget.canvas._base is not None
    assert widget.canvas._overlay is None
