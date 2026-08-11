"""Tests for the four new requirements:

- 序列相加（sequence_add）：以 A 分辨率为基准缩放 B 后追加；缩放算法/策略可选；
- 序列往复 → 序列倒带（ping_pong）：只倒序输出，不再自行追加；
- RGBA 通道分离（channel_split）：一进四出，通道均以灰度图输出；
- 图片1:1分辨率查看（res1to1_view）：改为可滑条逐帧查看序列。

Runs offscreen (same convention as the other test modules).
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image
from PySide6 import QtCore, QtWidgets

from anime_gif_node_studio.domain import SequenceArtifact


@pytest.fixture(scope="session", autouse=True)
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    return app


def make_test_gif(path, frames=5):
    """生成 N 帧的小 GIF（与 test_nodes_refactor 同款辅助，用于 GIF 清单测试）。"""
    images = [Image.new("RGB", (8, 8), (i * 40, 0, 0)) for i in range(frames)]
    images[0].save(path, save_all=True, append_images=images[1:], duration=100, loop=0)
    return path


def make_sequence_artifact(tmp_path, frames: int, size=(8, 8)):
    """构造 N 帧 RGBA PNG SequenceArtifact：颜色随帧号变化（可校验倒带/拼接取帧）。"""
    output = tmp_path / "src_seq"
    output.mkdir(exist_ok=True)
    paths = []
    for index in range(frames):
        target = output / f"frame_{index:06d}.png"
        Image.new("RGBA", size, (index * 40 % 256, 0, 0, 255)).save(target)
        paths.append(str(target))
    return SequenceArtifact(tuple(paths), size[0], size[1], True, str(output))


def make_sequence_artifact_flat(tmp_path, frames: int, size: tuple[int, int], color: tuple[int, int, int]):
    """构造指定尺寸/固定颜色/帧数的 RGBA SequenceArtifact（可校验缩放与拼接）。"""
    output = tmp_path / f"seq_{color[0]}_{color[1]}_{color[2]}"
    output.mkdir(exist_ok=True)
    paths = []
    for index in range(frames):
        target = output / f"frame_{index:06d}.png"
        Image.new("RGBA", size, (*color, 255)).save(target)
        paths.append(str(target))
    return SequenceArtifact(tuple(paths), size[0], size[1], True, str(output))


# ---------------------------------------------------------------------------
# 序列往复 → 序列倒带
# ---------------------------------------------------------------------------


def test_sequence_rewind_node_registered(qapp):
    """序列往复→序列倒带：kind 稳定（ping_pong），标题改为「序列倒带」，序列处理分类，帧滑条预览。"""
    from anime_gif_node_studio.node_base import NodeCategory
    from anime_gif_node_studio.nodes import definition_by_kind, node_class_by_kind

    definition = definition_by_kind("ping_pong")
    assert definition.title == "序列倒带"
    assert definition.category is NodeCategory.SEQUENCE
    assert [p.name for p in definition.inputs] == ["序列图片"]
    assert [p.name for p in definition.outputs] == ["序列图片"]
    node = node_class_by_kind("ping_pong")()
    assert node.panel._scrub_frames is True
    assert "倒带" in node.help


def test_rewind_sequence_reverses_only(tmp_path):
    """序列倒带：只输出倒序帧，不再自行追加序列（原往复会输出 2N 帧）。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    artifact = make_sequence_artifact(tmp_path, frames=4)
    result = node_class_by_kind("ping_pong").execute([artifact], {}, backend.for_node("rewind"))
    assert len(result.frames) == 4  # 不追加 → 帧数不变
    for k in range(4):
        assert Path(result.frames[k]).read_bytes() == Path(artifact.frames[3 - k]).read_bytes()
    assert result.width == artifact.width and result.height == artifact.height


# ---------------------------------------------------------------------------
# 序列相加
# ---------------------------------------------------------------------------


