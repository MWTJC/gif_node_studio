"""色阶（levels_sequence / LevelsNode）语义测试。

覆盖：
- 输入黑白场：≤ 黑场 → 纯黑、≥ 白场 → 纯白、区间内线性重映射——这就是
  「曲线两端加台阶」（把接近纯白/纯黑的浅灰吸到两端），也是本节点存在的理由；
- 伽马：``y = x ** (1/gamma)``（>1 提亮中间调、<1 压暗中间调，PS/GIMP 同约定）；
- 输出区间：把结果压进 [输出黑场, 输出白场]（互换即整体反相）；
- 默认参数是恒等映射（0/255/1.0/0/255 = 不改动画面）；
- Alpha 逐像素保留；产物命名与尺寸契约；
- 边界：黑场 ≥ 白场、通道值越界、伽马越界 → 清晰中文错误；
- 节点级：声明（kind / 标题 / 默认参数 / 注册表解析）与 execute 参数映射。

测试图：256×4 的 0..255 灰阶横条——**第 0 行第 0 列放了一个半透明像素**，故所有
灰阶断言都读第 1 行（干净的一整条 ramp），半透明像素只在 Alpha 用例里使用。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

import numpy as np
from PIL import Image

from gif_node_studio.core.domain import SequenceArtifact
from gif_node_studio.media.backend import MediaBackend
from gif_node_studio.nodes.process_nodes import LevelsNode
from gif_node_studio.nodes.registry import NODE_CLASSES, node_class_by_kind

RAMP_ROW = 1  # 干净 ramp 行（第 0 行第 0 列被半透明像素占用）

pytestmark = pytest.mark.decision("140")


def _ramp_artifact(tmp_path, name: str = "ramp.png"):
    """0..255 灰阶横条（256×4），另有一个半透明像素（Alpha 保留断言用）。"""
    array = np.zeros((4, 256, 4), dtype=np.uint8)
    ramp = np.arange(256, dtype=np.uint8)
    array[..., 0] = ramp
    array[..., 1] = ramp
    array[..., 2] = ramp
    array[..., 3] = 255
    array[0, 0] = (10, 20, 30, 128)
    frame = tmp_path / name
    Image.fromarray(array, "RGBA").save(frame)
    artifact = SequenceArtifact((str(frame),), 256, 4, True, str(tmp_path / "cache"))
    return artifact, np.asarray(Image.open(frame).convert("RGBA"))


def _read(path: str) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGBA"))


def test_input_black_white_points_clamp_and_remap(tmp_path):
    """黑场以下全黑、白场以上全白、中间线性重映射，且整体单调不减。"""
    artifact, _source = _ramp_artifact(tmp_path)
    result = MediaBackend(tmp_path).levels_sequence(artifact, in_black=64, in_white=192)
    after = _read(result.frames[0])
    assert after[RAMP_ROW, 0, 0] == 0
    assert after[RAMP_ROW, 63, 0] == 0
    assert after[RAMP_ROW, 64, 0] == 0     # 恰在黑场 → 纯黑
    assert after[RAMP_ROW, 192, 0] == 255  # 恰在白场 → 纯白
    assert after[RAMP_ROW, 255, 0] == 255
    # 64..192 的中点 128 → 输出灰阶中点（127.5 → 128）
    assert after[RAMP_ROW, 128, 0] == pytest.approx(128, abs=1)
    values = after[RAMP_ROW, :, 0].astype(int)
    assert np.all(np.diff(values) >= 0)


def test_default_params_are_identity(tmp_path):
    """默认（0/255/1.0/0/255）= 恒等映射：画面不被改动（新节点默认不改素材）。"""
    artifact, source = _ramp_artifact(tmp_path)
    after = _read(MediaBackend(tmp_path).levels_sequence(artifact).frames[0])
    assert np.array_equal(after, source)


@pytest.mark.parametrize(
    "gamma, expected",
    [(2.0, 181), (0.5, 64)],  # 128/255 = 0.502 → ^0.5 = 0.708 → 181；^2 = 0.252 → 64
)
def test_gamma_curve_moves_midtones(tmp_path, gamma, expected):
    """伽马 >1 提亮中间调、<1 压暗中间调（两端固定不动）。"""
    artifact, _source = _ramp_artifact(tmp_path)
    after = _read(MediaBackend(tmp_path).levels_sequence(artifact, gamma=gamma).frames[0])
    assert after[RAMP_ROW, 128, 0] == pytest.approx(expected, abs=1)
    assert after[RAMP_ROW, 0, 0] == 0        # 黑端固定
    assert after[RAMP_ROW, 255, 0] == 255    # 白端固定


def test_output_range_compresses_result(tmp_path):
    """输出黑白场把结果压进目标区间（不动输入映射的相对关系）。"""
    artifact, _source = _ramp_artifact(tmp_path)
    after = _read(
        MediaBackend(tmp_path).levels_sequence(artifact, out_black=50, out_white=200).frames[0]
    )
    assert after[RAMP_ROW, 0, 0] == 50
    assert after[RAMP_ROW, 255, 0] == 200
    assert after[RAMP_ROW, 128, 0] == pytest.approx(50 + 0.50196 * 150, abs=1)


def test_output_range_swap_inverts(tmp_path):
    """输出黑白场互换 = 整体反相（暗 → 亮）。"""
    artifact, _source = _ramp_artifact(tmp_path)
    after = _read(
        MediaBackend(tmp_path).levels_sequence(artifact, out_black=255, out_white=0).frames[0]
    )
    assert after[RAMP_ROW, 0, 0] == 255
    assert after[RAMP_ROW, 255, 0] == 0
    assert after[RAMP_ROW, 128, 0] == pytest.approx(127, abs=1)


def test_alpha_preserved_exactly(tmp_path):
    """Alpha 逐像素保留（半透明像素不被 LUT 改写），RGB 确实按 LUT 变化。"""
    artifact, source = _ramp_artifact(tmp_path)
    after = _read(MediaBackend(tmp_path).levels_sequence(artifact, in_black=64).frames[0])
    assert np.array_equal(after[..., 3], source[..., 3])
    assert after[0, 0, 3] == 128
    assert after[0, 0, 0] != source[0, 0, 0]


def test_frame_naming_and_size_contract(tmp_path):
    """产物约定：逐帧 PNG 命名、尺寸不变、has_alpha 沿用输入。"""
    artifact, _source = _ramp_artifact(tmp_path)
    result = MediaBackend(tmp_path).levels_sequence(artifact, in_white=200)
    assert result.frames[0].endswith("frame_000000.png")
    assert (result.width, result.height) == (256, 4)
    assert result.has_alpha is True


def test_rejects_bad_args(tmp_path):
    """非法参数 → 清晰中文错误。"""
    artifact, _source = _ramp_artifact(tmp_path)
    backend = MediaBackend(tmp_path)
    with pytest.raises(ValueError, match="输入黑场必须小于输入白场"):
        backend.levels_sequence(artifact, in_black=200, in_white=100)
    with pytest.raises(ValueError, match="输入黑场必须小于输入白场"):
        backend.levels_sequence(artifact, in_black=0, in_white=0)
    with pytest.raises(ValueError, match="输入黑场必须在 0–255 之间"):
        backend.levels_sequence(artifact, in_black=300)
    with pytest.raises(ValueError, match="输出白场必须在 0–255 之间"):
        backend.levels_sequence(artifact, out_white=-1)
    with pytest.raises(ValueError, match="伽马必须在 0.1–9.9 之间"):
        backend.levels_sequence(artifact, gamma=0.05)
    with pytest.raises(ValueError, match="伽马必须在 0.1–9.9 之间"):
        backend.levels_sequence(artifact, gamma=15.0)


@pytest.fixture(scope="module")
def qt_app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_levels_node_definition(qt_app):
    """节点声明：kind / 标题 / 默认参数（恒等映射）/ 注册表可解析。"""
    node = LevelsNode()
    assert node.definition.kind == "levels"
    assert node.NODE_NAME == "色阶"
    assert node.params == {
        "in_black": 0,
        "in_white": 255,
        "gamma": 1.0,
        "out_black": 0,
        "out_white": 255,
    }
    assert node.definition.panel.scrub_frames is True
    assert node_class_by_kind("levels") is LevelsNode
    assert LevelsNode in NODE_CLASSES


def test_levels_node_execute_maps_params(tmp_path):
    """节点级 execute：参数按名传给后端（转数值类型）。"""
    calls: list[tuple] = []

    class _FakeBackend:
        def levels_sequence(self, artifact, **kwargs):
            calls.append((artifact, kwargs))
            return "RESULT"

    artifact, _source = _ramp_artifact(tmp_path)
    result = LevelsNode.execute(
        [artifact],
        {"in_black": 32, "in_white": 208, "gamma": 1.4, "out_black": 8, "out_white": 247},
        _FakeBackend(),
    )
    assert result == "RESULT"
    passed, kwargs = calls[0]
    assert passed is artifact
    assert kwargs == {
        "in_black": 32,
        "in_white": 208,
        "gamma": 1.4,
        "out_black": 8,
        "out_white": 247,
    }
