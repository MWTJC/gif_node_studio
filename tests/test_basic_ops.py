"""首批图形算法补缺：高斯模糊 / 混合模式 / 曲线 / 锐化 USM / 高反差保留（ADR-0181）。

覆盖：
- 高斯模糊：纯色不变、亮点扩散、sigma 越大扩散越广、Alpha 保留；
- 混合模式（序列叠加 blend）：正常=旧 alpha_composite；正片叠底+白=A；滤色+黑=A；
  差值+同图=0；变亮/变暗；B 透明处保持 A；输出 Alpha=A；
- 曲线：恒等不变、控制点提亮中间调、两端不动、GIMP 式贝塞尔 LUT、坏点报错；
- 锐化 USM：数量 0 恒等、边缘两侧对比上升、阈值过滤平坦区、参数校验；
- 高反差保留：纯色=全 128、强边两侧一侧 <128 / 一侧 >128、Alpha 保留；
- 节点声明 / 默认参数 / 标签→机器键映射 / 曲线编辑画布交互契约。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

import numpy as np
from PIL import Image

from gif_node_studio.core.domain import SequenceArtifact
from gif_node_studio.core.options import BLEND_MODE
from gif_node_studio.media.backend import MediaBackend
pytestmark = pytest.mark.decision("181")


from gif_node_studio.nodes.definitions import CurveParam
from gif_node_studio.nodes.curve_editor import CurveEditorWidget, make_curve_editor
from gif_node_studio.nodes.process_nodes import CurvesNode
from gif_node_studio.nodes.registry import node_class_by_kind
from gif_node_studio.nodes.sequence_nodes import (
    GaussianBlurNode,
    HighPassNode,
    SequenceOverlayNode,
    UnsharpNode,
)


def _artifact(tmp_path, array: np.ndarray, name: str = "source.png") -> SequenceArtifact:
    frame = tmp_path / name
    Image.fromarray(array, "RGBA").save(frame)
    return SequenceArtifact((str(frame),), array.shape[1], array.shape[0], True, str(tmp_path / "cache"))


def _read(path: str) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGBA"))


def _dot_array() -> np.ndarray:
    array = np.full((21, 21, 4), 60, dtype=np.uint8)
    array[..., 3] = 255
    array[10, 10, :3] = 255
    array[0, 0] = (10, 20, 30, 128)
    return array


def _step_edge_array() -> np.ndarray:
    array = np.zeros((21, 21, 4), dtype=np.uint8)
    array[..., 3] = 255
    array[:, 10:, :3] = 200
    array[0, 0] = (10, 20, 30, 128)
    return array


def test_gaussian_blur_spreads_and_keeps_alpha(tmp_path):
    array = _dot_array()
    artifact = _artifact(tmp_path, array)
    backend = MediaBackend(tmp_path)

    small = _read(backend.gaussian_blur_sequence(artifact, sigma=0.5).frames[0])
    large = _read(backend.gaussian_blur_sequence(artifact, sigma=2.0).frames[0])
    assert np.array_equal(small[..., 3], array[..., 3])
    assert np.array_equal(large[..., 3], array[..., 3])
    # 亮点能量扩散：中心变暗、邻域变亮；sigma 越大中心越暗、扩散范围越广
    assert small[10, 10, 0] < 255 and small[10, 11, 0] > 60
    assert large[10, 10, 0] < small[10, 10, 0]
    assert int((large[..., 0] != 60).sum()) > int((small[..., 0] != 60).sum())

    flat = np.full((16, 16, 4), 90, dtype=np.uint8)
    flat[..., 3] = 255
    after = _read(backend.gaussian_blur_sequence(_artifact(tmp_path, flat, "flat.png"), sigma=3.0).frames[0])
    assert np.array_equal(after, flat)  # 纯色图模糊不变


def test_gaussian_blur_rejects_bad_sigma(tmp_path):
    artifact = _artifact(tmp_path, _dot_array())
    with pytest.raises(ValueError, match="模糊半径必须在 0.1–20 之间"):
        MediaBackend(tmp_path).gaussian_blur_sequence(artifact, sigma=0.05)


def test_blend_modes_basic_algebra(tmp_path):
    base_arr = np.zeros((4, 4, 4), dtype=np.uint8)
    base_arr[..., 3] = 255
    base_arr[..., :3] = (100, 150, 200)
    white = np.full((4, 4, 4), 255, dtype=np.uint8)
    white[..., 3] = 255
    black = np.zeros((4, 4, 4), dtype=np.uint8)
    black[..., 3] = 255
    base = _artifact(tmp_path, base_arr, "base.png")
    white_art = _artifact(tmp_path, white, "white.png")
    black_art = _artifact(tmp_path, black, "black.png")
    backend = MediaBackend(tmp_path)

    def one(blend, top):
        result = _read(backend.overlay_sequences(base, top, blend=blend).frames[0])
        return result[0, 0]

    # 正片叠底 + 纯白 = 底图；滤色 + 纯黑 = 底图
    assert list(one("multiply", white_art)[:3]) == [100, 150, 200]
    assert list(one("screen", black_art)[:3]) == [100, 150, 200]
    # 差值 + 同图 = 纯黑
    assert list(one("difference", base)[:3]) == [0, 0, 0]
    # 变亮 / 变暗
    assert list(one("lighten", white_art)[:3]) == [255, 255, 255]
    assert list(one("darken", black_art)[:3]) == [0, 0, 0]
    # B 的 Alpha 只按权重参与混色，输出 Alpha = A 的 Alpha
    half_black = np.zeros((4, 4, 4), dtype=np.uint8)
    half_black[..., 3] = 128
    blended = _read(
        backend.overlay_sequences(base, _artifact(tmp_path, half_black, "half.png"), blend="multiply").frames[0]
    )
    assert blended[0, 0, 3] == 255
    # 正片叠底 + 半透明黑：blend=0，按 alpha≈0.5 插值 → 红通道 ≈ 100 × (1 − 128/255) ≈ 50
    assert 45 <= blended[0, 0, 0] <= 55


def test_blend_default_keeps_old_over_behaviour(tmp_path):
    base_arr = np.zeros((4, 4, 4), dtype=np.uint8)
    base_arr[..., 3] = 255
    base_arr[..., :3] = (10, 20, 30)
    top_arr = np.full((4, 4, 4), 200, dtype=np.uint8)
    top_arr[..., 3] = 128
    base = _artifact(tmp_path, base_arr, "base.png")
    top = _artifact(tmp_path, top_arr, "top.png")
    backend = MediaBackend(tmp_path)
    result = _read(backend.overlay_sequences(base, top).frames[0])
    expected = np.asarray(Image.alpha_composite(Image.fromarray(base_arr, "RGBA"), Image.fromarray(top_arr, "RGBA")))
    assert np.array_equal(result, expected)
    with pytest.raises(ValueError, match="未知混合模式"):
        backend.overlay_sequences(base, top, blend="bogus")


def test_unsharp_mask_direction_and_threshold(tmp_path):
    array = _step_edge_array()
    artifact = _artifact(tmp_path, array)
    backend = MediaBackend(tmp_path)

    zero = _read(backend.unsharp_mask_sequence(artifact, amount=0.0, radius=1.0, threshold=0).frames[0])
    assert np.array_equal(zero, array)  # 数量 0 = 恒等

    darkened = _read(backend.unsharp_mask_sequence(artifact, amount=150.0, radius=1.0, threshold=0).frames[0])
    assert np.array_equal(darkened[..., 3], array[..., 3])
    # 边缘两侧对比上升：亮侧过冲到 255、暗侧仍 0（阶跃已饱和）；边界过渡处被强化
    assert darkened[10, 9, 0] == 0 and darkened[10, 10, 0] >= 200
    assert darkened[10, 10, 0] > array[10, 10, 0]

    # 阈值过滤：阈值 200 时（阶跃差 200 不 > 阈值）整图保持原样
    gated = _read(backend.unsharp_mask_sequence(artifact, amount=150.0, radius=1.0, threshold=200).frames[0])
    assert np.array_equal(gated, array)

    with pytest.raises(ValueError, match="数量必须在 0–300 之间"):
        backend.unsharp_mask_sequence(artifact, amount=500.0)
    with pytest.raises(ValueError, match="阈值必须在 0–255 之间"):
        backend.unsharp_mask_sequence(artifact, threshold=-1)


def test_high_pass_outputs_mid_gray_detail(tmp_path):
    edge = _step_edge_array()
    edge_artifact = _artifact(tmp_path, edge)
    backend = MediaBackend(tmp_path)

    detail = _read(backend.high_pass_sequence(edge_artifact, radius=1.0).frames[0])
    assert np.array_equal(detail[..., 3], edge[..., 3])
    assert detail[10, 2, 0] == 128            # 平坦暗侧 = 中灰
    # 边缘两侧：暗侧 < 128、亮侧 > 128（台阶边界）
    assert detail[10, 9, 0] < 128 < detail[10, 10, 0]

    flat = np.full((16, 16, 4), 77, dtype=np.uint8)
    flat[..., 3] = 255
    flat_detail = _read(backend.high_pass_sequence(_artifact(tmp_path, flat, "flat.png"), radius=1.0).frames[0])
    assert (flat_detail[..., :3] == 128).all()  # 纯色图 → 全 128

    with pytest.raises(ValueError, match="半径必须在 0.1–20 之间"):
        backend.high_pass_sequence(edge_artifact, radius=0.0)


def _gray_ramp(tmp_path) -> SequenceArtifact:
    ramp = np.zeros((1, 256, 4), dtype=np.uint8)
    ramp[..., 3] = 255
    ramp[0, :, :3] = np.arange(256, dtype=np.uint8)[:, None]
    return _artifact(tmp_path, ramp, "ramp.png")


def test_curves_identity_and_mid_tone_boost(tmp_path):
    ramp = _gray_ramp(tmp_path)
    backend = MediaBackend(tmp_path)

    identity = _read(backend.curves_sequence(ramp, points=[[0, 0], [1, 1]]).frames[0])
    assert np.array_equal(identity, _read(ramp.frames[0]))

    boosted = _read(backend.curves_sequence(ramp, points=[[0, 0], [0.5, 0.75], [1, 1]]).frames[0])
    assert boosted[0, 0, 0] == 0 and boosted[0, 255, 0] == 255      # 两端不动
    assert 185 <= boosted[0, 128, 0] <= 195                          # 中间调提亮（≈ 192）
    assert boosted[0, 128, 0] > 128
    # GIMP 式三次贝塞尔：穿过控制点且各段光滑（允许过冲，不强制单调）
    assert boosted[0, 128, 0] == 192 or abs(int(boosted[0, 128, 0]) - 191) <= 1

    with pytest.raises(ValueError, match="必须在 0–1 之间且严格递增"):
        backend.curves_sequence(ramp, points=[[0, 0], [0.5, 0.5], [0.5, 0.6], [1, 1]])
    with pytest.raises(ValueError, match="y 必须在 0–1 之间"):
        backend.curves_sequence(ramp, points=[[0, 0], [1, 1.5]])
    # 端点可自由移动（ADR-0185）：x 收缩后区间外按端点 y 裁切
    clipped = _read(backend.curves_sequence(ramp, points=[[0.25, 0.0], [0.75, 1.0]]).frames[0])
    assert clipped[0, 10, 0] == 0    # x < 0.25 → 取首点 y=0
    assert clipped[0, 250, 0] == 255  # x > 0.75 → 取末点 y=1
    lifted = _read(backend.curves_sequence(ramp, points=[[0.25, 0.3], [1.0, 1.0]]).frames[0])
    assert abs(int(lifted[0, 10, 0]) - 77) <= 1  # x < 0.25 → 首点 y=0.3（≈77）


def test_new_nodes_registration_and_params(qt_app):
    gauss = GaussianBlurNode()
    assert gauss.definition.kind == "gaussian_blur" and gauss.NODE_NAME == "高斯模糊"
    assert gauss.params == {"sigma": 1.0}
    unsharp = UnsharpNode()
    assert unsharp.definition.kind == "unsharp_mask"
    assert unsharp.params == {"amount": 100.0, "radius": 1.0, "threshold": 0}
    high = HighPassNode()
    assert high.definition.kind == "high_pass" and high.params == {"radius": 1.0}
    curves = CurvesNode()
    assert curves.definition.kind == "curves" and curves.NODE_NAME == "曲线"
    assert [list(p) for p in curves.params["curve"]] == [[0.0, 0.0], [1.0, 1.0]]
    for node in (gauss, unsharp, high, curves):
        assert node_class_by_kind(node.definition.kind) is type(node)

    overlay = SequenceOverlayNode()
    assert overlay.params["blend"] == "正常（覆盖）"
    assert BLEND_MODE.key_of("正常（覆盖）") == "over"
    assert BLEND_MODE.key_of("正片叠底") == "multiply"


def test_node_execute_mappings(tmp_path):
    class _FakeBackend:
        def __init__(self):
            self.calls = []

        def gaussian_blur_sequence(self, artifact, **kwargs):
            self.calls.append(("gaussian_blur", kwargs)); return "R"

        def overlay_sequences(self, a, b, **kwargs):
            self.calls.append(("overlay", kwargs)); return "R"

        def curves_sequence(self, artifact, **kwargs):
            self.calls.append(("curves", kwargs)); return "R"

        def unsharp_mask_sequence(self, artifact, **kwargs):
            self.calls.append(("unsharp", kwargs)); return "R"

        def high_pass_sequence(self, artifact, **kwargs):
            self.calls.append(("high_pass", kwargs)); return "R"

    artifact = _artifact(tmp_path, _dot_array())
    backend = _FakeBackend()
    GaussianBlurNode.execute([artifact], {"sigma": 2.5}, backend)
    SequenceOverlayNode.execute([artifact, artifact], {"resample": "最近邻", "strategy": "拉伸", "blend": "滤色"}, backend)
    CurvesNode.execute([artifact], {"curve": [[0.0, 0.0], [0.5, 0.75], [1.0, 1.0]]}, backend)
    UnsharpNode.execute([artifact], {"amount": 80.0, "radius": 2.0, "threshold": 5}, backend)
    HighPassNode.execute([artifact], {"radius": 3.0}, backend)
    names = [name for name, _kwargs in backend.calls]
    assert names == ["gaussian_blur", "overlay", "curves", "unsharp", "high_pass"]
    assert backend.calls[0][1] == {"sigma": 2.5}
    assert backend.calls[1][1]["blend"] == "screen"
    assert backend.calls[2][1] == {"points": [[0.0, 0.0], [0.5, 0.75], [1.0, 1.0]]}
    assert backend.calls[3][1] == {"amount": 80.0, "radius": 2.0, "threshold": 5}
    assert backend.calls[4][1] == {"radius": 3.0}


class _Event:
    """最小鼠标事件桩（只实现 CurveEditorWidget 用到的 position/button/accept）。"""

    def __init__(self, x, y, button):
        self._pos = (x, y)
        self._button = button

    def position(self):
        from PySide6 import QtCore

        return QtCore.QPointF(*self._pos)

    def button(self):
        return self._button

    def accept(self):
        pass


def test_curve_editor_widget_contract(qt_app):
    from PySide6 import QtCore

    param = CurveParam(
        "curve", "曲线", default=((0.0, 0.0), (1.0, 1.0)), owned=("curve",), widget_factory=make_curve_editor
    )
    widget = CurveEditorWidget(param)
    assert widget.values() == {"curve": [[0.0, 0.0], [1.0, 1.0]]}

    events: list[str] = []
    widget.gesture_begin.connect(lambda: events.append("begin"))
    widget.gesture_end.connect(lambda: events.append("end"))
    widget.changed.connect(lambda: events.append("changed"))

    left = QtCore.Qt.MouseButton.LeftButton
    right = QtCore.Qt.MouseButton.RightButton
    # 点击空白处加点（归一化 0.5, 0.75）：坐标 = PAD + x*span, SIZE-PAD - y*span
    span = CurveEditorWidget.SIZE - 2 * CurveEditorWidget.PAD
    px = CurveEditorWidget.PAD + 0.5 * span
    py = CurveEditorWidget.SIZE - CurveEditorWidget.PAD - 0.75 * span
    widget.mousePressEvent(_Event(px, py, left))
    # 加点即生效（ADR-0182）：press 立刻 changed（节点参数同步）+ begin，无需拖动
    assert events == ["changed", "begin"]
    widget.mouseMoveEvent(_Event(px, py - 10, left))  # 上拖 → y 变大
    widget.mouseReleaseEvent(_Event(px, py - 10, left))
    assert events[-1] == "end" and "changed" in events
    points = widget.values()["curve"]
    assert len(points) == 3 and points[1][0] == pytest.approx(0.5, abs=1e-6)
    assert points[1][1] > 0.75

    # 右键删掉中间点 → 回到恒等
    widget.mousePressEvent(_Event(px, py - 10, right))
    assert widget.values() == {"curve": [[0.0, 0.0], [1.0, 1.0]]}
    # 端点不能右键删除
    widget.mousePressEvent(_Event(CurveEditorWidget.PAD, CurveEditorWidget.SIZE - CurveEditorWidget.PAD, right))
    assert len(widget.values()["curve"]) == 2

    # set_values 读回（旧存档 / 面板同步）
    widget.set_values({"curve": [[0.0, 0.0], [0.25, 0.4], [1.0, 1.0]]})
    assert widget.values()["curve"] == [[0.0, 0.0], [0.25, 0.4], [1.0, 1.0]]
