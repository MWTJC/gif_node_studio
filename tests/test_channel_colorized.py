"""通道分离/合并「灰度输出 / 灰度输入」勾选框（纯色通道图模式，方案 A，ADR-0201）。

- 「RGBA 通道分离」：`grayscale_output` 默认勾选 = 四路灰度图（旧行为）；
  取消 = R→RGB(v,0,0)、G→(0,v,0)、B→(0,0,v)（alpha 恒 255），A 通道恒灰度；
  与「清理透明像素」正交（v 仍按清洗后的通道值取）。
- 「RGBA 通道合并」：`grayscale_input` 默认勾选 = 各输入取灰度（`convert L`，旧行为）；
  取消 = 红/绿/蓝输入各取自身颜色平面（R 取 R、G 取 G、B 取 B），A 通道恒按灰度。
  与「灰度输出」取消后的纯色通道图配对时，split→merge 像素级可逆；错配不保证。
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

pytestmark = pytest.mark.decision("201")


def _artifact(tmp_path, frames_rgba, name="src"):
    folder = tmp_path / name
    folder.mkdir(exist_ok=True)
    frames = []
    for index, image in enumerate(frames_rgba):
        frame = folder / f"frame_{index:06d}.png"
        image.save(frame)
        frames.append(str(frame))
    return SequenceArtifact(tuple(frames), frames_rgba[0].width, frames_rgba[0].height, True, str(folder))


def _rgb(artifact, index=0) -> list[tuple[int, int, int]]:
    image = Image.open(artifact.frames[index])
    assert image.mode == "RGB"
    assert image.convert("RGBA").getchannel("A").getextrema() == (255, 255)
    return list(image.getdata())


def test_toggle_params_declared_default_checked(qt_app):
    split = {p.name: p for p in definition_by_kind("channel_split").params}
    assert isinstance(split["grayscale_output"], BoolParam)
    assert split["grayscale_output"].label == "灰度输出"
    assert split["grayscale_output"].default is True
    merge = {p.name: p for p in definition_by_kind("channel_merge").params}
    assert isinstance(merge["grayscale_input"], BoolParam)
    assert merge["grayscale_input"].label == "灰度输入"
    assert merge["grayscale_input"].default is True


def test_split_colorized_outputs_are_pure_color_planes(tmp_path):
    frame = Image.new("RGBA", (3, 1))
    frame.putdata([
        (200, 100, 50, 255),
        (10, 20, 30, 128),
        (0, 255, 0, 0),  # 全透明、隐藏绿幕色
    ])
    artifact = _artifact(tmp_path, [frame])
    red, green, blue, alpha = split_channels(
        tmp_path / "ws", None, artifact, grayscale_output=False
    )

    assert _rgb(red) == [(200, 0, 0), (10, 0, 0), (0, 0, 0)]
    assert _rgb(green) == [(0, 100, 0), (0, 20, 0), (0, 0, 0)]  # 默认清理透明像素
    assert _rgb(blue) == [(0, 0, 50), (0, 0, 30), (0, 0, 0)]
    # A 通道恒灰度（不受本开关影响）
    assert _rgb(alpha) == [(255, 255, 255), (128, 128, 128), (0, 0, 0)]
    for channel in (red, green, blue, alpha):
        assert channel.has_alpha is False


def test_colorized_split_still_respects_clean_transparent(tmp_path):
    frame = Image.new("RGBA", (1, 1), (0, 255, 0, 0))
    artifact = _artifact(tmp_path, [frame])
    raw = split_channels(tmp_path / "ws", None, artifact, clean_transparent=False, grayscale_output=False)
    assert _rgb(raw[1]) == [(0, 255, 0)]  # 未清理：隐藏绿色仍进 G（纯绿分量）


def test_colorized_roundtrip_is_pixel_exact(tmp_path):
    frame = Image.new("RGBA", (2, 2))
    frame.putdata([(200, 100, 50, 255), (10, 20, 30, 128), (0, 255, 0, 0), (7, 8, 9, 255)])
    artifact = _artifact(tmp_path, [frame])
    # clean_transparent=False：全透明像素隐藏 RGB 也参与往返（默认清理下隐藏位归 0，见 ADR-0197）
    red, green, blue, alpha = split_channels(
        tmp_path / "ws", None, artifact, clean_transparent=False, grayscale_output=False
    )
    merged = merge_channels(
        tmp_path / "ws2", None, red, green, blue, alpha, grayscale_input=False
    )
    restored = Image.open(merged.frames[0]).convert("RGBA")
    assert restored.tobytes() == frame.tobytes()


def test_colorized_merge_reads_matching_color_planes(tmp_path):
    """彩色输入按「红取 R 面、绿取 G 面、蓝取 B 面」解析（非灰度亮度）。"""
    frame = Image.new("RGB", (1, 1))
    frames = []
    for index, color in enumerate(((10, 99, 88), (77, 20, 66), (55, 44, 30))):
        path = tmp_path / f"c{index}.png"
        Image.new("RGB", (1, 1), color).save(path)
        frames.append(str(path))
    red = SequenceArtifact((frames[0],), 1, 1, False, str(tmp_path))
    green = SequenceArtifact((frames[1],), 1, 1, False, str(tmp_path))
    blue = SequenceArtifact((frames[2],), 1, 1, False, str(tmp_path))
    merged = merge_channels(tmp_path / "ws", None, red, green, blue, None, grayscale_input=False)
    assert Image.open(merged.frames[0]).convert("RGBA").getpixel((0, 0)) == (10, 20, 30, 255)


def test_mismatched_toggles_do_not_restore(tmp_path):
    """错配（彩色输出 + 灰度输入）不保证还原：纯红 (v,0,0) 的亮度是 0.299v。"""
    frame = Image.new("RGBA", (1, 1), (200, 0, 0, 255))
    artifact = _artifact(tmp_path, [frame])
    red, green, blue, alpha = split_channels(
        tmp_path / "ws", None, artifact, grayscale_output=False
    )
    merged = merge_channels(tmp_path / "ws2", None, red, green, blue, alpha, grayscale_input=True)
    pixel = Image.open(merged.frames[0]).convert("RGBA").getpixel((0, 0))
    assert pixel[0] != 200


def test_node_execute_dispatches_toggles(qt_app, tmp_path):
    from gif_node_studio.nodes.channel_nodes import ChannelMergeNode, ChannelSplitNode

    frame = Image.new("RGBA", (1, 1), (200, 100, 50, 255))
    artifact = _artifact(tmp_path, [frame])
    out = ChannelSplitNode.execute(
        [artifact], {"clean_transparent": True, "grayscale_output": False}, MediaBackend(tmp_path / "n1")
    )
    assert _rgb(out.ports["R"]) == [(200, 0, 0)]
    assert _rgb(out.ports["G"]) == [(0, 100, 0)]

    merged = ChannelMergeNode.execute(
        [out.ports["R"], out.ports["G"], out.ports["B"], out.ports["A"]],
        {"grayscale_input": False},
        MediaBackend(tmp_path / "n2"),
    )
    assert Image.open(merged.frames[0]).convert("RGBA").getpixel((0, 0)) == (200, 100, 50, 255)
