"""分辨率统一 / 序列长度统一 / A通道提取合并 节点测试。

- 分辨率统一（resolution_align）：以 A 分辨率为基准缩放 B（与「序列相加」同款
  缩放算法/策略），输出处理后的 B；供通道合并前对齐分辨率。
- 序列长度统一（length_align）：按 A 长度统一 B——B 短于 A 时循环复制延长，
  B 长于 A 时截取前 len(A) 帧（不再报错）。
- A通道提取（alpha_split）：只物化 alpha 灰度序列 1 份缓存（对比 RGBA 分离 4 份）。
- A通道合并（alpha_merge）：RGB 彩色序列 + alpha 灰度 → RGBA；透明度输入
  自动对齐长度（短延长/长截取）；alpha 可空；帧尺寸不一致仍报错；
  split→merge 往返像素级还原。

Runs offscreen (same convention as the other test modules).
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image
from PySide6 import QtWidgets

from anime_gif_node_studio.domain import SequenceArtifact


@pytest.fixture(scope="session", autouse=True)
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    return app


def make_sequence(tmp_path, frames: int, size=(8, 8), alpha=255, color=None):
    """构造 N 帧 RGBA PNG SequenceArtifact；帧内容随帧号变化（可校验取帧/截取）。

    调用方需传入不同子目录（如 tmp_path/"a"、tmp_path/"b"）避免帧文件互相覆盖。
    """
    from pathlib import Path

    output = Path(tmp_path)
    output.mkdir(exist_ok=True, parents=True)
    paths = []
    for index in range(frames):
        target = output / f"frame_{index:06d}.png"
        base = color or (index * 40 % 256, 0, 0)
        Image.new("RGBA", size, (*base, alpha)).save(target)
        paths.append(str(target))
    return SequenceArtifact(tuple(paths), size[0], size[1], True, str(output))


def test_align_nodes_registration(qapp):
    """四个新节点：注册、类别、端口、参数、帧滑条预览。"""
    from anime_gif_node_studio.node_base import NodeCategory
    from anime_gif_node_studio.nodes import definition_by_kind, node_class_by_kind

    expected = {
        "resolution_align": ("分辨率统一", NodeCategory.SEQUENCE, ["序列A", "序列B"], ["序列图片"], ["resample", "strategy"]),
        "length_align": ("序列长度统一", NodeCategory.SEQUENCE, ["序列A", "序列B"], ["序列图片"], []),
        "alpha_split": ("A通道提取", NodeCategory.PROCESS, ["序列图片"], ["透明度通道"], []),
        "alpha_merge": ("A通道合并", NodeCategory.PROCESS, ["RGB序列", "透明度通道"], ["序列图片"], []),
    }
    for kind, (title, category, inputs, outputs, params) in expected.items():
        definition = definition_by_kind(kind)
        assert definition.title == title
        assert definition.category is category
        assert [p.name for p in definition.inputs] == inputs
        assert [p.name for p in definition.outputs] == outputs
        assert [p.name for p in definition.params] == params
        node = node_class_by_kind(kind)()
        assert node.panel._scrub_frames is True


# ---------------------------------------------------------------------------
# 分辨率统一（resolution_align）
# ---------------------------------------------------------------------------


def test_resolution_align_scales_b_to_a(tmp_path):
    """以 A 分辨率为基准缩放 B：输出尺寸 = A 的尺寸，帧数不变（stretch 铺满）。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    a = make_sequence(tmp_path / "a", frames=4, size=(16, 8), color=(10, 20, 30))
    b = make_sequence(tmp_path / "b", frames=4, size=(8, 8), color=(200, 100, 50))
    result = node_class_by_kind("resolution_align").execute(
        [a, b], {"resample": "最近邻", "strategy": "拉伸"}, backend.for_node("ra")
    )
    assert (result.width, result.height) == (16, 8)
    assert len(result.frames) == 4
    with Image.open(result.frames[0]) as im:
        assert im.size == (16, 8)


