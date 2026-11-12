"""超级键（color_key_sequence）语义回归测试。

覆盖「边缘处理强弱 ≠ 0 时背景被留下」的 bug（决策后回归，2026-08）：
- 0% 硬边：与背景色距离 ≤ 0.25 的像素完全透明，其余保留；
- 非 0% 过渡带：**距背景色越近越透明**（羽化）——背景键出、前景保留，
  与 0% 分支同为「键控系数 1 = 完全透明」语义；
- 只减不增：原本透明的像素保持透明（原 alpha × (1 - factor)）。

测试图 2×2：
  (0,0) 纯白        —— 背景（键出色 #ffffff）
  (1,0) 纯红        —— 前景主体
  (0,1) 中灰 192    —— 归一化距离 ≈ 0.247（0% 时落在硬切阈值内；
                       100% 时落在过渡带中部 → 半透明）
  (1,1) 半透明白    —— 原 alpha=128，键出后应降为 0（只减不增）
"""

from __future__ import annotations

import pytest

from PIL import Image

from gif_node_studio.core.domain import SequenceArtifact
from gif_node_studio.media.backend import MediaBackend

WHITE = (255, 255, 255, 255)
RED = (255, 0, 0, 255)
GRAY = (192, 192, 192, 255)
WHITE_SEMI = (255, 255, 255, 128)

pytestmark = pytest.mark.decision("73")


def _make_artifact(tmp_path) -> SequenceArtifact:
    frame = tmp_path / "frame.png"
    image = Image.new("RGBA", (2, 2))
    image.putdata([WHITE, RED, GRAY, WHITE_SEMI])
    image.save(frame)
    return SequenceArtifact((str(frame),), 2, 2, True, str(tmp_path / "cache"))


def _keyed_pixels(tmp_path, strength: float) -> tuple[tuple[int, ...], ...]:
    backend = MediaBackend(tmp_path)
    result = backend.color_key_sequence(
        _make_artifact(tmp_path),
        key_color=(255, 255, 255),
        edge_strength=strength,
    )
    with Image.open(result.frames[0]) as image:
        return tuple(image.convert("RGBA").getdata())


@pytest.mark.parametrize("strength", [0.0, 1.0, 50.0, 100.0])
def test_background_keyed_out_foreground_kept(tmp_path, strength):
    """任何强弱下：背景（键出色）变透明、前景（红色）保留 alpha。"""
    pixels = _keyed_pixels(tmp_path, strength)
    # 背景被抠掉（修复前非 0% 时此处为 255 —— 只有背景被留下）
    assert pixels[0][3] == 0, f"strength={strength} 背景应完全透明，实得 alpha={pixels[0][3]}"
    # 前景保留（修复前非 0% 时此处为 0）
    assert pixels[1][3] == 255, f"strength={strength} 前景应保留，实得 alpha={pixels[1][3]}"
    # RGB 保持原值（只改 alpha）
    assert pixels[0][:3] == (255, 255, 255)
    assert pixels[1][:3] == (255, 0, 0)


def test_hard_edge_zero_strength_binary(tmp_path):
    """0% 硬边二值：阈值内全透明、阈值外全保留（无中间态）。"""
    pixels = _keyed_pixels(tmp_path, 0.0)
    assert pixels[0][3] == 0    # 白：距离 0 ≤ 0.25 → 全键出
    assert pixels[2][3] == 0    # 灰：距离 ≈0.247 ≤ 0.25 → 全键出
    assert pixels[1][3] == 255  # 红：距离 ≈0.816 > 0.25 → 全保留


def test_soft_transition_at_100_percent(tmp_path):
    """100% 大范围柔和过渡：过渡带中部像素半透明（羽化），非二值。"""
    pixels = _keyed_pixels(tmp_path, 100.0)
    # 灰（距离 ≈0.247，inner=0、outer=0.5）：factor ≈ 0.506 → alpha ≈ 126
    assert 0 < pixels[2][3] < 255, f"过渡带应半透明，实得 alpha={pixels[2][3]}"
    assert pixels[0][3] == 0
    assert pixels[1][3] == 255


def test_alpha_only_decreases(tmp_path):
    """只减不增：原 alpha=128 的白像素键出后归零，不反弹。"""
    pixels = _keyed_pixels(tmp_path, 50.0)
    assert pixels[3][3] == 0  # 半透明白距键出色为 0 → 完全键出
