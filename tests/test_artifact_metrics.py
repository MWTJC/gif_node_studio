"""伪影诊断（media/artifact_metrics.measure_frames + ArtifactMetricsNode）测试。

覆盖三块：

1. **纯度量语义**（`media/artifact_metrics.py`，无 IO）——振铃过冲只在「暗侧低、
   亮侧高、且亮侧紧邻像素更高」时计数；边缘过渡宽度区分硬边/软边；平坦区噪声、
   孤立斑点、色数统计的口径边界；
2. **后端**（`backend_analysis.artifact_metrics`）——GIF 清单（自有缓存副本）与
   图片序列两条路径、采样帧数语义、热力图预览、以及视频清单/已修改序列清单的
   清晰中文报错；
3. **节点**（`ArtifactMetricsNode`）——声明（kind/标题/默认参数/注册表）与
   execute 的「参数 → 后端关键字」映射。

度量口径与 2026-09 源侧伪影调查探针一致（见
docs/research/gif-source-artifacts-and-node-candidates.md），因此这里的用例同时
是「节点数值可与归档实测数字对照」的回归护栏。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

import numpy as np
from PIL import Image, ImageDraw

from gif_node_studio.core.domain import CropSpec, MediaKind, MediaManifest, SequenceArtifact
from gif_node_studio.media import artifact_metrics as metrics
from gif_node_studio.media.backend import MediaBackend
from gif_node_studio.nodes.analysis_nodes import ArtifactMetricsNode
from gif_node_studio.nodes.registry import NODE_CLASSES, node_class_by_kind

DARK, BRIGHT = 40, 200

pytestmark = pytest.mark.decision("135")


def _image(height: int = 48, width: int = 48, fill: int = DARK) -> np.ndarray:
    return np.full((height, width, 3), fill, dtype=np.uint8)


def _step_with_halo() -> np.ndarray:
    """暗底 | 1 px 过冲亮像素 | 亮块：强边亮侧紧邻像素比亮侧平台亮 55 级。"""
    image = _image()
    image[:, 24:] = BRIGHT
    image[:, 24] = 255
    return image


def _clean_step() -> np.ndarray:
    image = _image()
    image[:, 24:] = BRIGHT
    return image


def test_ringing_counts_bright_overshoot_only():
    """过冲像素比亮侧平台高 55 级：过冲均值 ≈55、100% 强边计为「有过冲」。"""
    mean_overshoot, share = metrics.ringing(metrics.luma(_step_with_halo()))
    assert mean_overshoot == pytest.approx(55.0, abs=1.0)
    assert share == pytest.approx(1.0)


def test_ringing_clean_step_has_no_overshoot():
    """理想硬边（无过冲）：过冲均值 0、无过冲边缘占比 0（不把普通阶跃算成白边）。"""
    mean_overshoot, share = metrics.ringing(metrics.luma(_clean_step()))
    assert mean_overshoot == pytest.approx(0.0, abs=0.01)
    assert share == pytest.approx(0.0)


def test_edge_width_hard_smaller_than_soft():
    """过渡宽度：1 px 硬边 = 1；两级过渡（含一级 >60 的强跳变）> 硬边。"""
    hard = metrics.edge_width(metrics.luma(_clean_step()))
    soft_image = _image()
    soft_image[:, 21] = 120
    soft_image[:, 22:] = BRIGHT
    soft = metrics.edge_width(metrics.luma(soft_image))
    assert hard == pytest.approx(1.0)
    assert soft > hard


def test_flat_noise_zero_on_uniform_and_positive_on_noise():
    """平坦区噪声：纯色 0；叠 ±20 随机噪声后显著大于 0。"""
    uniform = _image(fill=120)
    assert metrics.flat_noise(metrics.luma(uniform)) == pytest.approx(0.0)

    rng = np.random.default_rng(7)
    noisy = np.full((48, 48, 3), 120, dtype=np.int16)
    noisy += rng.integers(-20, 21, size=noisy.shape)
    assert metrics.flat_noise(metrics.luma(noisy.clip(0, 255).astype(np.uint8))) > 5.0


def test_speckle_only_counts_outliers_inside_flat_regions():
    """孤立斑点口径：只在**局部平坦**（3×3 跨度 ≤30）里统计偏离中值 >15 的像素。

    平坦底 100 上撒几处 128（跨度 28 → 计入）；高对比孤立点（255 on 40，
    跨度 215）不算斑点——它是边缘/强结构，不是抖动杂点；纯色图 0。
    """
    assert metrics.speckle(_image(fill=100)) == pytest.approx(0.0)

    flat_outliers = _image(fill=100)
    for y in range(4, 44, 8):
        for x in range(4, 44, 8):
            flat_outliers[y, x] = 128
    assert metrics.speckle(flat_outliers) > 0.0

    high_contrast = _image(fill=40)
    for y in range(4, 44, 8):
        for x in range(4, 44, 8):
            high_contrast[y, x] = 255
    assert metrics.speckle(high_contrast) == pytest.approx(0.0)


def test_color_stats_and_measure_frames_aggregate():
    """色数统计：单色图 1 色 100%；两帧并集 = 两色；每帧色数取中位。"""
    one = _image(fill=100)
    two = _image(fill=150)
    colors, share, _packed = metrics.color_stats(one)
    assert colors == 1
    assert share == pytest.approx(1.0)

    result = metrics.measure_frames([one, two])
    assert result["每帧色数"] == 1
    assert result["并集色数"] == 2
    assert result["最大单色占比"] == pytest.approx(100.0)
    assert set(result) == {
        "每帧色数", "并集色数", "最大单色占比", "平坦区噪声",
        "振铃过冲", "有过冲边缘", "边缘过渡宽度", "孤立斑点",
    }


def test_measure_frames_rejects_empty_input():
    with pytest.raises(ValueError, match="没有可度量的帧"):
        metrics.measure_frames([])


def test_heatmap_marks_overshoot_and_speckle_pixels():
    """热力图：过冲像素涂红、平坦区斑点涂蓝，其余像素保持原值。"""
    image = _step_with_halo()
    image[4:14, 4:14] = 100  # 远处一块平坦底
    image[8, 8] = 128  # 平坦底里的温和离群点（局部跨度 28 → 斑点）
    marked = metrics.heatmap(image)
    assert tuple(marked[24, 24]) == (255, 48, 48)
    assert tuple(marked[8, 8]) == (64, 144, 255)
    assert tuple(marked[30, 30]) == tuple(image[30, 30])


def _write_gif(tmp_path, frames: int = 4, size: int = 32) -> str:
    path = tmp_path / "sample.gif"
    images = []
    for index in range(frames):
        image = Image.new("RGB", (size, size), (40, 40, 40))
        ImageDraw.Draw(image).rectangle(
            [(index * 5) % size, 0, (index * 5) % size + 8, size], fill=(200, 200, 200)
        )
        images.append(image)
    images[0].save(path, save_all=True, append_images=images[1:], duration=50, loop=0)
    return str(path)


def test_backend_gif_metrics_and_sampling(tmp_path):
    """GIF 清单路径：采样帧数语义 + 指标键齐全 + 预览图落在本节点工作区。"""
    backend = MediaBackend(tmp_path)
    manifest = MediaManifest(kind=MediaKind.ANIMATED_IMAGE, sources=(_write_gif(tmp_path),))

    result = backend.artifact_metrics(manifest, samples=2)
    assert result.metadata["指标来源"] == "GIF 文件（采样 2 / 4 帧）"
    assert result.metadata["分辨率"] == "32 × 32"
    assert set(result.metadata) >= {"振铃过冲", "过冲边缘占比", "边缘过渡宽度", "孤立斑点占比"}
    preview = tmp_path / "artifact_metrics"
    assert os.path.commonpath([result.path, str(tmp_path)]) == str(tmp_path)
    assert os.path.isfile(result.path)

    # 采样帧数 0 = 全部帧
    full = backend.artifact_metrics(manifest, samples=0)
    assert full.metadata["指标来源"] == "GIF 文件（采样 4 / 4 帧）"


def test_backend_heatmap_preview_and_sequence_path(tmp_path):
    """热力图预览 + 图片序列（格式化输出）路径。"""
    backend = MediaBackend(tmp_path)
    manifest = MediaManifest(kind=MediaKind.ANIMATED_IMAGE, sources=(_write_gif(tmp_path),))
    heatmap_result = backend.artifact_metrics(manifest, samples=1, heatmap=True)
    assert os.path.basename(heatmap_result.path) == "heatmap.png"

    frame = tmp_path / "frame_000000.png"
    Image.fromarray(_step_with_halo()).save(frame)
    sequence = SequenceArtifact((str(frame),), 48, 48, False, str(tmp_path / "cache"))
    seq_result = backend.artifact_metrics(None, sequence, samples=1)
    assert seq_result.metadata["指标来源"] == "图片序列（采样 1 / 1 帧）"
    assert seq_result.metadata["分辨率"] == "48 × 48"


def test_backend_rejects_unusable_inputs(tmp_path):
    """清晰中文报错：无输入 / 视频清单 / 已被裁剪的序列清单 / 文件不存在。"""
    backend = MediaBackend(tmp_path)

    with pytest.raises(ValueError, match="节点无输入"):
        backend.artifact_metrics(None, None)

    with pytest.raises(ValueError, match="请先接「格式化」"):
        backend.artifact_metrics(MediaManifest(kind=MediaKind.VIDEO, sources=("v.mp4",)), None)

    cropped = MediaManifest(
        kind=MediaKind.STATIC_SEQUENCE, sources=("a.png",), crop=CropSpec(left=0.1)
    )
    with pytest.raises(ValueError, match="已被裁剪/截取/缩放"):
        backend.artifact_metrics(cropped, None)

    missing = MediaManifest(kind=MediaKind.ANIMATED_IMAGE, sources=(str(tmp_path / "none.gif"),))
    with pytest.raises(ValueError, match="输入文件不存在"):
        backend.artifact_metrics(missing, None)

    with pytest.raises(ValueError, match="不能为负数"):
        backend.artifact_metrics(
            MediaManifest(kind=MediaKind.ANIMATED_IMAGE, sources=(_write_gif(tmp_path),)), None, samples=-1
        )


@pytest.fixture(scope="module")
def qt_app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_artifact_metrics_node_definition(qt_app):
    """节点声明：kind / 标题 / 默认参数 / 注册表解析（分析类第 5 个节点）。"""
    node = ArtifactMetricsNode()
    assert node.definition.kind == "artifact_metrics"
    assert node.NODE_NAME == "伪影诊断"
    assert node.params == {"samples": 8, "heatmap": False}
    assert node_class_by_kind("artifact_metrics") is ArtifactMetricsNode
    assert ArtifactMetricsNode in NODE_CLASSES


def test_artifact_metrics_node_execute_maps_params(tmp_path):
    """节点级 execute：参数按名映射到后端关键字（含未连接端口 None 的容错）。"""
    calls: list[tuple] = []

    class _FakeBackend:
        def artifact_metrics(self, manifest=None, sequence=None, **kwargs):
            calls.append((manifest, sequence, kwargs))
            return "RESULT"

    backend = _FakeBackend()
    frame = tmp_path / "frame_000000.png"
    Image.fromarray(_step_with_halo()).save(frame)
    sequence = SequenceArtifact((str(frame),), 48, 48, False, str(tmp_path / "cache"))

    result = ArtifactMetricsNode.execute(
        [None, sequence], {"samples": 4, "heatmap": True}, backend
    )
    assert result == "RESULT"
    manifest, passed_sequence, kwargs = calls[0]
    assert manifest is None and passed_sequence is sequence
    assert kwargs == {"samples": 4, "heatmap": True}
