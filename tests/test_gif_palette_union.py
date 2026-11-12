"""GIF 复杂色表（gifski 式每帧局部色表）支持测试（ADR-0123）。

覆盖：
- `gif_palette_entries`：帧间色表并集 >256 时**不抛错**，返回完整并集
  （GIF 只约束单帧 ≤256 色，帧间并集无上限）；
- `probe_gif` 口径准确：非退化全局表 → 「N 色（全局表）」；无/退化全局表
  → 「N 色（每帧色表并集）」；
- `analysis_palette`（gif调色板查看）：并集超限时返回真实并集数，
  `palette_swatch` 固定 16×16 色块图只显示前 256 格（不越界、不报错）。

测试图：二进制构造 1×1 两帧 GIF，每帧带独立 256 色局部表（红系/蓝系），
无全局表 → 并集 = 511 > 256；对照变体带非退化全局表。
"""

from __future__ import annotations

import os
import struct
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PIL import Image

from gif_node_studio.core.domain import MediaKind, MediaManifest
from gif_node_studio.media.backend import MediaBackend
from gif_node_studio.media.backend_analysis import palette_swatch
from gif_node_studio.media.media_info import (
    _gif_parse,
    gif_frame_palettes,
    gif_palette_entries,
    gif_palette_type,
    probe_gif,
)
from gif_node_studio.nodes.analysis_nodes import PaletteViewNode


# ---- 二进制构造：每帧独立局部色表的 1×1 GIF（GIF89a） ----

pytestmark = pytest.mark.decision("123")


def _lzw_subblock(idx: int, min_code: int) -> bytes:
    """1 像素帧：clear + pixel(idx) + eoi，码宽 = min_code+1，LSB-first 打包。"""
    clear, eoi = 1 << min_code, (1 << min_code) + 1
    width = min_code + 1
    codes = [clear, idx, eoi]
    nbytes = (width * 3 + 7) // 8
    out = bytearray(nbytes)
    bitpos = 0
    for code in codes:
        for b in range(width):
            if code & (1 << b):
                out[bitpos >> 3] |= 1 << (bitpos & 7)
            bitpos += 1
    return bytes([nbytes, *out, 0])


def _frame(lct: bytes, idx: int) -> bytes:
    """Image descriptor（1×1，LCT 标志 + 尺寸位）+ LCT + LZW 数据。"""
    n = len(lct) // 3
    size_bits, min_code = {256: (7, 8), 128: (6, 7)}[n]
    desc = struct.pack("<BHHHHB", 0x2C, 0, 0, 1, 1, 0x80 | size_bits)
    return desc + lct + bytes([min_code]) + _lzw_subblock(idx, min_code)


def _frame_global(idx: int) -> bytes:
    """无局部表的帧（用全局表索引）：描述符 packed=0x00。"""
    desc = struct.pack("<BHHHHB", 0x2C, 0, 0, 1, 1, 0x00)
    return desc + bytes([8]) + _lzw_subblock(idx, 8)


def _build_gif(path: Path, lcts: list[bytes], idxs: list[int], global_table: bytes | None = None) -> Path:
    if global_table is not None:
        lsd = struct.pack("<HHBBB", 1, 1, 0x80 | 0x07, 0, 0) + global_table
    else:
        lsd = struct.pack("<HHBBB", 1, 1, 0x00, 0, 0)
    data = b"GIF89a" + lsd
    for lct, idx in zip(lcts, idxs):
        data += _frame(lct, idx)
    if global_table is not None and not lcts:
        data += _frame_global(idxs[0])
    path.write_bytes(data + b"\x3b")
    return path


def _lct_reds() -> bytes:
    return b"".join(bytes([i, 0, 0]) for i in range(256))


def _lct_blues() -> bytes:
    return b"".join(bytes([0, 0, i]) for i in range(256))


def _per_frame_gif(tmp_path) -> Path:
    """无全局表 + 每帧 256 色局部表（红系/蓝系）→ 并集 511 > 256。"""
    return _build_gif(tmp_path / "per_frame.gif", [_lct_reds(), _lct_blues()], [5, 200])


def _global_gif(tmp_path) -> Path:
    """非退化全局表（256 色）+ 无局部表 → 全局表口径。"""
    gct = b"".join(bytes([i * 3 % 256, i % 256, 255 - i]) for i in range(256))
    return _build_gif(tmp_path / "global.gif", [], [5], global_table=gct)


def _both_gif(tmp_path) -> Path:
    """非退化全局表 + 每帧局部表 → 组合形态（demo.gif 同构）。"""
    gct = b"".join(bytes([i * 3 % 256, i % 256, 255 - i]) for i in range(256))
    return _build_gif(tmp_path / "both.gif", [_lct_reds(), _lct_blues()], [5, 200], global_table=gct)


# ---- 测试 ----

def test_union_gt_256_returns_full(tmp_path):
    """并集 >256 不抛错，返回完整条目（ADR-0123）。"""
    gif = _per_frame_gif(tmp_path)
    entries, transparent = gif_palette_entries(gif)
    assert len(entries) == 511  # 红系 256 + 蓝系 256 − 公共 (0,0,0)
    assert transparent is None


