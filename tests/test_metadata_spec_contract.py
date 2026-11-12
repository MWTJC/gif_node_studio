"""输出元数据字段声明（ADR-0142）契约测试。

覆盖：
- 常量字段集与 ``media_info.default_describe_output`` 的**基础键**一致（防两处漂移）；
- 族基类默认：序列节点 → 3 项、清单节点 → 2 项；``FormatNode`` 清单→序列特例；
- 导出终端：7 个覆写节点各自的基础字段（GIF 优化恒 3 项、PNG 输出 2 项）；
- 空态骨架文案：只列基础字段 + 占位符，``extras`` 追加一行提示；
- UI 接线：``HelpWidget`` 在无结果时显示骨架、有结果时显示结果。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace

import pytest

from PIL import Image
from PySide6 import QtWidgets

from gif_node_studio.core.domain import (
    AnalysisResult,
    MediaKind,
    MediaManifest,
    MultiOutput,
    SequenceArtifact,
)
from gif_node_studio.media.media_info import default_describe_output, gif_export_summary, image_dimensions
from gif_node_studio.nodes.analysis_nodes import (
    ArtifactMetricsNode,
    GifAnalysisNode,
    IcoAnalysisNode,
    PaletteViewNode,
    ResolutionViewNode,
)
from gif_node_studio.nodes.export_nodes import (
    ApngExportNode,
    GifExportFfmpegNode,
    GifExportGifskiNode,
    GifExportNode,
    GifOptimizeNode,
    IconComposeNode,
    PngExportNode,
    WebpExportNode,
)
from gif_node_studio.nodes.manifest_nodes import FormatNode, ManifestNode
from gif_node_studio.nodes.metadata_spec import (
    ANALYSIS_META,
    EXPORT_FILE_META,
    FILE_LIST_META,
    GIF_EXPORT_META,
    MANIFEST_META,
    SEQUENCE_META,
    MetadataSpec,
)
from gif_node_studio.nodes.node_base import StudioNode
from gif_node_studio.nodes.registry import NODE_CLASSES
from gif_node_studio.nodes.sequence_nodes import SequenceNode

pytestmark = pytest.mark.decision("142")


def _artifact() -> SequenceArtifact:
    return SequenceArtifact((), 8, 6, False, "cache")


def _manifest() -> MediaManifest:
    # 不存在的源文件 → 默认行为只给基础两项（不触发探测）。
    return MediaManifest(MediaKind.STATIC_SEQUENCE, ("no_such_file.png",))


# ---------------------------------------------------------------------------
# 常量与默认引擎的一致性
# ---------------------------------------------------------------------------

def test_sequence_meta_matches_default_engine():
    info = default_describe_output(_artifact())
    assert tuple(info) == SEQUENCE_META.labels
    assert SEQUENCE_META.labels == ("帧数", "尺寸", "包含透明通道")


def test_manifest_meta_matches_base_fields():
    info = default_describe_output(_manifest())
    assert tuple(info) == MANIFEST_META.labels == ("媒体类型", "源文件数")
    assert MANIFEST_META.extras is True  # 运行后追加文件探测项


def test_analysis_meta_matches_preview_file_fields(tmp_path):
    frame = tmp_path / "preview.png"
    Image.new("RGB", (3, 2)).save(frame)
    info = default_describe_output(AnalysisResult(str(frame), {}))
    assert tuple(info) == ANALYSIS_META.labels == ("文件名", "文件大小", "尺寸")


def test_file_list_meta_matches_tuple_output(tmp_path):
    frame = tmp_path / "out.png"
    Image.new("RGB", (1, 1)).save(frame)
    info = default_describe_output([str(frame)])
    assert tuple(info) == FILE_LIST_META.labels == ("输出文件数", "输出总大小")


# ---------------------------------------------------------------------------
# 节点声明：族默认 + 覆写
# ---------------------------------------------------------------------------

def test_family_defaults_and_format_override():
    assert SequenceNode.METADATA_SPEC is SEQUENCE_META
    assert ManifestNode.METADATA_SPEC is MANIFEST_META
    # 清单 → 序列：产物是序列，族默认（清单）不适用。
    assert FormatNode.METADATA_SPEC is SEQUENCE_META


def test_every_node_declares_a_valid_spec():
    for node_class in NODE_CLASSES:
        spec = node_class.METADATA_SPEC
        assert isinstance(spec, MetadataSpec), node_class.__name__
        labels = spec.labels
        assert labels, f"{node_class.__name__} 未声明基础字段（60 个节点均应有基础清单）"
        assert len(labels) == len(set(labels)), f"{node_class.__name__} 字段标签重复：{labels}"
        assert all(label.strip() for label in labels)
        for field in spec.fields:
            assert field.placeholder, f"{node_class.__name__} 缺少空态占位符"


def test_multi_output_specs_match_port_summaries():
    """多输出节点的基础字段 = 默认引擎的「端口名 + 帧数/尺寸」逐通道展开。"""
    from gif_node_studio.nodes.channel_nodes import ChannelSplitNode
    from gif_node_studio.nodes.sequence_nodes import SequenceRazorNode

    channels = MultiOutput({name: _artifact() for name in ("R", "G", "B", "A")})
    assert ChannelSplitNode.METADATA_SPEC.labels == tuple(default_describe_output(channels))

    razor = MultiOutput({"段A": _artifact(), "段B": _artifact()})
    assert SequenceRazorNode.METADATA_SPEC.labels == tuple(default_describe_output(razor))


def test_input_nodes_declare_output_kind_spec():
    from gif_node_studio.nodes.input_nodes import (
        BlankSequenceNode,
        GifInputNode,
        GradientSequenceNode,
        IcoInputNode,
        ImageSequenceInputNode,
        VideoInputNode,
    )

    # 4 个输入节点产物是格式化清单；2 个序列生成器产物是图片序列。
    for node_class in (VideoInputNode, ImageSequenceInputNode, GifInputNode, IcoInputNode):
        assert node_class.METADATA_SPEC is MANIFEST_META, node_class.__name__
    for node_class in (BlankSequenceNode, GradientSequenceNode):
        assert node_class.METADATA_SPEC is SEQUENCE_META, node_class.__name__


def test_sequence_family_uses_sequence_spec():
    """无自定 describe_output 的序列节点，基础字段必须与默认序列摘要一致。"""
    for node_class in NODE_CLASSES:
        if not issubclass(node_class, SequenceNode):
            continue
        if "describe_output" in node_class.__dict__:
            continue  # 导出终端自定义展示，单独断言
        if node_class.METADATA_SPEC is not SEQUENCE_META:
            continue  # PNG 序列导出 → 文件列表
        assert node_class.METADATA_SPEC.labels == tuple(default_describe_output(_artifact())), (
            node_class.__name__
        )


def test_manifest_family_uses_manifest_spec():
    for node_class in NODE_CLASSES:
        if not issubclass(node_class, ManifestNode):
            continue
        if node_class is FormatNode:
            continue  # 清单 → 序列：产物是序列，已在 test_family_defaults_and_format_override 断言
        assert node_class.METADATA_SPEC is MANIFEST_META, node_class.__name__
        assert node_class.METADATA_SPEC.labels == tuple(default_describe_output(_manifest())), (
            node_class.__name__
        )


def test_export_specs_match_describe_output():
    # 非 GIF 导出终端：实测输出尺寸 + 文件大小（ADR-0143）。
    still_payload = MultiOutput({}, metadata={"尺寸": "512 × 512", "文件大小": "1.00 KiB"})
    for node_class in (IconComposeNode, WebpExportNode, ApngExportNode):
        assert node_class.METADATA_SPEC is EXPORT_FILE_META, node_class.__name__
        assert tuple(node_class.describe_output(still_payload)) == ("尺寸", "文件大小"), (
            node_class.__name__
        )

    # GIF 导出终端：尺寸 / 帧速 / 文件大小（三项保证）。
    gif_payload = MultiOutput(
        {}, metadata={"尺寸": "320 × 240", "帧速": "12 fps", "文件大小": "1.00 KiB"}
    )
    for node_class in (GifExportNode, GifExportFfmpegNode, GifExportGifskiNode):
        assert node_class.METADATA_SPEC is GIF_EXPORT_META, node_class.__name__
        assert tuple(node_class.describe_output(gif_payload)) == ("尺寸", "帧速", "文件大小"), (
            node_class.__name__
        )

    assert PngExportNode.METADATA_SPEC is FILE_LIST_META
    assert tuple(PngExportNode.describe_output(["/tmp/a.png"])) == ("输出文件数", "输出总大小")

    optimize_payload = MultiOutput(
        {}, metadata={"优化前大小": "2.00 KiB", "优化后大小": "1.00 KiB", "压缩率": "50.0%"}
    )
    assert GifOptimizeNode.METADATA_SPEC.labels == ("优化前大小", "优化后大小", "压缩率")
    assert tuple(GifOptimizeNode.describe_output(optimize_payload)) == GifOptimizeNode.METADATA_SPEC.labels

    # WebP 透明序列支持追加「编码」：基础字段是子集，故 extras=True。
    webp_payload = MultiOutput(
        {},
        metadata={"尺寸": "320 × 240", "文件大小": "1.00 KiB", "编码": "无损（序列含透明）"},
    )
    info = WebpExportNode.describe_output(webp_payload)
    assert tuple(info)[:2] == WebpExportNode.METADATA_SPEC.labels
    assert WebpExportNode.METADATA_SPEC.extras is True


def test_gif_export_summary_reads_actual_file(tmp_path):
    """GIF 导出摘要读回产物：尺寸/帧速与文件实际一致（不解码像素）。"""
    frames = [Image.new("RGBA", (8, 6), (index * 40, 0, 0, 255)) for index in range(3)]
    path = tmp_path / "a.gif"
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=100, loop=0)

    info = gif_export_summary(path)
    assert info["尺寸"] == "8 × 6"
    assert info["帧速"].endswith(" fps")
    assert 9.5 <= float(info["帧速"].split()[0]) <= 10.5  # 100ms/帧 → 10 fps

    missing = gif_export_summary(tmp_path / "nope.gif")
    assert missing == {"尺寸": "—", "帧速": "—"}  # 键始终存在（保证字段齐全）


def test_image_dimensions_reads_export_file(tmp_path):
    path = tmp_path / "frame.png"
    Image.new("RGBA", (12, 7)).save(path)
    assert image_dimensions(path) == "12 × 7"
    assert image_dimensions(tmp_path / "missing.png") == "—"


def test_analysis_nodes_use_analysis_spec():
    for node_class in (
        PaletteViewNode,
        ResolutionViewNode,
        GifAnalysisNode,
        IcoAnalysisNode,
        ArtifactMetricsNode,
    ):
        assert node_class.METADATA_SPEC is ANALYSIS_META, node_class.__name__


# ---------------------------------------------------------------------------
# 空态骨架文案
# ---------------------------------------------------------------------------

def test_skeleton_text_lists_base_fields_only():
    assert SEQUENCE_META.skeleton_text() == "帧数：—\n尺寸：—\n包含透明通道：—"
    assert MANIFEST_META.skeleton_text() == "媒体类型：—\n源文件数：—\n（运行后追加详细信息）"
    assert MetadataSpec().skeleton_text() == ""  # 未声明 → 调用方回落通用文案


def test_help_widget_shows_skeleton_then_runtime_metadata():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from gif_node_studio.ui.widgets import HelpWidget

    node = SimpleNamespace(
        definition=SimpleNamespace(title="测试节点", category=SimpleNamespace(value="序列处理")),
        help="说明",
        output_metadata={},
        METADATA_SPEC=SEQUENCE_META,
    )
    widget = HelpWidget()
    widget.show_node(node)
    assert widget.metadata.text() == "帧数：—\n尺寸：—\n包含透明通道：—"

    node.output_metadata = {"帧数": 3, "尺寸": "8 × 6", "包含透明通道": "否"}
    widget.show_node(node)
    assert widget.metadata.text() == "帧数：3\n尺寸：8 × 6\n包含透明通道：否"
    widget.deleteLater()
    app.processEvents()


def test_help_widget_falls_back_without_spec():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from gif_node_studio.ui.widgets import HelpWidget

    node = SimpleNamespace(
        definition=SimpleNamespace(title="无声明", category=SimpleNamespace(value="分析")),
        help="",
        output_metadata={},
    )
    widget = HelpWidget()
    widget.show_node(node)
    assert widget.metadata.text() == "运行节点后将在此显示输出元数据。"
    widget.deleteLater()
    app.processEvents()
