"""ico输入节点（IcoInputNode）语义测试。

覆盖：
- backend.decode_ico：解码 ICO 容器内全部分辨率为 PNG，返回顺序 = 从大到小；
- 节点级：IcoInputNode 定义/注册/execute（标签 → 机器键 → backend.decode_ico）；
- 清单语义：kind=STATIC_SEQUENCE、preview = 首张（最大分辨率）源文件；
- 下游流通：format_manifest 把各分辨率作为静态序列逐帧物化（帧数一致）。

测试图：Pillow 生成 3 分辨率（48/32/16）RGBA ICO，写入 tmp_path。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PIL import Image

from gif_node_studio.core.domain import MediaKind
from gif_node_studio.media.backend import MediaBackend
from gif_node_studio.nodes.input_nodes import IcoInputNode
from gif_node_studio.nodes.registry import NODE_CLASSES, node_class_by_kind, node_definitions

pytestmark = pytest.mark.decision("122")


def _make_ico(tmp_path) -> str:
    """生成 3 分辨率（48/32/16）RGBA ICO 文件，返回路径。"""
    target = tmp_path / "sample.ico"
    base = Image.new("RGBA", (48, 48), (255, 0, 0, 255))
    base.save(target, format="ICO", sizes=[(48, 48), (32, 32), (16, 16)])
    return str(target)


def _decoded_sizes(tmp_path) -> list[tuple[int, int]]:
    backend = MediaBackend(tmp_path)
    manifest = IcoInputNode.execute([], {"path": _make_ico(tmp_path)}, backend)
    sizes: list[tuple[int, int]] = []
    for source in manifest.sources:
        with Image.open(source) as image:
            sizes.append(image.size)
    return sizes


def test_ico_decode_order_largest_first(tmp_path):
    """解码结果从大到小：面积降序（48/32/16）。"""
    sizes = _decoded_sizes(tmp_path)
    assert sizes == [(48, 48), (32, 32), (16, 16)]


def test_ico_input_manifest_semantics(tmp_path):
    """输出为静态序列清单；preview 引用首张（最大分辨率）源文件。"""
    backend = MediaBackend(tmp_path)
    manifest = IcoInputNode.execute([], {"path": _make_ico(tmp_path)}, backend)
    assert manifest.kind is MediaKind.STATIC_SEQUENCE
    assert len(manifest.sources) == 3
    assert manifest.preview == manifest.sources[0]
    with Image.open(manifest.preview) as image:
        assert image.size == (48, 48)


def test_ico_input_requires_path(tmp_path):
    """未选文件报清晰中文错误。"""
    backend = MediaBackend(tmp_path)
    with pytest.raises(ValueError, match="请选择输入文件"):
        IcoInputNode.execute([], {"path": ""}, backend)


def test_ico_input_registered(qt_app):
    """注册表按稳定 kind 解析 + 目录含该节点。"""
    assert node_class_by_kind("ico_input") is IcoInputNode
    assert "ico_input" in [definition.kind for definition in node_definitions()]
    assert IcoInputNode in NODE_CLASSES


@pytest.mark.decision("188")
def test_ico_input_multisize_format_rejected(tmp_path):
    """多尺寸 ICO 过格式化被拒：图片序列要求所有帧分辨率唯一（ADR-0188）。"""
    backend = MediaBackend(tmp_path)
    manifest = IcoInputNode.execute([], {"path": _make_ico(tmp_path)}, backend)
    with pytest.raises(ValueError, match="分辨率唯一"):
        backend.format_manifest(manifest)


@pytest.mark.decision("188")
def test_ico_input_single_size_flows_through_format(tmp_path):
    """单尺寸 ICO 分辨率唯一：符合 SEQUENCE 定义，可正常格式化解开。"""
    single = tmp_path / "single.ico"
    Image.new("RGBA", (32, 32), (0, 255, 0, 255)).save(single, format="ICO", sizes=[(32, 32)])
    backend = MediaBackend(tmp_path)
    manifest = IcoInputNode.execute([], {"path": str(single)}, backend)
    assert len(manifest.sources) == 1
    sequence = backend.format_manifest(manifest)
    assert len(sequence.frames) == 1
    assert (sequence.width, sequence.height) == (32, 32)
