"""RGBA 通道分离：全透明像素的隐藏 RGB 不计入 R/G/B 通道（ADR-0197）。

背景：straight alpha 图像在 alpha==0 处仍保留不可见的底色 RGB。示例方案
「用法说明简图制作」里「空白序列 #00ff00 → A 通道合并（透明度 = 空白序列 #000000
= 0）→ 序列叠加」得到的透明画布上残留绿幕色，G 通道被整幅顶成 255（G可视化
整幅发绿，而 R/B 可视化只剩图标）。修复：R/G/B 通道对 alpha==0 的像素输出 0；
半透明/不透明像素原值不动（不预乘）；A 通道恒为原 alpha。
"""

from __future__ import annotations

import pytest
from PIL import Image

from gif_node_studio.core.domain import SequenceArtifact
from gif_node_studio.media.backend_sequence import merge_channels, split_channels

pytestmark = pytest.mark.decision("197")


def _artifact(tmp_path, frames_rgba):
    frame_dir = tmp_path / "src"
    frame_dir.mkdir(exist_ok=True)
    frames = []
    for index, image in enumerate(frames_rgba):
        frame = frame_dir / f"frame_{index:06d}.png"
        image.save(frame)
        frames.append(str(frame))
    return SequenceArtifact(tuple(frames), frames_rgba[0].width, frames_rgba[0].height, True, str(frame_dir))


def _gray(artifact, index=0) -> list[int]:
    image = Image.open(artifact.frames[index])
    assert image.mode == "RGB"
    band = image.getchannel("R")
    assert list(image.getchannel("G").getdata()) == list(band.getdata())  # R==G==B 灰度
    return list(band.getdata())


def test_transparent_hidden_rgb_not_counted_in_rgb_channels(tmp_path):
    frame = Image.new("RGBA", (2, 2))
    frame.putdata([
        (0, 255, 0, 0),      # 全透明，隐藏绿幕色（示例方案残留）
        (200, 100, 50, 255), # 不透明：原值保留
        (10, 20, 30, 128),   # 半透明：不预乘，原值保留
        (0, 0, 0, 0),        # 全透明黑
    ])
    artifact = _artifact(tmp_path, [frame])
    red, green, blue, alpha = split_channels(tmp_path / "ws", None, artifact)

    assert _gray(red) == [0, 200, 10, 0]
    assert _gray(green) == [0, 100, 20, 0], "全透明像素的隐藏绿色不得进入 G 通道"
    assert _gray(blue) == [0, 50, 30, 0]
    assert _gray(alpha) == [0, 255, 128, 0], "A 通道恒为原 alpha"
    for channel in (red, green, blue, alpha):
        assert channel.has_alpha is False


def test_opaque_source_roundtrip_unchanged(tmp_path):
    """无全透明像素（如 GIF / 普通图片序列）：与原语义一致，split→merge 像素级还原。"""
    frame = Image.new("RGBA", (2, 2), (12, 240, 70, 255))
    frame.putpixel((1, 1), (90, 30, 200, 255))
    artifact = _artifact(tmp_path, [frame])
    red, green, blue, alpha = split_channels(tmp_path / "ws", None, artifact)

    assert _gray(red) == [12, 12, 12, 90]
    assert _gray(green) == [240, 240, 240, 30]
    assert _gray(blue) == [70, 70, 70, 200]
    assert _gray(alpha) == [255, 255, 255, 255]

    merged = merge_channels(tmp_path / "ws2", None, red, green, blue, alpha)
    restored = Image.open(merged.frames[0]).convert("RGBA")
    assert restored.tobytes() == frame.tobytes()