def test_sequence_add_node_registered(qapp):
    """序列相加：序列处理分类、双输入（序列A/序列B）、缩放算法/缩放策略参数、帧滑条预览。"""
    from anime_gif_node_studio.node_base import NodeCategory
    from anime_gif_node_studio.nodes import definition_by_kind, node_class_by_kind
    from anime_gif_node_studio.options import RESAMPLE, SCALE_STRATEGY

    definition = definition_by_kind("sequence_add")
    assert definition.title == "序列相加"
    assert definition.category is NodeCategory.SEQUENCE
    assert [p.name for p in definition.inputs] == ["序列A", "序列B"]
    assert [p.name for p in definition.outputs] == ["序列图片"]
    params = {p.name: p for p in definition.params}
    assert list(params) == ["resample", "strategy"]
    assert params["resample"].kind == "choice"
    # 选项唯一源头：choices/default 由 options.RESAMPLE / options.SCALE_STRATEGY 派生。
    assert params["resample"].choices == RESAMPLE.labels
    assert params["resample"].default == RESAMPLE.default
    assert params["strategy"].choices == SCALE_STRATEGY.labels
    assert params["strategy"].default == SCALE_STRATEGY.default
    node = node_class_by_kind("sequence_add")()
    assert node.panel._scrub_frames is True


def test_concat_sequences_fit_strategy(tmp_path):
    """序列相加（适合）：以 A 分辨率为基准，B 完整容纳居中，未填满区域为全透明黑。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    a = make_sequence_artifact_flat(tmp_path, frames=2, size=(20, 10), color=(200, 0, 0))
    b = make_sequence_artifact_flat(tmp_path, frames=3, size=(10, 20), color=(0, 0, 200))
    result = node_class_by_kind("sequence_add").execute(
        [a, b],
        {"resample": "Lanczos", "strategy": "适合"},
        backend.for_node("add"),
    )
    # 帧数 = A + B；分辨率 = A。
    assert len(result.frames) == 5
    assert result.width == 20 and result.height == 10
    # A 帧原样复制（字节一致）。
    for k in range(2):
        assert Path(result.frames[k]).read_bytes() == Path(a.frames[k]).read_bytes()
    # B 帧：10x20 → 适合 20x10 → scale=min(2, 0.5)=0.5 → 5x10，水平居中（左 7px）。
    # 内容区 x∈[7,12)、y∈[0,10)；左右留透明黑边，画布中心为 B 的蓝色。
    with Image.open(result.frames[2]) as im:
        rgba = im.convert("RGBA")
        assert rgba.getpixel((0, 0)) == (0, 0, 0, 0), "左上角应全透明黑"
        assert rgba.getpixel((10, 5))[:3] == (0, 0, 200), "中心应为 B 的蓝色"
        assert rgba.getpixel((10, 5))[3] == 255
        assert rgba.getpixel((6, 0))[3] == 0 and rgba.getpixel((12, 0))[3] == 0, "左右透明边"
        assert rgba.getpixel((10, 0))[3] == 255, "纵向铺满（无上下透明边）"


def test_concat_sequences_stretch_strategy(tmp_path):
    """序列相加（拉伸）：B 不保纵横比铺满 A 画布，无透明区域。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    a = make_sequence_artifact_flat(tmp_path, frames=1, size=(20, 10), color=(200, 0, 0))
    b = make_sequence_artifact_flat(tmp_path, frames=1, size=(5, 40), color=(0, 200, 0))
    result = node_class_by_kind("sequence_add").execute(
        [a, b], {"resample": "双线性", "strategy": "拉伸"}, backend.for_node("add")
    )
    assert len(result.frames) == 2
    with Image.open(result.frames[1]) as im:
        rgba = im.convert("RGBA")
        assert rgba.size == (20, 10)
        for xy in ((0, 0), (19, 9), (10, 5)):
            assert rgba.getpixel(xy)[3] == 255, xy  # 拉伸铺满 → 无透明