def test_resolution_align_fit_has_transparent_edges(tmp_path):
    """策略=适合（fit）：等比缩放容纳，未填满区域全透明黑（与「序列相加」一致）。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    a = make_sequence(tmp_path / "a", frames=2, size=(16, 16), color=(10, 20, 30))
    b = make_sequence(tmp_path / "b", frames=2, size=(8, 4), color=(200, 100, 50))
    result = node_class_by_kind("resolution_align").execute(
        [a, b], {"resample": "双线性", "strategy": "适合"}, backend.for_node("ra")
    )
    with Image.open(result.frames[0]) as im:
        rgba = im.convert("RGBA")
        # 16×16 画布容纳 8×4（等比×2 → 16×8）→ 上下各 4px 透明边。
        assert rgba.getpixel((0, 0))[3] == 0
        assert rgba.getpixel((15, 15))[3] == 0
        # 中央内容区（行 4..11）有内容。
        assert rgba.getpixel((8, 8))[3] == 255


def test_resolution_align_requires_two_inputs(tmp_path):
    """缺少输入时抛出清晰错误。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    a = make_sequence(tmp_path / "a", frames=2)
    with pytest.raises(ValueError, match="两个输入序列"):
        node_class_by_kind("resolution_align").execute([a], {}, backend.for_node("ra"))


# ---------------------------------------------------------------------------
# 序列长度统一（length_align）
# ---------------------------------------------------------------------------


def test_length_align_truncates_b_to_a(tmp_path):
    """按 A 长度从 0 帧截取 B：保留 B 的前 len(A) 帧（字节一致即证取帧正确）。"""
    from pathlib import Path

    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    a = make_sequence(tmp_path / "a", frames=5)
    b = make_sequence(tmp_path / "b", frames=8)
    result = node_class_by_kind("length_align").execute([a, b], {}, backend.for_node("la"))
    assert len(result.frames) == 5
    assert (result.width, result.height) == (b.width, b.height)
    for index, fp in enumerate(result.frames):
        assert Path(fp).read_bytes() == Path(b.frames[index]).read_bytes()


def test_length_align_keeps_all_when_equal(tmp_path):
    """B 长度 == A 长度时全部保留。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    a = make_sequence(tmp_path / "a", frames=3)
    b = make_sequence(tmp_path / "b", frames=3)
    result = node_class_by_kind("length_align").execute([a, b], {}, backend.for_node("la"))
    assert len(result.frames) == 3


def test_length_align_extends_when_b_short(tmp_path):
    """B 短于 A：把 B 的帧循环复制延长到 A 的长度（[f0,f1,f2] + A 长 5 → [f0,f1,f2,f0,f1]）。"""
    from pathlib import Path

    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    a = make_sequence(tmp_path / "a", frames=5)
    b = make_sequence(tmp_path / "b", frames=3)
    result = node_class_by_kind("length_align").execute([a, b], {}, backend.for_node("la"))
    assert len(result.frames) == 5
    expected = [0, 1, 2, 0, 1]  # 循环重复 B 的帧
    for index, fp in enumerate(result.frames):
        assert Path(fp).read_bytes() == Path(b.frames[expected[index]]).read_bytes(), index


# ---------------------------------------------------------------------------
# A通道分离（alpha_split）/ A通道合并（alpha_merge）
# ---------------------------------------------------------------------------


def make_alpha_sequence(tmp_path, frames=3, size=(8, 8)):
    """构造 alpha 逐帧变化的 RGBA 序列（alpha = 40 + 帧号*50）。"""
    output = tmp_path / "alpha_src"
    output.mkdir(exist_ok=True)
    paths = []
    for index in range(frames):
        target = output / f"frame_{index:06d}.png"
        Image.new("RGBA", size, (100, 150, 200, 40 + index * 50)).save(target)
        paths.append(str(target))
    return SequenceArtifact(tuple(paths), size[0], size[1], True, str(output))


def make_gray_alpha_sequence(tmp_path, values, size=(8, 8)):
    """构造「灰度值=alpha」的透明度通道序列（与 A通道提取 的输出形态一致）。

    帧为 R==G==B==value、不透明——A通道合并对透明度输入取灰度值，即 value。
    """
    from pathlib import Path

    output = Path(tmp_path)
    output.mkdir(exist_ok=True, parents=True)
    paths = []
    for index, value in enumerate(values):
        target = output / f"frame_{index:06d}.png"
        Image.new("RGBA", size, (value, value, value, 255)).save(target)
        paths.append(str(target))
    return SequenceArtifact(tuple(paths), size[0], size[1], False, str(output))


def test_alpha_split_outputs_alpha_grayscale(tmp_path):
    """A通道分离：输出灰度序列（R==G==B=原 alpha、不透明），has_alpha=False。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    source = make_alpha_sequence(tmp_path)
    result = node_class_by_kind("alpha_split").execute([source], {}, backend.for_node("as"))
    assert len(result.frames) == len(source.frames)
    assert result.has_alpha is False
    for index, fp in enumerate(result.frames):
        rgba = Image.open(fp).convert("RGBA")
        value = 40 + index * 50
        for pixel in list(rgba.getdata())[:32]:
            assert pixel[:3] == (value, value, value), (index, pixel)
            assert pixel[3] == 255  # 不透明（灰度序列预览可见）


