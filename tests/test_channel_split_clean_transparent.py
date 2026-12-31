"""RGBA 通道分离「清理透明像素」参数（ADR-0197）。

背景：straight alpha 图像在 alpha==0 处仍保留不可见的底色 RGB。示例方案
「用法说明简图制作」里「空白序列 #00ff00 → A 通道合并（透明度 = 空白序列 #000000
= 0）→ 序列叠加」得到的透明画布上残留绿幕色，直接拆通道会让 G 通道整幅 255
（G可视化整幅发绿）。该行为落成节点显式勾选框 `clean_transparent`「清理透明像素」：
默认勾选 = 全透明像素的 R/G/B 记 0；取消勾选 = 按原始通道值拆（含隐藏 RGB）。
半透明/不透明像素恒为原值（不预乘）；A 通道恒为原 alpha。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image

from gif_node_studio.core.domain import SequenceArtifact
from gif_node_studio.media.backend import MediaBackend
from gif_node_studio.media.backend_sequence import merge_channels, split_channels
from gif_node_studio.nodes.definitions import BoolParam
from gif_node_studio.nodes.registry import definition_by_kind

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


def _hidden_rgb_frame() -> Image.Image:
    frame = Image.new("RGBA", (2, 2))
    frame.putdata([
        (0, 255, 0, 0),      # 全透明，隐藏绿幕色（示例方案残留）
        (200, 100, 50, 255), # 不透明：原值保留
        (10, 20, 30, 128),   # 半透明：不预乘，原值保留
        (0, 0, 0, 0),        # 全透明黑
    ])
    return frame


def test_clean_transparent_param_declared_default_true(qt_app):
    params = {p.name: p for p in definition_by_kind("channel_split").params}
    assert "clean_transparent" in params
    param = params["clean_transparent"]
    assert isinstance(param, BoolParam)
    assert param.label == "清理透明像素"
    assert param.default is True


def test_default_clean_zeroes_transparent_hidden_rgb(tmp_path):
    artifact = _artifact(tmp_path, [_hidden_rgb_frame()])
    red, green, blue, alpha = split_channels(tmp_path / "ws", None, artifact)

    assert _gray(red) == [0, 200, 10, 0]
    assert _gray(green) == [0, 100, 20, 0], "默认勾选：全透明像素的隐藏绿色不得进入 G 通道"
    assert _gray(blue) == [0, 50, 30, 0]
    assert _gray(alpha) == [0, 255, 128, 0], "A 通道恒为原 alpha"
    for channel in (red, green, blue, alpha):
        assert channel.has_alpha is False


def test_clean_disabled_keeps_raw_channel_values(tmp_path):
    artifact = _artifact(tmp_path, [_hidden_rgb_frame()])
    red, green, blue, alpha = split_channels(tmp_path / "ws", None, artifact, clean_transparent=False)

    assert _gray(red) == [0, 200, 10, 0]
    assert _gray(green) == [255, 100, 20, 0], "取消勾选：按原始通道值拆（含隐藏 RGB）"
    assert _gray(blue) == [0, 50, 30, 0]
    assert _gray(alpha) == [0, 255, 128, 0]


def test_opaque_source_roundtrip_unchanged(tmp_path):
    """无全透明像素（如 GIF / 普通图片序列）：开关两种取值输出相同，split→merge 像素级还原。"""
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


def test_node_execute_dispatches_clean_transparent(qt_app, tmp_path):
    from gif_node_studio.nodes.channel_nodes import ChannelSplitNode

    artifact = _artifact(tmp_path, [_hidden_rgb_frame()])
    cleaned = ChannelSplitNode.execute([artifact], {"clean_transparent": True}, MediaBackend(tmp_path / "n1"))
    raw = ChannelSplitNode.execute([artifact], {"clean_transparent": False}, MediaBackend(tmp_path / "n2"))
    assert _gray(cleaned.ports["G"]) == [0, 100, 20, 0]
    assert _gray(raw.ports["G"]) == [255, 100, 20, 0]
    # 其余三路在两种取值下一致
    for name in ("R", "B", "A"):
        assert _gray(cleaned.ports[name]) == _gray(raw.ports[name])