def test_concat_sequences_fill_strategy(tmp_path):
    """序列相加（填充）：B 保纵横比放大到铺满画布（cover），溢出居中裁剪，画面填满无透明。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    a = make_sequence_artifact_flat(tmp_path, frames=1, size=(20, 10), color=(200, 0, 0))
    b = make_sequence_artifact_flat(tmp_path, frames=1, size=(10, 10), color=(0, 0, 200))
    result = node_class_by_kind("sequence_add").execute(
        [a, b], {"resample": "Lanczos", "strategy": "填充"}, backend.for_node("add")
    )
    with Image.open(result.frames[1]) as im:
        rgba = im.convert("RGBA")
        assert rgba.size == (20, 10)
        # cover：scale = max(20/10, 10/10) = 2 → 20x20 → 居中裁剪 20x10 → 全画面填满。
        assert rgba.getchannel("A").getextrema()[0] == 255  # 无透明像素
        assert rgba.getpixel((10, 5))[:3] == (0, 0, 200)


def test_concat_sequences_validates(tmp_path):
    """序列相加：未知策略/算法、空序列、缺输入均报清晰中文错误。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    a = make_sequence_artifact_flat(tmp_path, frames=1, size=(20, 10), color=(200, 0, 0))
    b = make_sequence_artifact_flat(tmp_path, frames=1, size=(10, 10), color=(0, 0, 200))
    node = node_class_by_kind("sequence_add")
    with pytest.raises(ValueError, match="未知缩放策略"):
        backend.concat_sequences(a, b, strategy="bogus")
    with pytest.raises(ValueError, match="未知缩放算法"):
        backend.concat_sequences(a, b, resample="bogus")
    empty = SequenceArtifact((), 1, 1, True, str(tmp_path))
    with pytest.raises(ValueError, match="序列A为空"):
        backend.concat_sequences(empty, b)
    with pytest.raises(ValueError, match="序列B为空"):
        backend.concat_sequences(a, empty)
    with pytest.raises(ValueError, match="序列A、序列B"):
        node.execute([a], {"resample": "Lanczos", "strategy": "适合"}, backend.for_node("x"))


# ---------------------------------------------------------------------------
# RGBA 通道分离
# ---------------------------------------------------------------------------


def test_channel_split_node_registered(qapp):
    """RGBA 通道分离：一般处理分类、单输入、红/绿/蓝/透明度四个输出、帧滑条预览。"""
    from anime_gif_node_studio.node_base import NodeCategory
    from anime_gif_node_studio.nodes import definition_by_kind, node_class_by_kind

    definition = definition_by_kind("channel_split")
    assert definition.title == "RGBA通道分离"
    assert definition.category is NodeCategory.PROCESS
    assert [p.name for p in definition.inputs] == ["序列图片"]
    assert [p.name for p in definition.outputs] == ["红通道", "绿通道", "蓝通道", "透明度通道"]
    node = node_class_by_kind("channel_split")()
    assert node.panel._scrub_frames is True


