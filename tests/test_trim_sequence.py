"""序列截取（trim_sequence）越界钳制语义测试（ADR-0156）。

规则与胶片条控件 ``TrimStripWidget.set_range`` 一致：
- ``start`` 钳到 ``[0, N-1]``，``end`` 钳到 ``[start+1, N]``，区间恒非空；
- 仅空序列与非整数参数抛清晰中文错误。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from gif_node_studio.core.domain import SequenceArtifact
from gif_node_studio.media.backend import MediaBackend

pytestmark = pytest.mark.decision("156")


def _artifact(tmp_path, count: int) -> SequenceArtifact:
    from PIL import Image

    paths = []
    for index in range(count):
        path = tmp_path / f"f{index}.png"
        Image.new("RGB", (2, 2), (index * 20, 0, 0)).save(path)
        paths.append(str(path))
    return SequenceArtifact(tuple(paths), 2, 2, False, str(tmp_path / "cache"))


def _trim(tmp_path, count: int, start: int, end: int):
    return MediaBackend(tmp_path).trim_sequence(_artifact(tmp_path, count), start=start, end=end)


def test_trim_normal_half_open_slice(tmp_path):
    """正常区间：[start, end) 半开截取，帧内容逐字节复制。"""
    result = _trim(tmp_path, 5, 1, 3)
    assert len(result.frames) == 2
    with open(result.frames[0], "rb") as a, open(tmp_path / "f1.png", "rb") as b:
        assert a.read() == b.read()


@pytest.mark.parametrize(
    ("count", "start", "end", "expected"),
    [
        (4, -5, 100, (0, 4)),   # 两端越界 → 全序列
        (4, 0, 0, (0, 1)),      # 空区间 → 单帧（与控件一致，不返回全序列）
        (4, 3, 1, (3, 4)),      # end < start → 保持 start、end 推到 start+1
        (4, 99, 99, (3, 4)),    # start 越界 → 末帧
        (4, 4, 9, (3, 4)),      # start = N → 末帧
        (4, 2, -3, (2, 3)),     # 负 end → 单帧
    ],
)
def test_trim_clamps_like_trim_strip(tmp_path, count, start, end, expected):
    """越界参数静默钳制；结果下标与 ``TrimStripWidget.set_range`` 逐项一致。"""
    result = _trim(tmp_path, count, start, end)
    start_index, end_index = expected
    assert len(result.frames) == end_index - start_index
    with open(result.frames[0], "rb") as a, open(tmp_path / f"f{start_index}.png", "rb") as b:
        assert a.read() == b.read()


def test_trim_empty_sequence_reports_error(tmp_path):
    """空序列无法钳制出合法区间 → 清晰中文错误。"""
    with pytest.raises(ValueError, match="输入序列为空"):
        _trim(tmp_path, 0, 0, 1)


@pytest.mark.parametrize("bad_start, bad_end", [("abc", 1), (0, None), (object(), 1)])
def test_trim_non_integer_reports_error(tmp_path, bad_start, bad_end):
    """非整数参数（类型错误）→ 清晰中文错误。"""
    with pytest.raises(ValueError, match="必须为整数"):
        _trim(tmp_path, 4, bad_start, bad_end)