def test_alpha_merge_roundtrip_restores_source(tmp_path):
    """A通道分离 → A通道合并 往返：像素级还原源序列。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    source = make_alpha_sequence(tmp_path)
    alpha_seq = node_class_by_kind("alpha_split").execute([source], {}, backend.for_node("as"))
    merged = node_class_by_kind("alpha_merge").execute(
        [source, alpha_seq], {}, backend.for_node("am")
    )
    assert merged.has_alpha is True
    for index, fp in enumerate(merged.frames):
        assert list(Image.open(fp).convert("RGBA").getdata()) == list(
            Image.open(source.frames[index]).convert("RGBA").getdata()
        ), index


def test_alpha_merge_alpha_optional_opaque(tmp_path):
    """A通道合并：透明度通道未连接 → 按不透明处理（alpha=255）。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    source = make_alpha_sequence(tmp_path)
    merged = node_class_by_kind("alpha_merge").execute([source, None], {}, backend.for_node("am"))
    for fp in merged.frames:
        rgba = Image.open(fp).convert("RGBA")
        assert rgba.getpixel((0, 0))[3] == 255
        # RGB 保留源像素。
        assert rgba.getpixel((0, 0))[:3] == (100, 150, 200)


def test_alpha_merge_aligns_alpha_length(tmp_path):
    """A通道合并：透明度通道长度自动对齐——短于 RGB 循环延长，长于 RGB 截取前 len(RGB) 帧。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    rgb = make_sequence(tmp_path / "rgb", frames=5, size=(8, 8), color=(100, 150, 200))
    # alpha 短（3 帧，灰度 40/90/140）→ 循环延长到 5 帧（40/90/140/40/90）。
    alpha_short = make_gray_alpha_sequence(tmp_path / "ashort", [40, 90, 140])
    merged = node_class_by_kind("alpha_merge").execute(
        [rgb, alpha_short], {}, backend.for_node("am1")
    )
    assert len(merged.frames) == 5
    for index, fp in enumerate(merged.frames):
        expected_alpha = (40, 90, 140)[index % 3]
        assert Image.open(fp).convert("RGBA").getpixel((0, 0))[3] == expected_alpha, index

    # alpha 长（7 帧）→ 截取前 5 帧（灰度 40/90/140/190/240/40/90 → 前 5）。
    alpha_long = make_gray_alpha_sequence(tmp_path / "along", [40, 90, 140, 190, 240, 40, 90])
    merged = node_class_by_kind("alpha_merge").execute(
        [rgb, alpha_long], {}, backend.for_node("am2")
    )
    assert len(merged.frames) == 5
    for index, fp in enumerate(merged.frames):
        assert Image.open(fp).convert("RGBA").getpixel((0, 0))[3] == 40 + index * 50, index


def test_alpha_merge_raises_on_size_mismatch_and_missing_rgb(tmp_path):
    """A通道合并：帧尺寸不一致、RGB 未连接 → 抛清晰错误（长度不再报错）。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    rgb = make_sequence(tmp_path / "rgb", frames=3, size=(8, 8))
    alpha_small = make_sequence(tmp_path / "asmall", frames=3, size=(4, 4))
    with pytest.raises(ValueError, match="帧尺寸不一致"):
        node_class_by_kind("alpha_merge").execute([rgb, alpha_small], {}, backend.for_node("am1"))
    with pytest.raises(ValueError, match="RGB序列未连接"):
        node_class_by_kind("alpha_merge").execute([None, None], {}, backend.for_node("am2"))