def test_channel_split_outputs_grayscale(tmp_path):
    """RGBA 通道分离执行：四通道均为灰度图（R==G==B、alpha=255），透明度通道灰度 = 原 alpha。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import MultiOutput
    from anime_gif_node_studio.media_info import describe_output
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    output = tmp_path / "src"
    output.mkdir()
    image = Image.new("RGBA", (4, 4), (100, 60, 220, 255))
    image.putpixel((0, 0), (10, 20, 30, 77))   # 半透明特殊像素
    image.putpixel((1, 0), (200, 100, 50, 0))  # 全透明特殊像素
    frames = []
    for i in range(2):
        target = output / f"frame_{i:06d}.png"
        image.save(target)
        frames.append(str(target))
    artifact = SequenceArtifact(tuple(frames), 4, 4, True, str(output))

    result = node_class_by_kind("channel_split").execute([artifact], {}, backend.for_node("split"))
    assert isinstance(result, MultiOutput)
    assert set(result.ports) == {"红通道", "绿通道", "蓝通道", "透明度通道"}
    red, green, blue, alpha = (result.ports[name] for name in ("红通道", "绿通道", "蓝通道", "透明度通道"))
    for channel in (red, green, blue, alpha):
        assert len(channel.frames) == 2
        assert channel.width == 4 and channel.height == 4
        assert channel.has_alpha is False  # 灰度图不透明
    with Image.open(red.frames[0]) as im:
        rgba = im.convert("RGBA")
        for xy in ((1, 1), (0, 0), (1, 0)):
            assert rgba.getpixel(xy)[0] == rgba.getpixel(xy)[1] == rgba.getpixel(xy)[2], xy
            assert rgba.getpixel(xy)[3] == 255, xy
        assert rgba.getpixel((1, 1))[0] == 100
        assert rgba.getpixel((0, 0))[0] == 10
        assert rgba.getpixel((1, 0))[0] == 200
    with Image.open(green.frames[0]) as im:
        assert im.convert("RGBA").getpixel((1, 1))[0] == 60
    with Image.open(blue.frames[0]) as im:
        assert im.convert("RGBA").getpixel((1, 1))[0] == 220
    with Image.open(alpha.frames[0]) as im:
        rgba = im.convert("RGBA")
        assert rgba.getpixel((1, 1))[0] == 255  # 不透明像素
        assert rgba.getpixel((0, 0))[0] == 77   # 半透明 → 77 灰
        assert rgba.getpixel((1, 0))[0] == 0    # 全透明 → 0 灰
    info = describe_output(result)
    assert info["红通道 帧数"] == 2 and info["透明度通道 帧数"] == 2


def test_channel_split_multioutput_plan_resolution(qapp):
    """RGBA 通道分离的多输出端口在真实执行计划中按端口名解析（红通道 → 灰度化）。

    输入帧红值 100 / 蓝值 200：灰度化(红通道) 的输出应为 100 灰。
    灰度化对 R==G==B 的灰度图取 L = 0.299R+0.587G+0.114B = R，因此输出即红值；
    若按错误的通道（如蓝）解析，输出会是 200。
    """
    from anime_gif_node_studio.settings_manager import SettingsManager
    from anime_gif_node_studio.ui import MainWindow

    window = MainWindow(
        workspace=tempfile.mkdtemp(prefix="agif_split_"),
        settings=SettingsManager(Path(tempfile.mkdtemp(prefix="agif_settings_")) / "settings.ini"),
    )
    try:
        seq_dir = tempfile.mkdtemp(prefix="agif_split_src_")
        for i in range(2):
            image = Image.new("RGBA", (4, 4), (100, 0, 200, 255))
            image.putpixel((0, 0), (100, 0, 200, 128))
            image.save(os.path.join(seq_dir, f"frame_{i:06d}.png"))

        input_node = window.create_node("image_sequence_input")
        window._params_changed(input_node, {"path": os.path.join(seq_dir, "frame_000000.png")})
        fmt = window.create_node("format")
        window._params_changed(fmt, {"scale_percent": 100})
        split = window.create_node("channel_split")
        gray = window.create_node("grayscale")
        input_node.outputs()["格式化清单"].connect_to(fmt.inputs()["格式化清单"])
        fmt.outputs()["序列图片"].connect_to(split.inputs()["序列图片"])
        split.outputs()["红通道"].connect_to(gray.inputs()["序列图片"])

        def run_and_wait(node):
            loop = QtCore.QEventLoop()
            QtCore.QTimer.singleShot(60000, loop.quit)
            window.worker.succeeded.connect(loop.quit)
            window.worker.failed.connect(loop.quit)
            window.run_to(node)
            loop.exec()
            window.worker.succeeded.disconnect(loop.quit)
            window.worker.failed.disconnect(loop.quit)
            assert not window.worker.busy, "运行未完成（疑似挂起）"

        run_and_wait(gray)
        assert isinstance(gray.output_data, SequenceArtifact)
        with Image.open(gray.output_data.frames[0]) as im:
            rgba = im.convert("RGBA")
            assert rgba.getpixel((1, 1))[:3] == (100, 100, 100)  # 红通道灰度
            assert rgba.getpixel((0, 0))[:3] == (100, 100, 100)  # 半透明像素 RGB 仍来自红通道

        # 上游 channel_split 已 clean：再次置脏灰度化并运行 → ("value", output_data, 端口名) 路径。
        window._params_changed(gray, {})
        run_and_wait(gray)
        with Image.open(gray.output_data.frames[0]) as im:
            assert im.convert("RGBA").getpixel((1, 1))[:3] == (100, 100, 100)

        # 多输出节点自身预览取首个通道（红通道）；元数据按端口名逐通道摘要。
        assert window.preview_path_for_node(split) is not None
        assert "红通道 帧数" in split.output_metadata
    finally:
        window._release_previews(window.graph.all_nodes())
        window.worker.shutdown()


# ---------------------------------------------------------------------------
# 图片1:1分辨率查看 → 可滑条查看序列
# ---------------------------------------------------------------------------


def test_resolution_view_scrubs_sequence(qapp, tmp_path):
    """图片1:1分辨率查看：面板带帧滑条 + 1:1；序列输入返回全部帧供滑条逐帧查看。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import AnalysisResult
    from anime_gif_node_studio.nodes import node_class_by_kind

    node_class = node_class_by_kind("res1to1_view")
    node = node_class()
    assert node.panel._scrub_frames is True
    assert node.panel._preview_1to1 is True
    assert node.panel.frame_slider.isEnabled() is False  # 尚无输出时禁用

    backend = MediaBackend(tmp_path / "workspace")
    artifact = make_sequence_artifact_flat(tmp_path, frames=3, size=(12, 8), color=(50, 100, 150))
    result = node_class.execute([artifact], {}, backend.for_node("rv"))
    assert isinstance(result, AnalysisResult)
    assert result.path == artifact.frames[0]
    assert tuple(result.frames) == tuple(artifact.frames)  # 全部帧可滑条查看
    assert result.metadata["分辨率"] == "12 × 8"