def test_probe_gif_scope_labels(tmp_path):
    """口径准确：无全局表 → 「并集」；非退化全局表 → 「全局表」。"""
    gif = _per_frame_gif(tmp_path)
    info = probe_gif(gif)
    assert info["颜色板颜色数"] == "511 色（每帧色表并集）"

    gif2 = _global_gif(tmp_path)
    info2 = probe_gif(gif2)
    assert info2["颜色板颜色数"] == "256 色（全局表）"


def test_analysis_palette_union_and_swatch(tmp_path):
    """gif调色板查看：并集超限不报错；色块图固定 16×16 截断显示前 256。"""
    gif = _per_frame_gif(tmp_path)
    backend = MediaBackend(tmp_path)
    from gif_node_studio.core.domain import MediaKind, MediaManifest

    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(gif),))
    colors, has_transparency = backend.analysis_palette(manifest)
    assert len(colors) == 511  # 元数据「颜色数」如实显示并集总数
    assert has_transparency is False

    swatch = palette_swatch(tmp_path, colors, has_transparency)
    with Image.open(swatch) as image:
        # 固定 16×16 色块图（16*12 + 15*1 = 207），不越界、不抛错。
        assert image.size == (207, 207)


def test_parse_global_table_field(tmp_path):
    """_gif_parse 记录全局表条目（口径判断依据）。"""
    gif = _per_frame_gif(tmp_path)
    parsed = _gif_parse(gif)
    assert parsed["global_table"] is None  # 无全局表
    gif2 = _global_gif(tmp_path)
    assert len(_gif_parse(gif2)["global_table"]) == 256


# ---- 调色板类型（gif输入 / gif优化分析 元数据，ADR-0126） ----

def test_gif_palette_type_labels(tmp_path):
    """调色板类型分类：仅每帧局部 / 仅全局 / 全局+每帧局部。"""
    assert gif_palette_type(_per_frame_gif(tmp_path)) == "仅每帧局部色表"
    assert gif_palette_type(_global_gif(tmp_path)) == "仅全局色表"
    assert gif_palette_type(_both_gif(tmp_path)) == "全局色表 + 每帧局部色表"


def test_probe_gif_has_palette_type(tmp_path):
    """probe_gif 元数据含「调色板类型」（gif输入 节点经 describe_output 合并）。"""
    info = probe_gif(_both_gif(tmp_path))
    assert info["调色板类型"] == "全局色表 + 每帧局部色表"


def test_analysis_gif_frames_metadata_palette_type(tmp_path):
    """gif优化分析 元数据含「调色板类型」。"""
    backend = MediaBackend(tmp_path)
    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(_per_frame_gif(tmp_path)),))
    _first, _frames, metadata = backend.analysis_gif_frames(manifest, mode="stored")
    assert metadata["调色板类型"] == "仅每帧局部色表"


# ---- 逐帧色表（调色板查看 slider，ADR-0126） ----

def test_gif_frame_palettes_per_frame_lct(tmp_path):
    """每帧局部表：各帧色表 = 各自 LCT（红系/蓝系），透明标志随 GCE。"""
    palettes, flags = gif_frame_palettes(_per_frame_gif(tmp_path))
    assert len(palettes) == 2
    assert len(palettes[0]) == 256 and len(palettes[1]) == 256
    assert palettes[0][5] == (5, 0, 0)    # 红系 LCT 索引 5
    assert palettes[1][200] == (0, 0, 200)  # 蓝系 LCT 索引 200
    assert flags == [False, False]


def test_gif_frame_palettes_global_fallback(tmp_path):
    """无局部表帧 → 回退非退化全局表。"""
    palettes, _flags = gif_frame_palettes(_global_gif(tmp_path))
    assert len(palettes) == 1
    assert len(palettes[0]) == 256
    assert palettes[0][5] == (5 * 3 % 256, 5 % 256, 255 - 5)  # GCT 索引 5


def test_analysis_palette_frames(tmp_path):
    """逐帧色表出图：帧数一致、色块图固定 207×207、元数据含并集/透明。"""
    backend = MediaBackend(tmp_path)
    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(_per_frame_gif(tmp_path)),))
    first, frames, metadata = backend.analysis_palette_frames(manifest)
    assert len(frames) == 2
    assert Path(first).is_file()
    for frame in frames:
        with Image.open(frame) as image:
            assert image.size == (207, 207)
    assert metadata["帧数"] == 2
    assert metadata["每帧颜色数"] == "256"
    assert metadata["并集颜色数"] == 511
    assert metadata["调色板类型"] == "仅每帧局部色表"


def test_palette_view_node_gif_slider_frames(qt_app, tmp_path):
    """调色板查看节点：GIF 输入 → AnalysisResult.frames（帧滑条逐帧查看）。"""
    backend = MediaBackend(tmp_path)
    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(_per_frame_gif(tmp_path)),))
    result = PaletteViewNode.execute([manifest], {}, backend)
    assert len(result.frames) == 2
    assert Path(result.path).is_file()
    assert result.metadata["帧数"] == 2


@pytest.fixture(scope="module")
def qt_app():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    return app