def test_resolution_view_scrubs_static_sequence_manifest(qapp, tmp_path):
    """图片1:1分辨率查看：未被修改的静态序列清单（输入节点直连）滑条逐张查看源帧；
    已被裁剪/截取/缩放修改的清单回退为首帧预览（避免滑条与预览不一致）。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import AnalysisResult, CropSpec
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    source_dir = tmp_path / "seq"
    source_dir.mkdir()
    for i in range(3):
        Image.new("RGB", (16, 8), (i * 50, 0, 0)).save(source_dir / f"frame_{i:06d}.png")
    manifest = node_class_by_kind("image_sequence_input").execute(
        [], {"path": str(source_dir / "frame_000000.png")}, backend.for_node("in")
    )
    result = node_class_by_kind("res1to1_view").execute([manifest], {}, backend.for_node("rv"))
    assert isinstance(result, AnalysisResult)
    assert tuple(result.frames) == tuple(manifest.sources)
    assert result.metadata["分辨率"] == "16 × 8"

    # 被裁剪修改的清单：无滑条（frames 为空），只显示预览首帧。
    modified = node_class_by_kind("crop").execute(
        [manifest], {"left": 0, "top": 0, "right": 50, "bottom": 100}, backend.for_node("crop")
    )
    assert modified.crop == CropSpec(0.0, 0.0, 0.5, 1.0)
    result2 = node_class_by_kind("res1to1_view").execute([modified], {}, backend.for_node("rv2"))
    assert tuple(result2.frames) == ()
    assert Path(result2.path).is_file()


def test_resolution_view_gif_manifest_keeps_animation(qapp, tmp_path):
    """图片1:1分辨率查看：GIF 清单仍返回源 GIF（QMovie 播放动画），无滑条。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import AnalysisResult
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    gif = make_test_gif(tmp_path / "anim.gif", frames=3)
    manifest = node_class_by_kind("gif_input").execute([], {"path": str(gif)}, backend.for_node("in"))
    result = node_class_by_kind("res1to1_view").execute([manifest], {}, backend.for_node("rv"))
    assert isinstance(result, AnalysisResult)
    assert Path(result.path).resolve() == Path(gif).resolve()
    assert tuple(result.frames) == ()
