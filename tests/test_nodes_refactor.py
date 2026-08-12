"""Regression smoke tests for the TestModule-style constructor-injection refactor.

Covers: catalog derivation (memoized instantiation), kind lookups, NodeGraphQt
registration/construction, node naming, ports/params, serialization identity,
and the MainWindow node-library path. Runs offscreen.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from NodeGraphQt import NodeGraph
from PIL import Image
from PySide6 import QtCore, QtWidgets

from anime_gif_node_studio.node_base import StudioNode
from anime_gif_node_studio.nodes import (
    NODE_CLASSES,
    definition_by_kind,
    node_class_by_kind,
    node_definitions,
)


@pytest.fixture(scope="session", autouse=True)
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    return app


def test_catalog_and_kind_lookups():
    definitions = node_definitions()
    assert len(definitions) == len(NODE_CLASSES) == 30
    kinds = [d.kind for d in definitions]
    assert len(set(kinds)) == len(kinds)
    for node_class, definition in zip(NODE_CLASSES, definitions):
        assert definition.title == node_class.NODE_NAME
        assert node_class_by_kind(definition.kind) is node_class
        assert definition_by_kind(definition.kind) is definition
    with pytest.raises(KeyError):
        node_class_by_kind("does_not_exist")


def test_register_and_create_all_nodes():
    graph = NodeGraph()
    graph.register_nodes(NODE_CLASSES)
    for node_class, definition in zip(NODE_CLASSES, node_definitions()):
        node = graph.create_node(f"{node_class.__identifier__}.{node_class.__name__}")
        assert isinstance(node, StudioNode)
        assert node.definition.kind == definition.kind
        assert node.help == node_class().help
        assert node.NODE_NAME == definition.title
        assert {p.name() for p in node.input_ports()} == {p.name for p in definition.inputs}
        assert {p.name() for p in node.output_ports()} == {p.name for p in definition.outputs}
        for param in definition.params:
            assert param.name in node.params
        assert node.type_ == f"{node_class.__identifier__}.{node_class.__name__}"


def make_test_window():
    """构造隔离的 MainWindow：工作区与设置文件都落在临时目录，不污染项目根。"""
    from pathlib import Path

    from anime_gif_node_studio.settings_manager import SettingsManager
    from anime_gif_node_studio.ui import MainWindow

    return MainWindow(
        workspace=tempfile.mkdtemp(prefix="agif_test_"),
        settings=SettingsManager(Path(tempfile.mkdtemp(prefix="agif_settings_")) / "settings.ini"),
    )


def test_preset_round_trip_preserves_identity():
    from anime_gif_node_studio.ui import MainWindow

    window = make_test_window()
    try:
        created = [window.create_node(d.kind) for d in node_definitions()]
        assert len(window.graph.all_nodes()) == len(NODE_CLASSES)

        path = tempfile.mktemp(suffix=".json")
        window.graph.save_session(path)
        graph2 = NodeGraph()
        graph2.register_nodes(NODE_CLASSES)
        graph2.load_session(path)
        os.remove(path)

        loaded = {n.NODE_NAME: n for n in graph2.all_nodes()}
        assert len(loaded) == len(created)
        for original in created:
            restored = loaded[original.NODE_NAME]
            assert restored.type_ == original.type_
            assert restored.definition.kind == original.definition.kind
            for name, value in original.params.items():
                assert restored.get_property(name) == value
    finally:
        window.worker.shutdown()


def test_save_session_clean_strips_ui_only_fields():
    """存档剥离纯 UI 字段（节点/边框/文本颜色、宽高），且加载后功能数据完整。

    剥离后文件里不得再出现这些键；load_session 对缺失属性使用模型默认值，
    节点参数/连线/位置完整恢复（与旧存档双向兼容）。
    """
    import json

    from anime_gif_node_studio.ui import MainWindow, save_session_clean

    window = make_test_window()
    try:
        a = window.create_node("image_sequence_input")
        b = window.create_node("format")
        window._params_changed(b, {"scale_percent": 66})
        a.outputs()["格式化清单"].connect_to(b.inputs()["格式化清单"])

        path = tempfile.mktemp(suffix=".json")
        save_session_clean(window.graph, path)
        try:
            with open(path, encoding="utf-8") as file_in:
                data = json.load(file_in)
            assert set(data.keys()) == {"graph", "nodes", "connections"}
            assert data["connections"], "连线必须保留"
            for node_id, node_data in data["nodes"].items():
                for key in ("color", "border_color", "text_color", "width", "height"):
                    assert key not in node_data, f"存档不应包含 {key}（{node_id}）"
                assert "type_" in node_data
                assert "pos" in node_data
                assert "custom" in node_data  # 节点参数保留

            # 剥离后的存档可被 NodeGraphQt 正常加载，参数与连线完整。
            graph2 = NodeGraph()
            graph2.register_nodes(NODE_CLASSES)
            graph2.load_session(path)
            loaded = {n.NODE_NAME: n for n in graph2.all_nodes()}
            fmt = loaded["格式化"]
            assert fmt.get_property("scale_percent") == 66
            in_port = fmt.inputs()["格式化清单"]
            assert in_port.connected_ports(), "连线在加载后应保留"
        finally:
            os.remove(path)
    finally:
        window.worker.shutdown()


def test_mainwindow_node_library_buttons(qapp):
    from anime_gif_node_studio.ui import MainWindow

    window = make_test_window()
    try:
        buttons = [
            button
            for group in window.node_category_groups.values()
            for button in group.findChildren(QtWidgets.QPushButton)
        ]
        # 每个具体节点类一个按钮 + 「背景」分组的背景框按钮（非 StudioNode）。
        assert len(buttons) == len(NODE_CLASSES) + 1
        window.help.show_node(window.create_node("video_input"))
        assert window.help.text.text() == window.graph.all_nodes()[-1].help
    finally:
        window.worker.shutdown()


def test_title_does_not_inflate_node_width():
    from anime_gif_node_studio.node_base import StudioNodeItem

    graph = NodeGraph()
    graph.register_nodes(NODE_CLASSES)
    short = graph.create_node("anime_gif.VideoInputNode")          # 视频输入
    long = graph.create_node("anime_gif.ImageSequenceInputNode")   # 静态图片序列输入
    # 两个节点 widget 宽度相同，标题不同 → 修复后宽度应相同（由内容决定）。
    assert short.view.width == pytest.approx(long.view.width, rel=0.02)
    # 节点使用自定义图形项。
    assert isinstance(short.view, StudioNodeItem)
    # 标题比内容更宽时仍应撑大节点并完整显示，而不是被裁剪。
    # 长标题用 ASCII：offscreen 字体库无中文字体，qtawesome 注册应用字体后中文
    # 度量坍缩为 0（环境问题，真实 Windows 有中文字体不受影响）；宽度公式本身
    # 与字形无关，ASCII 长标题即可验证「标题比内容更宽才撑大节点」。
    very_long = graph.create_node("anime_gif.VideoInputNode")
    very_long.set_name("V" * 40)
    very_long.view.draw_node()
    text_w = very_long.view._text_item.boundingRect().width()
    assert very_long.view.width > short.view.width
    assert very_long.view.width >= text_w


def test_widgets_always_centered_horizontally():
    graph = NodeGraph()
    graph.register_nodes(NODE_CLASSES)
    for kind in ("anime_gif.VideoInputNode", "anime_gif.GifExportNode", "anime_gif.TimeTrimNode"):
        node = graph.create_node(kind)
        view = node.view
        widgets = [w for w in view._widgets.values() if w.isVisible()]
        assert widgets
        widget = widgets[0]
        widget_center = widget.pos().x() + widget.boundingRect().width() / 2
        node_center = view.boundingRect().center().x()
        assert widget_center == pytest.approx(node_center, abs=0.5), kind


def test_input_manifest_carries_first_frame_preview(tmp_path):
    from PIL import Image

    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    seq_dir = tmp_path / "seq"
    seq_dir.mkdir()
    for i in range(3):
        Image.new("RGB", (40, 20), (255 - i * 50, 0, 0)).save(seq_dir / f"frame_{i:06d}.png")
    backend = MediaBackend(tmp_path / "workspace")

    input_node = node_class_by_kind("image_sequence_input")
    manifest = input_node.execute([], {"path": str(seq_dir / "frame_000000.png")}, backend.for_node("input"))
    assert manifest.preview == manifest.sources[0]  # 静态序列首帧即首源文件


def test_crop_node_uses_and_updates_preview(tmp_path):
    from PIL import Image

    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    source = tmp_path / "frame_000000.png"
    Image.new("RGB", (40, 20), (120, 30, 30)).save(source)
    backend = MediaBackend(tmp_path / "workspace")

    input_node = node_class_by_kind("image_sequence_input")
    manifest = input_node.execute([], {"path": str(source)}, backend.for_node("input"))
    crop_node = node_class_by_kind("crop")
    cropped = crop_node.execute(
        [manifest],
        {"left": 0, "top": 0, "right": 50, "bottom": 100},
        backend.for_node("crop"),
    )
    assert cropped.preview != manifest.preview
    assert cropped.crop.right == pytest.approx(0.5)
    with Image.open(cropped.preview) as image:
        assert image.size == (20, 20)  # 40x20 右半裁剪


def test_time_trim_rejects_non_video():
    from anime_gif_node_studio.domain import MediaKind, MediaManifest
    from anime_gif_node_studio.nodes import node_class_by_kind

    manifest = MediaManifest(MediaKind.STATIC_SEQUENCE, ("frame.png",))
    with pytest.raises(ValueError):
        node_class_by_kind("time_trim").execute([manifest], {"start": 0.0, "duration": 1.0}, None)


def make_test_gif(path, frames=5):
    """生成 N 帧的小 GIF 用于帧位截取测试。"""
    from PIL import Image

    images = [Image.new("RGB", (8, 8), (i * 40, 0, 0)) for i in range(frames)]
    images[0].save(path, save_all=True, append_images=images[1:], duration=100, loop=0)
    return path


def make_test_gif_varying(path, durations=(40, 120, 80, 40, 200)):
    """生成帧时间不恒定（含重复值）的小 GIF，用于元数据列举测试。"""
    from PIL import Image

    images = [Image.new("RGB", (8, 8), (i * 40, 0, 0)) for i in range(len(durations))]
    images[0].save(path, save_all=True, append_images=images[1:], duration=list(durations), loop=0)
    return path


def make_test_video(path, duration_s=2.0, fps=10):
    """生成指定时长/帧率的小视频用于时间截取测试。"""
    import av
    from PIL import Image

    with av.open(str(path), "w") as container:
        stream = container.add_stream("mpeg4", rate=fps)
        stream.width, stream.height = 64, 48
        stream.pix_fmt = "yuv420p"
        for i in range(int(duration_s * fps)):
            frame = av.VideoFrame.from_image(Image.new("RGB", (64, 48), (i * 10 % 255, 0, 0)))
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    return path


def test_frame_trim_sets_range_mode(tmp_path):
    from anime_gif_node_studio.domain import MediaKind, MediaManifest
    from anime_gif_node_studio.nodes import node_class_by_kind

    gif = make_test_gif(tmp_path / "anim.gif", frames=5)
    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(gif),))
    result = node_class_by_kind("frame_trim").execute([manifest], {"start": 40, "duration": 3}, None)
    assert result.range_mode == "frame"
    assert result.start == 2   # 40% × 5 帧 = 2
    assert result.end == 5     # 起点 2 + 持续 3 帧 = 5


def test_format_node_has_scale_and_scrubber(qapp):
    from anime_gif_node_studio.nodes import definition_by_kind, node_class_by_kind

    definition = definition_by_kind("format")
    param_names = [p.name for p in definition.params]
    # 采样帧率已移除并独立为「抽帧」节点，格式化只保留分辨率。
    assert "sample_fps" not in param_names
    assert "scale_percent" in param_names
    node = node_class_by_kind("format")()
    assert node.panel._scrub_frames is True
    assert hasattr(node.panel, "frame_slider")
    assert node.panel.frame_slider.isEnabled() is False  # 尚无序列输出时禁用


def test_sampling_node_has_scrubber(qapp):
    """抽帧节点：预览改为帧滑条（与格式化/序列往复/仿色一致）。"""
    from anime_gif_node_studio.nodes import definition_by_kind, node_class_by_kind

    definition = definition_by_kind("sampling")
    assert [p.name for p in definition.params] == ["input_fps", "output_fps"]
    node = node_class_by_kind("sampling")()
    assert node.panel._scrub_frames is True
    assert hasattr(node.panel, "frame_slider")
    assert node.panel.frame_slider.isEnabled() is False  # 尚无序列输出时禁用


def test_sequence_artifact_has_no_fps_field(tmp_path):
    """序列图片产物不再携带帧率/帧速信息（用户需求）。

    需要帧率工作的节点（GIF 合成、抽帧）均由用户把帧速作为参数输入；
    输出元数据（describe_output）同样不含「帧率」。
    """
    from dataclasses import fields

    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import MediaKind, MediaManifest, SequenceArtifact
    from anime_gif_node_studio.media_info import describe_output
    from anime_gif_node_studio.nodes import node_class_by_kind

    assert "fps" not in {field.name for field in fields(SequenceArtifact)}

    # 格式化静态序列 → 产物无 fps 属性。
    source_dir = tmp_path / "seq"
    source_dir.mkdir(exist_ok=True)
    Image.new("RGB", (8, 8), (10, 20, 30)).save(source_dir / "frame_000000.png")
    backend = MediaBackend(tmp_path / "workspace")
    manifest = MediaManifest(MediaKind.STATIC_SEQUENCE, (str(source_dir / "frame_000000.png"),))
    artifact = node_class_by_kind("format").execute(
        [manifest], {"scale_percent": 100}, backend.for_node("fmt")
    )
    assert not hasattr(artifact, "fps")
    info = describe_output(artifact)
    assert "帧率" not in info
    assert "帧数" in info and "尺寸" in info


def test_chained_crops_compose_in_manifest(tmp_path):
    from PIL import Image

    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import CropSpec
    from anime_gif_node_studio.nodes import node_class_by_kind

    source = tmp_path / "frame_000000.png"
    Image.new("RGB", (40, 20), (120, 30, 30)).save(source)
    backend = MediaBackend(tmp_path / "workspace")

    m_in = node_class_by_kind("image_sequence_input").execute(
        [], {"path": str(source)}, backend.for_node("in")
    )
    crop = node_class_by_kind("crop")
    m_c1 = crop.execute([m_in], {"left": 0, "top": 0, "right": 50, "bottom": 100}, backend.for_node("c1"))
    m_c2 = crop.execute([m_c1], {"left": 0, "top": 0, "right": 50, "bottom": 100}, backend.for_node("c2"))
    # 等效规格 = 两次右半裁剪 → right = 0.25，预览与解码规格一致。
    assert m_c2.crop == CropSpec(0.0, 0.0, 0.25, 1.0)
    with Image.open(m_c2.preview) as img:
        assert img.size == (10, 20)
    artifact = node_class_by_kind("format").execute(
        [m_c2], {"scale_percent": 100}, backend.for_node("fmt")
    )
    assert artifact.width == 10 and artifact.height == 20


def test_same_mode_trims_compose(tmp_path):
    """同模式截取链式叠加：后级基于前级结果进一步截取（串行合成，非取交集）。"""
    from anime_gif_node_studio.domain import MediaKind, MediaManifest
    from anime_gif_node_studio.nodes import node_class_by_kind

    video = make_test_video(tmp_path / "clip.mp4")  # 2 秒 @ 10fps
    time_trim = node_class_by_kind("time_trim")
    v = MediaManifest(MediaKind.VIDEO, (str(video),))
    t1 = time_trim.execute([v], {"start": 25, "duration": 1.5}, None)
    assert t1.range_mode == "time"
    assert t1.start == pytest.approx(0.5) and t1.end == pytest.approx(2.0)
    # 后级基于前级结果：起点 50% 相对 [0.5,2.0] 窗口（长度 1.5s）→ 0.5+0.75=1.25；
    # 持续 1.0s 本应到 2.25，但后级最多只能处理前级交给它的窗口 → 终点钳制到 2.0。
    t2 = time_trim.execute([t1], {"start": 50, "duration": 1.0}, None)
    assert t2.start == pytest.approx(1.25) and t2.end == pytest.approx(2.0)
    # 起点 0% + 持续 1.5s → 完整重取 [0.5, 2.0]
    t3 = time_trim.execute([t1], {"start": 0, "duration": 1.5}, None)
    assert t3.start == pytest.approx(0.5) and t3.end == pytest.approx(2.0)

    gif = make_test_gif(tmp_path / "anim.gif", frames=5)
    frame_trim = node_class_by_kind("frame_trim")
    anim = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(gif),))
    f1 = frame_trim.execute([anim], {"start": 20, "duration": 4}, None)
    assert f1.range_mode == "frame"
    assert f1.start == 1 and f1.end == 5
    # 后级基于前级结果：起点 40% 相对 [1,5)（长度 4 帧）→ 1+round(1.6)=3，持续 2 帧
    f2 = frame_trim.execute([f1], {"start": 40, "duration": 2}, None)
    assert f2.start == 3 and f2.end == 5
    # 起点 0% + 持续 3 帧 → [1, 4)
    f3 = frame_trim.execute([f1], {"start": 0, "duration": 3}, None)
    assert f3.start == 1 and f3.end == 4


def test_cross_mode_trims_compose_on_video(tmp_path):
    """跨模式截取串行叠加：时间截取后接帧位截取，帧位截取基于时间窗结果进一步截取。

    视频输入 → 时间截取 [0.5s, 2.0s]（10fps 下含帧 5..19）→ 帧位截取 40%+2 帧
    → 帧窗口起点 = 5 + round(0.4×15) = 11 → 绝对帧窗 [11, 13)，格式化产物恰 2 帧。
    """
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import MediaKind, MediaManifest
    from anime_gif_node_studio.nodes import node_class_by_kind

    video = make_test_video(tmp_path / "clip.mp4")  # 2 秒 @ 10fps = 20 帧
    time_trim = node_class_by_kind("time_trim")
    frame_trim = node_class_by_kind("frame_trim")
    backend = MediaBackend(tmp_path / "workspace")
    v = MediaManifest(MediaKind.VIDEO, (str(video),))
    t1 = time_trim.execute([v], {"start": 25, "duration": 1.5}, backend.for_node("t1"))
    assert (t1.range_mode, t1.start, t1.end) == ("time", pytest.approx(0.5), pytest.approx(2.0))
    # 帧位截取 40%+2 帧：相对时间窗 [0.5,2.0]（帧 5..19，15 帧）→ 起点帧 11，持续 2 帧。
    f1 = frame_trim.execute([t1], {"start": 40, "duration": 2}, backend.for_node("f1"))
    assert f1.range_mode == "frame"
    assert f1.start == 11 and f1.end == 13
    artifact = node_class_by_kind("format").execute(
        [f1], {"scale_percent": 100}, backend.for_node("fmt")
    )
    # 帧 11、12 恰好同时落在时间窗与帧窗内 → 2 帧。
    assert len(artifact.frames) == 2


def test_cross_mode_trims_reverse_order_composes(tmp_path):
    """跨模式截取反向串行：帧位截取后接时间截取，时间截取基于帧窗结果进一步截取。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import MediaKind, MediaManifest
    from anime_gif_node_studio.nodes import node_class_by_kind

    video = make_test_video(tmp_path / "clip.mp4")  # 2 秒 @ 10fps = 20 帧
    time_trim = node_class_by_kind("time_trim")
    frame_trim = node_class_by_kind("frame_trim")
    backend = MediaBackend(tmp_path / "workspace")
    v = MediaManifest(MediaKind.VIDEO, (str(video),))
    f1 = frame_trim.execute([v], {"start": 40, "duration": 2}, backend.for_node("f1"))
    assert (f1.range_mode, f1.start, f1.end) == ("frame", 8, 10)
    # 时间截取 50%+0.15s：相对帧窗 [8,10)（0.8s–1.0s，长 0.2s）→ 0.8+0.1=0.9s；
    # 持续 0.15s 本应到 1.05s，但后级最多只能处理前级交给它的窗口 → 终点钳制到 1.0s。
    t1 = time_trim.execute([f1], {"start": 50, "duration": 0.15}, backend.for_node("t1"))
    assert t1.range_mode == "time"
    assert t1.start == pytest.approx(0.9) and t1.end == pytest.approx(1.0)
    artifact = node_class_by_kind("format").execute(
        [t1], {"scale_percent": 100}, backend.for_node("fmt")
    )
    assert len(artifact.frames) >= 1


def test_trim_chain_uses_relative_percent(tmp_path):
    """串行合成的百分比相对**前级窗口**，而非整段源（与 CropSpec.compose 同语义）。

    注意：PIL 保存 GIF 时可能合并/丢弃帧（实测 10 帧 append 只写出 8 个图像描述符），
    因此本测试用 ``source_frame_count`` 实测帧数推导期望值，不假设文件帧数。
    """
    from anime_gif_node_studio.domain import MediaKind, MediaManifest
    from anime_gif_node_studio.media_info import source_frame_count
    from anime_gif_node_studio.nodes import node_class_by_kind

    gif = make_test_gif(tmp_path / "anim.gif", frames=10)
    frame_trim = node_class_by_kind("frame_trim")
    anim = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(gif),))
    total = source_frame_count(anim)
    assert total and total >= 3
    f1 = frame_trim.execute([anim], {"start": 50, "duration": 5}, None)
    assert f1.start == round(0.5 * total) and f1.end == f1.start + 5
    # 起点 0% 相对 [f1.start, f1.end) → 帧 f1.start 起（若相对整段源则应为 0）。
    f2 = frame_trim.execute([f1], {"start": 0, "duration": 2}, None)
    assert (f2.range_mode, f2.start, f2.end) == ("frame", f1.start, f1.start + 2)
    assert f2.start >= 1  # 相对窗口起点 ≠ 0，证明百分比不是相对整段源


def test_frame_trim_chain_clamped_to_upstream_window(tmp_path):
    """串行截取：后级最多只能处理前级交给它的窗口（终点钳制到上游窗口）。

    用户场景：帧位截取1（50%、持续30帧）→ 帧位截取2（0%、持续50帧）→ 格式化，
    结果为前级的 30 帧而非按源坐标系外扩的 50 帧。
    """
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import MediaKind, MediaManifest
    from anime_gif_node_studio.nodes import node_class_by_kind

    source_dir = tmp_path / "seq"
    source_dir.mkdir(exist_ok=True)
    for index in range(100):
        Image.new("RGB", (8, 8), (index % 255, 0, 0)).save(source_dir / f"frame_{index:06d}.png")
    backend = MediaBackend(tmp_path / "workspace")
    manifest = MediaManifest(MediaKind.STATIC_SEQUENCE, tuple(str(p) for p in sorted(source_dir.glob("*.png"))))
    assert len(manifest.sources) == 100

    frame_trim = node_class_by_kind("frame_trim")
    f1 = frame_trim.execute([manifest], {"start": 50, "duration": 30}, backend.for_node("t1"))
    assert (f1.range_mode, f1.start, f1.end) == ("frame", 50, 80)  # 50% → [50,80)
    # 0% + 持续 50 帧：起点 = 前级窗口起点 50，终点 100 超出前级窗口 → 钳制到 80。
    f2 = frame_trim.execute([f1], {"start": 0, "duration": 50}, backend.for_node("t2"))
    assert (f2.range_mode, f2.start, f2.end) == ("frame", 50, 80)
    artifact = node_class_by_kind("format").execute(
        [f2], {"scale_percent": 100}, backend.for_node("fmt")
    )
    assert len(artifact.frames) == 30  # 而非 50


def make_sequence_artifact(tmp_path, frames: int):
    """构造 N 帧的 RGBA PNG SequenceArtifact（帧内容颜色随帧号变化，可校验抽帧取帧）。"""
    from anime_gif_node_studio.domain import SequenceArtifact

    output = tmp_path / "src_seq"
    output.mkdir(exist_ok=True)
    paths = []
    for index in range(frames):
        target = output / f"frame_{index:06d}.png"
        Image.new("RGBA", (8, 8), (index * 20 % 256, 0, 0, 255)).save(target)
        paths.append(str(target))
    return SequenceArtifact(tuple(paths), 8, 8, True, str(output))


def test_sampling_node_decimates_exact_ratio(tmp_path):
    """抽帧：定义帧速 30 → 输出帧速 10，间隔 3，恰好保留每 3 帧。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    artifact = make_sequence_artifact(tmp_path, frames=30)
    result = node_class_by_kind("sampling").execute(
        [artifact], {"input_fps": 30, "output_fps": 10}, backend.for_node("sampling")
    )
    assert len(result.frames) == 10
    # 输出第 k 帧 = 源第 k*3 帧（内容逐帧不同，字节一致即可证）。
    for k in range(10):
        assert Path(result.frames[k]).read_bytes() == Path(artifact.frames[k * 3]).read_bytes()


def test_sampling_node_fractional_ratio(tmp_path):
    """抽帧：定义帧速 30 → 输出帧速 12，间隔 2.5（目标帧驱动取源 0,2,5,8,…）。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    artifact = make_sequence_artifact(tmp_path, frames=20)
    result = node_class_by_kind("sampling").execute(
        [artifact], {"input_fps": 30, "output_fps": 12}, backend.for_node("sampling")
    )
    assert len(result.frames) == 8  # round(20 × 12/30)
    expected = [round(k * 30 / 12) for k in range(8)]
    for k, source_index in enumerate(expected):
        assert Path(result.frames[k]).read_bytes() == Path(artifact.frames[source_index]).read_bytes()


def test_sampling_node_keeps_all_when_output_ge_input(tmp_path):
    """抽帧：输出帧速 ≥ 定义帧速时不抽帧，保留全部帧。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    artifact = make_sequence_artifact(tmp_path, frames=10)
    result = node_class_by_kind("sampling").execute(
        [artifact], {"input_fps": 12, "output_fps": 24}, backend.for_node("sampling")
    )
    assert len(result.frames) == 10
    for k in range(10):
        assert Path(result.frames[k]).read_bytes() == Path(artifact.frames[k]).read_bytes()


def test_sampling_node_rejects_nonpositive_fps(tmp_path):
    """抽帧：定义/输出帧速非正时抛出清晰错误。"""
    from anime_gif_node_studio.backend import MediaBackend

    backend = MediaBackend(tmp_path / "workspace")
    artifact = make_sequence_artifact(tmp_path, frames=5)
    with pytest.raises(ValueError, match="正整数"):
        backend.sample_frames(artifact, in_fps=0, out_fps=12)
    with pytest.raises(ValueError, match="正整数"):
        backend.sample_frames(artifact, in_fps=30, out_fps=0)


def test_format_gif_frames_keep_alpha(tmp_path):
    """格式化节点解包 GIF：帧不得被 alpha_channel=True 清零成透明图。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import MediaKind, MediaManifest

    gif = make_test_gif(tmp_path / "anim.gif", frames=3)
    backend = MediaBackend(tmp_path / "workspace")
    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(gif),))
    artifact = backend.format_manifest(manifest)
    assert len(artifact.frames) == 3
    for fp in artifact.frames:
        with Image.open(fp) as im:
            rgba = im.convert("RGBA")
            assert rgba.getpixel((0, 0))[3] == 255, fp


def test_gif_probe_fast_matches_pil(tmp_path):
    """快速 GIF 探测（不解码像素）与 PIL 逐帧迭代结果一致。"""
    from anime_gif_node_studio.media_info import _gif_parse, probe_gif

    gif = make_test_gif(tmp_path / "anim.gif", frames=5)  # 每帧 100ms
    parsed = _gif_parse(gif)
    assert parsed is not None
    assert parsed["frame_count"] == 5
    assert parsed["durations_ms"] == [100, 100, 100, 100, 100]
    info = probe_gif(gif)
    assert info["帧数"] == 5
    assert info["总时长"] == "500 ms"
    assert info["帧时间"] == "100 ms"
    # 与 PIL 路径一致（PIL 迭代会解码全部帧，这里仅作一致性校验）
    from PIL import Image, ImageSequence

    with Image.open(gif) as image:
        pil_frames = sum(1 for _ in ImageSequence.Iterator(image))
    assert pil_frames == parsed["frame_count"]


def test_frame_trim_materializes_start_frame_preview(tmp_path):
    """帧位截取运行后，预览框应显示截取起点帧（未格式化也可用）。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import MediaKind, MediaManifest
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    gif = make_test_gif(tmp_path / "anim.gif", frames=5)  # 每帧亮度 = 帧号*40
    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(gif),))
    input_node = node_class_by_kind("gif_input")
    m_in = input_node.execute([], {"path": str(gif)}, backend.for_node("in"))

    frame_trim = node_class_by_kind("frame_trim")
    result = frame_trim.execute([m_in], {"start": 40, "duration": 3}, backend.for_node("trim"))
    assert result.range_mode == "frame"
    assert result.start == 2 and result.end == 5
    assert result.preview and Path(result.preview).is_file()
    with Image.open(result.preview) as im:
        assert im.size == (8, 8)
        assert im.convert("RGB").getpixel((0, 0))[0] == 80  # 第 2 帧


def test_time_trim_materializes_start_frame_preview(tmp_path):
    """时间截取运行后，预览框应显示截取起点帧。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import MediaKind, MediaManifest
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    video = make_test_video(tmp_path / "clip.mp4", duration_s=2.0, fps=10)
    manifest = MediaManifest(MediaKind.VIDEO, (str(video),))
    time_trim = node_class_by_kind("time_trim")
    result = time_trim.execute([manifest], {"start": 50, "duration": 1.0}, backend.for_node("trim"))
    assert result.start == pytest.approx(1.0) and result.end == pytest.approx(2.0)
    assert result.preview and Path(result.preview).is_file()
    with Image.open(result.preview) as im:
        assert im.size == (64, 48)


def test_rerun_clears_previous_cache(qapp):
    """节点由脏状态重新运行成功后，应删除上一次运行留下的缓存。"""
    from anime_gif_node_studio.ui import MainWindow

    window = make_test_window()
    try:
        gif = make_test_gif(tempfile.mktemp(suffix=".gif"), frames=2)
        node = window.create_node("gif_input")
        # 必须走 _params_changed 才能把值写进 node.params（panel.set_values 只改 UI 控件）。
        window._params_changed(node, {"path": gif})

        def run_and_wait():
            loop = QtCore.QEventLoop()
            # 超时保护：运行必须完成，否则视为失败而不是无限挂起。
            QtCore.QTimer.singleShot(30000, loop.quit)
            window.worker.succeeded.connect(loop.quit)
            window.worker.failed.connect(loop.quit)
            window.run_to(node, clear_preview=True)
            loop.exec()
            window.worker.succeeded.disconnect(loop.quit)
            window.worker.failed.disconnect(loop.quit)
            assert not window.worker.busy, "节点运行未完成（疑似挂起）"

        run_and_wait()
        workspace = window.backend.for_node(node.id).workspace
        first = sorted(p.name for p in workspace.iterdir())
        assert len(first) == 1  # 首帧预览 job 目录

        # 重新置脏并再次运行
        window._params_changed(node, {"path": gif})
        run_and_wait()
        second = sorted(p.name for p in workspace.iterdir())
        assert len(second) == 1  # 旧缓存已删除，仅剩本次运行产物
        assert second != first
    finally:
        window._release_previews(window.graph.all_nodes())
        window.worker.shutdown()


def test_gif_export_full_chain(tmp_path):
    """gif输入 → 格式化 → gif合成 全链路导出（防 ctypes/监视器类回归）。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import MediaKind, MediaManifest
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    gif = make_test_gif(tmp_path / "anim.gif", frames=3)
    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(gif),))

    gif_input = node_class_by_kind("gif_input")
    m_in = gif_input.execute([], {"path": str(gif)}, backend.for_node("in"))

    fmt = node_class_by_kind("format")
    artifact = fmt.execute([m_in], {"scale_percent": 100}, backend.for_node("fmt"))
    assert len(artifact.frames) == 3

    gif_export = node_class_by_kind("gif_export")
    result = gif_export.execute(
        [artifact],
        {"fps": 12.0, "size_percent": 100, "optimize_layers": True, "optimize_transparency": True},
        backend.for_node("gexp"),
    )
    # 执行结果 = 节点工作区固定缓存 preview.gif。
    assert Path(result).is_file() and result.name == "preview.gif" and result.stat().st_size > 0
    from anime_gif_node_studio.media_info import probe_gif

    assert probe_gif(result)["帧数"] == 3


def test_gif_probe_palette_and_varying_frame_times(tmp_path):
    """GIF 元数据：颜色板颜色数量 + 帧时间不恒定时从小到大列举（去重）。"""
    from PIL import Image

    from anime_gif_node_studio.media_info import _gif_parse, probe_gif

    vary = make_test_gif_varying(tmp_path / "vary.gif", durations=(40, 120, 80, 40, 200))
    parsed = _gif_parse(vary)
    assert parsed["frame_count"] == 5
    assert parsed["durations_ms"] == [40, 120, 80, 40, 200]
    assert parsed["palette_size"] == 4  # PIL 全黑占位全局表 4 项（退化，probe 会回退局部表并集）
    info = probe_gif(vary)
    assert info["帧时间是否恒定"] == "否"
    assert info["帧时间"] == "40 ms、80 ms、120 ms、200 ms"  # 去重、从小到大
    assert info["颜色板颜色数"] == "5 色"  # 退化全局表回退局部表并集（5 种颜色）

    # 帧时间恒定时仍为单值。
    const = make_test_gif(tmp_path / "const.gif", frames=3)
    info_const = probe_gif(const)
    assert info_const["帧时间是否恒定"] == "是"
    assert info_const["帧时间"] == "100 ms"

    # 渐变图（数千种颜色）→ 256 项全局颜色表。
    gradient = Image.new("RGB", (64, 64))
    px = gradient.load()
    for y in range(64):
        for x in range(64):
            px[x, y] = (x * 4, y * 4, (x + y) * 2)
    gradient.save(tmp_path / "grad.gif", save_all=True, duration=100, loop=0)
    info_grad = probe_gif(tmp_path / "grad.gif")
    assert info_grad["颜色板颜色数"] == "256 色"


def test_dither_node_registered_and_panel(qapp):
    """颜色深度：序列→序列独立处理节点、参数齐全（PS 式算法+仿色）、帧滑动预览、无导出按钮。"""
    from anime_gif_node_studio.backend import (
        POSTERIZE_LEVELS,
        ordered_dither_map_names,
    )
    from anime_gif_node_studio.node_base import NodeCategory
    from anime_gif_node_studio.nodes import definition_by_kind, node_class_by_kind
    from anime_gif_node_studio.options import COLOR_REDUCE_ALGORITHM, DITHER

    definition = definition_by_kind("dither")
    # 标题与当前产品代码一致（NODE_NAME = "颜色深度"）。
    assert definition.title == "颜色深度"
    assert definition.category is NodeCategory.PROCESS
    assert [p.name for p in definition.inputs] == ["序列图片"]
    assert [p.name for p in definition.outputs] == ["序列图片"]
    param_names = [p.name for p in definition.params]
    assert param_names == ["algorithm", "colors", "dither", "map", "levels"]
    algorithm_param = next(p for p in definition.params if p.name == "algorithm")
    # 选项唯一源头：choices/default 由 options.COLOR_REDUCE_ALGORITHM / options.DITHER 派生。
    assert algorithm_param.choices == COLOR_REDUCE_ALGORITHM.labels
    assert algorithm_param.default == COLOR_REDUCE_ALGORITHM.default
    dither_param = next(p for p in definition.params if p.name == "dither")
    assert dither_param.choices == DITHER.labels
    assert dither_param.default == DITHER.default
    map_param = next(p for p in definition.params if p.name == "map")
    assert map_param.choices == ordered_dither_map_names()
    assert map_param.default == "o8x8"
    levels_param = next(p for p in definition.params if p.name == "levels")
    assert levels_param.choices == POSTERIZE_LEVELS
    assert levels_param.default == "13"
    colors_param = next(p for p in definition.params if p.name == "colors")
    assert colors_param.default == 256 and colors_param.minimum == 2 and colors_param.maximum == 256
    node = node_class_by_kind("dither")()
    assert node.panel._scrub_frames is True
    assert not node.panel.export_button.isVisible()


def test_gif_export_params_slimmed(qapp):
    """GIF 合成节点：帧速、尺寸 %、「帧优化」「透明优化」「透明预览」；导出按钮为「导出…」。"""
    from anime_gif_node_studio.nodes import definition_by_kind, node_class_by_kind

    definition = definition_by_kind("gif_export")
    assert [p.name for p in definition.params] == [
        "fps", "size_percent", "optimize_layers", "optimize_transparency", "transparent_preview",
    ]
    node = node_class_by_kind("gif_export")()
    panel = node.panel
    assert panel.export_button.isVisible()
    assert panel.export_button.text() == "导出…"
    # 两个优化开关相互独立（各自是一个 checkbox），默认不勾选（用户实测需求）。
    assert isinstance(panel.widgets["optimize_layers"], QtWidgets.QCheckBox)
    assert isinstance(panel.widgets["optimize_transparency"], QtWidgets.QCheckBox)
    assert panel.widgets["optimize_layers"].isChecked() is False
    assert panel.widgets["optimize_transparency"].isChecked() is False
    # 「透明预览」为纯显示选项（绿幕/品红背景），不触发运行。
    assert isinstance(panel.widgets["transparent_preview"], QtWidgets.QCheckBox)
    assert panel.widgets["transparent_preview"].isChecked() is False


def test_dither_sequence_reduces_colors(tmp_path):
    """仿色节点全链路：gif输入→格式化→仿色节点，输出序列颜色显著减少且 alpha 保留。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import MediaKind, MediaManifest
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    gif = make_test_gif_varying(tmp_path / "src.gif", durations=(40, 120, 80, 40, 200))
    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(gif),))
    m_in = node_class_by_kind("gif_input").execute([], {"path": str(gif)}, backend.for_node("in"))
    artifact = node_class_by_kind("format").execute(
        [m_in], {"scale_percent": 100}, backend.for_node("fmt")
    )
    result = node_class_by_kind("dither").execute(
        [artifact],
        {"algorithm": "可感知(自适应)", "colors": 256, "dither": "图案", "map": "o8x8", "levels": "6"},
        backend.for_node("dither"),
    )
    assert len(result.frames) == len(artifact.frames)
    assert result.width == artifact.width
    for fp in result.frames:
        with Image.open(fp) as im:
            rgba = im.convert("RGBA")
            assert rgba.getpixel((0, 0))[3] == 255, fp
            used = len(set(rgba.getdata()))
            assert used <= 216, (fp, used)


def test_dither_sequence_restrictive_web(tmp_path):
    """颜色深度节点「受限(Web)」：输出帧颜色全部落在 216 web-safe 色板。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import MediaKind, MediaManifest
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    gif = make_test_gif(tmp_path / "src.gif", frames=3)  # 颜色 i*40 → 非 web-safe
    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(gif),))
    m_in = node_class_by_kind("gif_input").execute([], {"path": str(gif)}, backend.for_node("in"))
    artifact = node_class_by_kind("format").execute(
        [m_in], {"scale_percent": 100}, backend.for_node("fmt")
    )
    result = node_class_by_kind("dither").execute(
        [artifact],
        {"algorithm": "受限(Web)", "colors": 256, "dither": "无仿色", "map": "o8x8", "levels": "6"},
        backend.for_node("dither"),
    )
    with Image.open(result.frames[0]) as im:
        rgba = im.convert("RGBA")
        for pixel in list(rgba.getdata())[:32]:
            assert pixel[0] % 51 == 0 and pixel[1] % 51 == 0 and pixel[2] % 51 == 0, pixel


def test_dither_sequence_all_maps_and_levels(tmp_path):
    """仿色节点：官方映射 + 自定义映射（diag5x5/hlines*）× 级别组合均能产出有效序列。"""
    from anime_gif_node_studio.backend import MediaBackend, ordered_dither_map_names
    from anime_gif_node_studio.domain import MediaKind, MediaManifest
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    gif = make_test_gif(tmp_path / "src.gif", frames=3)
    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(gif),))
    m_in = node_class_by_kind("gif_input").execute([], {"path": str(gif)}, backend.for_node("in"))
    artifact = node_class_by_kind("format").execute(
        [m_in], {"scale_percent": 100}, backend.for_node("fmt")
    )

    dither_node = node_class_by_kind("dither")
    names = ordered_dither_map_names()
    assert len(names) >= 23  # 官方 19 + 自定义 ≥4
    assert {"diag5x5", "hlines2x2", "hlines2x2a", "hlines12x4"} <= set(names)
    for index, (map_name, levels) in enumerate(
        [("o8x8", "2"), ("o8x8", "6"), ("o8x8", "8,8,4"), ("o8x8", "13"),
         ("diag5x5", "6"), ("hlines2x2", "6"), ("hlines2x2a", "6"), ("hlines12x4", "6")]
    ):
        result = dither_node.execute(
            [artifact],
            {"algorithm": "可感知(自适应)", "colors": 256, "dither": "图案", "map": map_name, "levels": levels},
            backend.for_node(f"d{index}"),
        )
        assert len(result.frames) == 3, (map_name, levels)
        with Image.open(result.frames[0]) as im:
            assert im.size == (8, 8), (map_name, levels)


def _run_color_depth(tmp_path, algorithm, colors=256, dither="无仿色", map_name="o8x8", levels="6"):
    """颜色深度节点全链路辅助：gif输入→格式化→颜色深度节点，返回结果产物。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import MediaKind, MediaManifest
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    gif = make_test_gif_varying(tmp_path / "src.gif", durations=(40, 120, 80, 40, 200))
    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(gif),))
    m_in = node_class_by_kind("gif_input").execute([], {"path": str(gif)}, backend.for_node("in"))
    artifact = node_class_by_kind("format").execute(
        [m_in], {"scale_percent": 100}, backend.for_node("fmt")
    )
    return node_class_by_kind("dither").execute(
        [artifact],
        {"algorithm": algorithm, "colors": colors, "dither": dither, "map": map_name, "levels": levels},
        backend.for_node("dither"),
    )


def test_color_depth_perceptual_reduces_colors(tmp_path):
    """「随样性(感知)」：Lab 感知空间量化，输出颜色数 ≤ 设定值。"""
    result = _run_color_depth(tmp_path, "随样性(感知)", colors=16)
    for fp in result.frames:
        with Image.open(fp) as im:
            assert len(set(im.convert("RGB").getdata())) <= 16, fp


def test_color_depth_grayscale_and_bw(tmp_path):
    """「灰度」输出全灰（R==G==B）；「黑白」输出只有纯黑/纯白且 alpha 保留。"""
    gray = _run_color_depth(tmp_path, "灰度", colors=8)
    for fp in gray.frames:
        with Image.open(fp) as im:
            rgba = im.convert("RGBA")
            for pixel in list(rgba.getdata())[:32]:
                assert pixel[0] == pixel[1] == pixel[2], pixel
            assert len(set(rgba.getdata())) <= 8, fp
    bw = _run_color_depth(tmp_path, "黑白", colors=256, dither="扩散")
    for fp in bw.frames:
        with Image.open(fp) as im:
            # 黑白输出应**仅有**纯黑 (0,0,0) 与纯白 (255,255,255)（用户需求修正：
            # octree 量化 2 色会取灰度均值，输出并非纯黑白；改为固定色板 remap）。
            used = {p[:3] for p in im.convert("RGBA").getdata()}
            assert used <= {(0, 0, 0), (255, 255, 255)}, (fp, used)


def test_color_depth_bw_keeps_alpha_and_all_dithers(tmp_path):
    """「黑白」× 四种仿色：RGB 只有纯黑/纯白，且半透明/全透明像素 alpha 保留
    （remap 会把 alpha 清零为 255 的回归保护）。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import SequenceArtifact
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    output = tmp_path / "src"
    output.mkdir()
    frames = []
    for i in range(3):
        image = Image.new("RGBA", (8, 8), (i * 60 + 20, 120, 200, 255))
        image.putpixel((0, 0), (255, 0, 0, 128))    # 半透明
        image.putpixel((1, 0), (10, 10, 10, 0))     # 全透明
        target = output / f"frame_{i:06d}.png"
        image.save(target)
        frames.append(str(target))
    artifact = SequenceArtifact(tuple(frames), 8, 8, True, str(output))
    dither_node = node_class_by_kind("dither")
    for dither in ("扩散", "无仿色", "图案", "杂色"):
        result = dither_node.execute(
            [artifact],
            {"algorithm": "黑白", "colors": 256, "dither": dither, "map": "o8x8", "levels": "6"},
            backend.for_node("dither"),
        )
        for fp in result.frames:
            rgba = Image.open(fp).convert("RGBA")
            used = {p[:3] for p in rgba.getdata()}
            assert used <= {(0, 0, 0), (255, 255, 255)}, (dither, fp, used)
            assert rgba.getpixel((0, 0))[3] == 128, (dither, fp)   # 半透明保留
            assert rgba.getpixel((1, 0))[3] == 0, (dither, fp)     # 全透明保留


def test_color_depth_octree_keeps_alpha_on_gray_content(tmp_path):
    """octree 量化路径（可感知/随样性/灰度）× 灰度内容 RGBA 序列：alpha 必须保留。

    回归保护：MagickQuantizeImages 对 RGB 内容为灰度（R==G==B）或 gray 色彩
    空间的带 alpha 图像会破坏 alpha 通道（实测被量化成 0/1 或 0..N 的乱值，
    产出全透明）——「灰度化→颜色深度」链路与「颜色深度/灰度」模式都命中。
    量化前摘出 alpha 掩码、量化后回填，半透明/全透明像素都必须原样保留。
    """
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import SequenceArtifact
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    output = tmp_path / "src"
    output.mkdir()
    frames = []
    for i in range(3):
        # R==G==B 的灰度内容（灰度化节点输出形态），带半透明/全透明像素。
        value = i * 40 + 20
        image = Image.new("RGBA", (8, 8), (value, value, value, 255))
        image.putpixel((0, 0), (128, 128, 128, 128))    # 半透明
        image.putpixel((1, 0), (10, 10, 10, 0))         # 全透明
        target = output / f"frame_{i:06d}.png"
        image.save(target)
        frames.append(str(target))
    artifact = SequenceArtifact(tuple(frames), 8, 8, True, str(output))
    dither_node = node_class_by_kind("dither")
    for algorithm in ("可感知(自适应)", "随样性(感知)", "灰度"):
        for dither in ("扩散", "无仿色"):
            result = dither_node.execute(
                [artifact],
                {"algorithm": algorithm, "colors": 4, "dither": dither, "map": "o8x8", "levels": "6"},
                backend.for_node("dither"),
            )
            for fp in result.frames:
                rgba = Image.open(fp).convert("RGBA")
                assert rgba.getpixel((0, 0))[3] == 128, (algorithm, dither, fp)   # 半透明保留
                assert rgba.getpixel((1, 0))[3] == 0, (algorithm, dither, fp)     # 全透明保留
                assert rgba.getpixel((2, 0))[3] == 255, (algorithm, dither, fp)   # 不透明保留


def test_color_depth_after_grayscale_node_keeps_alpha(tmp_path):
    """用户链路回归：灰度化节点 → 颜色深度节点，产出不得为全透明。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import SequenceArtifact
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    output = tmp_path / "src"
    output.mkdir()
    frames = []
    for i in range(3):
        image = Image.new("RGBA", (8, 8), (i * 60 + 20, 120, 200, 255))
        image.putpixel((0, 0), (255, 0, 0, 128))    # 半透明
        target = output / f"frame_{i:06d}.png"
        image.save(target)
        frames.append(str(target))
    artifact = SequenceArtifact(tuple(frames), 8, 8, True, str(output))
    gray_seq = node_class_by_kind("grayscale").execute([artifact], {}, backend.for_node("gray"))
    dither_node = node_class_by_kind("dither")
    for algorithm in ("可感知(自适应)", "灰度"):
        result = dither_node.execute(
            [gray_seq],
            {"algorithm": algorithm, "colors": 4, "dither": "扩散", "map": "o8x8", "levels": "6"},
            backend.for_node("dither"),
        )
        for fp in result.frames:
            rgba = Image.open(fp).convert("RGBA")
            assert rgba.getpixel((0, 0))[3] == 128, (algorithm, fp)   # 半透明保留
            assert rgba.getpixel((2, 0))[3] == 255, (algorithm, fp)   # 不透明保留


def test_color_depth_noise_dither(tmp_path):
    """「杂色」仿色：均匀加噪后无仿色量化，输出颜色数 ≤ 设定值且 alpha 保留。"""
    result = _run_color_depth(tmp_path, "可感知(自适应)", colors=32, dither="杂色")
    for fp in result.frames:
        with Image.open(fp) as im:
            rgba = im.convert("RGBA")
            assert rgba.getpixel((0, 0))[3] == 255, fp
            assert len(set(rgba.getdata())) <= 32, fp


def test_color_depth_system_palettes_windows_macos(tmp_path):
    """「Windows / Mac OS」：输出颜色全部落在对应系统色板集合内，且 alpha 保留。"""
    from anime_gif_node_studio.backend import macos_palette_colors, windows_palette_colors

    for algorithm, palette in (("Windows", windows_palette_colors()), ("Mac OS", macos_palette_colors())):
        result = _run_color_depth(tmp_path, algorithm, colors=256, dither="扩散")
        assert len(palette) == 256, algorithm
        palette_set = set(palette)  # 色板允许重复色（灰阶与 web 立方体重叠），remap 只看集合
        for fp in result.frames:
            with Image.open(fp) as im:
                rgba = im.convert("RGBA")
                assert rgba.getpixel((0, 0))[3] == 255, (algorithm, fp)
                used = {(p[0], p[1], p[2]) for p in rgba.getdata()}
                assert used <= palette_set, (algorithm, fp)


def test_system_palette_png_files(tmp_path, monkeypatch):
    """系统色板按 palette PNG 实现：data/palettes/*.png 存在、可解析为 256 色；缺失时自愈生成、已有文件优先。"""
    import io

    from anime_gif_node_studio import backend as backend_module
    from anime_gif_node_studio.backend import system_palette_blob

    for name in ("windows", "macos"):
        blob = system_palette_blob(name)
        with Image.open(io.BytesIO(blob)) as im:
            assert im.mode == "RGB" and im.size[0] == 256, name
        target = backend_module._SYSTEM_PALETTE_DIR / f"{name}.png"
        assert target.is_file(), target
    # 缺失自愈：把色板目录指向空临时目录，system_palette_blob 用内置色表生成并写盘。
    isolated = tmp_path / "palettes"
    monkeypatch.setattr(backend_module, "_SYSTEM_PALETTE_DIR", isolated)
    blob = system_palette_blob("windows")
    with Image.open(io.BytesIO(blob)) as im:
        assert im.size[0] == 256
    assert (isolated / "windows.png").is_file()
    # 已有文件优先：用户自定义色板 PNG 被直接读取（可替换性）。
    (isolated / "windows.png").write_bytes(b"custom")
    assert system_palette_blob("windows") == b"custom"


def test_analysis_nodes_registered(qapp):
    """分析类节点：类别「分析」、双输入（清单/序列）、无输出。"""
    from anime_gif_node_studio.node_base import NodeCategory
    from anime_gif_node_studio.nodes import definition_by_kind

    for kind, title in (("palette_view", "gif调色板查看"), ("res1to1_view", "图片1:1分辨率查看")):
        definition = definition_by_kind(kind)
        assert definition.title == title
        assert definition.category is NodeCategory.ANALYSIS
        assert not definition.outputs  # 无输出端点
        assert [p.name for p in definition.inputs] == ["格式化清单", "序列图片"]


def test_palette_view_from_manifest(tmp_path):
    """gif调色板查看：GIF 输入读颜色表条目，颜色数与元数据「颜色板颜色数」一致。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import AnalysisResult, MediaKind, MediaManifest
    from anime_gif_node_studio.media_info import describe_output, probe_gif
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    gif = make_test_gif(tmp_path / "src.gif", frames=3)  # 3 色 → PIL 全黑占位全局表，回退局部表并集 3 色
    m_in = node_class_by_kind("gif_input").execute(
        [], {"path": str(gif)}, backend.for_node("in")
    )
    result = node_class_by_kind("palette_view").execute(
        [m_in], {}, backend.for_node("pv")
    )
    assert isinstance(result, AnalysisResult)
    # 与 GIF 元数据颜色数量一致（同一 gif_palette_entries 规则）
    table_size = int(probe_gif(gif)["颜色板颜色数"].split()[0])
    assert table_size == 3
    assert result.metadata["颜色数"] == table_size
    # PIL 的 GCE 对后续帧声明了透明索引（结构解析忠实反映文件声明）
    assert result.metadata["含透明"] == "是"
    assert Path(result.path).is_file()
    info = describe_output(result)
    assert info["颜色数"] == table_size and "文件名" in info


def test_palette_view_from_sequence(tmp_path):
    """gif调色板查看：序列输入同样可用。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import AnalysisResult, MediaKind, MediaManifest
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    gif = make_test_gif(tmp_path / "src.gif", frames=3)
    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(gif),))
    m_in = node_class_by_kind("gif_input").execute([], {"path": str(gif)}, backend.for_node("in"))
    artifact = node_class_by_kind("format").execute(
        [m_in], {"scale_percent": 100}, backend.for_node("fmt")
    )
    result = node_class_by_kind("palette_view").execute(
        [artifact], {}, backend.for_node("pv")
    )
    assert isinstance(result, AnalysisResult)
    assert result.metadata["颜色数"] == 3


def test_palette_view_raises_over_256_colors(tmp_path):
    """gif调色板查看：颜色数大于 256 直接报错不支持。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import MediaKind, MediaManifest
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    # 渐变图：每帧颜色数远超 256
    gradient = Image.new("RGB", (64, 64))
    px = gradient.load()
    for y in range(64):
        for x in range(64):
            px[x, y] = (x * 4, y * 4, (x + y) * 2)
    source = tmp_path / "grad.png"
    gradient.save(source)
    manifest = MediaManifest(MediaKind.STATIC_SEQUENCE, (str(source),))
    with pytest.raises(ValueError, match="大于 256"):
        node_class_by_kind("palette_view").execute([manifest], {}, backend.for_node("pv"))


def test_palette_view_rejects_video(tmp_path):
    """gif调色板查看：禁用视频类型，仅支持图片序列及 GIF。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import MediaKind, MediaManifest
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    manifest = MediaManifest(MediaKind.VIDEO, ("fake.mp4",))
    with pytest.raises(ValueError, match="不支持视频"):
        node_class_by_kind("palette_view").execute([manifest], {}, backend.for_node("pv"))


def test_resolution_view_from_manifest(tmp_path):
    """图片1:1分辨率查看：GIF 清单输入 → 直接返回源 GIF（1:1 播放动画）+ 分辨率元数据。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import AnalysisResult
    from anime_gif_node_studio.media_info import describe_output
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    gif = make_test_gif(tmp_path / "src.gif", frames=3)  # 8×8
    m_in = node_class_by_kind("gif_input").execute([], {"path": str(gif)}, backend.for_node("in"))
    node = node_class_by_kind("res1to1_view")
    result = node.execute([m_in], {}, backend.for_node("rv"))
    assert isinstance(result, AnalysisResult)
    assert result.metadata["分辨率"] == "8 × 8"
    assert Path(result.path).resolve() == Path(gif).resolve()  # 源 GIF，供 QMovie 播放
    info = describe_output(result)
    assert info["帧数"] == 3 and "颜色板颜色数" in info
    assert node().panel._preview_1to1 is True


def test_resolution_view_from_sequence(tmp_path):
    """图片1:1分辨率查看：序列输入取第 0 帧。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import MediaKind, MediaManifest
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    gif = make_test_gif(tmp_path / "src.gif", frames=3)
    m_in = node_class_by_kind("gif_input").execute([], {"path": str(gif)}, backend.for_node("in"))
    artifact = node_class_by_kind("format").execute(
        [m_in], {"scale_percent": 100}, backend.for_node("fmt")
    )
    result = node_class_by_kind("res1to1_view").execute([artifact], {}, backend.for_node("rv"))
    assert result.metadata["分辨率"] == "8 × 8"
    assert result.path == artifact.frames[0]


def test_sequence_trim_node_registered_and_panel(qapp):
    """序列截取：序列→序列、起始帧/结束帧为纯数值框（int）、帧滑条预览；分类独立为「序列处理」。"""
    from anime_gif_node_studio.node_base import NodeCategory
    from anime_gif_node_studio.nodes import definition_by_kind, node_class_by_kind

    definition = definition_by_kind("sequence_trim")
    assert definition.title == "序列截取"
    assert definition.category is NodeCategory.SEQUENCE
    assert definition.category.value == "序列处理"
    assert [p.name for p in definition.inputs] == ["序列图片"]
    assert [p.name for p in definition.outputs] == ["序列图片"]
    params = {p.name: p for p in definition.params}
    assert list(params) == ["start", "end"]
    assert params["start"].kind == "int" and params["start"].widget == "spin"
    assert params["end"].kind == "int" and params["end"].widget == "spin"
    assert params["start"].default == 0 and params["end"].default == 0
    node = node_class_by_kind("sequence_trim")()
    assert node.panel._scrub_frames is True
    assert isinstance(node.panel.widgets["start"], QtWidgets.QSpinBox)
    assert isinstance(node.panel.widgets["end"], QtWidgets.QSpinBox)


def test_sequence_processing_category_is_separate(qapp):
    """序列往复(现为序列倒带)/序列相加/序列截取/抽帧/分辨率统一/序列长度统一
    从「一般处理」独立为「序列处理」分类。"""
    from anime_gif_node_studio.node_base import NodeCategory
    from anime_gif_node_studio.nodes import node_definitions

    moved = {"ping_pong", "sequence_add", "sequence_trim", "sampling", "resolution_align", "length_align"}
    for definition in node_definitions():
        if definition.kind in moved:
            assert definition.category is NodeCategory.SEQUENCE, definition.kind
            assert definition.category.value == "序列处理"
        else:
            assert definition.category is not NodeCategory.SEQUENCE, definition.kind


def test_multi_port_nodes_display_port_names(qapp):
    """多输入/输出节点显示端口名（PortDefinition.show_name），单进单出节点隐藏保持简洁。"""
    from anime_gif_node_studio.nodes import node_class_by_kind

    shown = {
        "sequence_add": ["序列A", "序列B"],
        "resolution_align": ["序列A", "序列B"],
        "length_align": ["序列A", "序列B"],
        "channel_split": ["红通道", "绿通道", "蓝通道", "透明度通道"],
        "channel_merge": ["红通道", "绿通道", "蓝通道", "透明度通道"],
        "alpha_merge": ["RGB序列", "透明度通道"],
    }
    for kind, names in shown.items():
        node = node_class_by_kind(kind)()
        ports = {port.name(): port for port in [*node.input_ports(), *node.output_ports()]}
        for name in names:
            port = ports[name]
            assert port is not None and port.model.display_name is True, (kind, name)
    # 单进单出节点保持隐藏（如亮度调整/反相/灰度化）。
    for kind in ("brightness", "invert", "grayscale"):
        node = node_class_by_kind(kind)()
        for port in [*node.input_ports(), *node.output_ports()]:
            assert port.model.display_name is False, (kind, port.name())


def test_gif_export_defaults_and_transparent_preview(qapp):
    """GIF 合成：帧优化/透明优化默认不勾选；新增「透明预览」纯显示勾选（preview_bg_param）。"""
    from anime_gif_node_studio.nodes import definition_by_kind, node_class_by_kind

    definition = definition_by_kind("gif_export")
    params = {p.name: p for p in definition.params}
    assert params["optimize_layers"].default is False
    assert params["optimize_transparency"].default is False
    assert params["transparent_preview"].kind == "bool"
    assert params["transparent_preview"].default is False
    node = node_class_by_kind("gif_export")()
    assert node.panel._preview_bg_param == "transparent_preview"
    assert node.panel.widgets["transparent_preview"] is not None


def test_sequence_trim_slices_and_validates(tmp_path):
    """序列截取执行：保留 [start, end) 帧；数值防呆（区间非法/越界）报清晰错误。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    artifact = make_sequence_artifact(tmp_path, frames=10)
    node = node_class_by_kind("sequence_trim")

    result = node.execute([artifact], {"start": 2, "end": 7}, backend.for_node("trim"))
    assert len(result.frames) == 5
    for k in range(5):
        assert Path(result.frames[k]).read_bytes() == Path(artifact.frames[k + 2]).read_bytes()
    assert result.width == artifact.width and result.height == artifact.height

    # 结束帧=序列长度合法（半开区间 [start, end) 取到最后一帧）。
    result = node.execute([artifact], {"start": 8, "end": 10}, backend.for_node("trim2"))
    assert len(result.frames) == 2

    with pytest.raises(ValueError, match="结束帧必须大于起始帧"):
        node.execute([artifact], {"start": 3, "end": 3}, backend.for_node("e1"))
    with pytest.raises(ValueError, match="结束帧必须大于起始帧"):
        node.execute([artifact], {"start": 4, "end": 2}, backend.for_node("e2"))
    with pytest.raises(ValueError, match="起始帧超出序列长度"):
        node.execute([artifact], {"start": 10, "end": 11}, backend.for_node("e3"))
    with pytest.raises(ValueError, match="结束帧超出序列长度"):
        node.execute([artifact], {"start": 0, "end": 11}, backend.for_node("e4"))


def test_binarize_grayscale_contrast_nodes(qapp, tmp_path):
    """三个新一般处理节点：注册、参数、执行结果正确（二值化滑条阈值/灰度/对比度）。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.node_base import NodeCategory
    from anime_gif_node_studio.nodes import definition_by_kind, node_class_by_kind

    for kind, title, params in (
        ("binarize", "二值化", ["threshold"]),
        ("grayscale", "灰度化", []),
        ("contrast", "对比度调整", ["amount"]),
    ):
        definition = definition_by_kind(kind)
        assert definition.title == title
        assert definition.category is NodeCategory.PROCESS
        assert [p.name for p in definition.inputs] == ["序列图片"]
        assert [p.name for p in definition.outputs] == ["序列图片"]
        assert [p.name for p in definition.params] == params
        node = node_class_by_kind(kind)()
        assert node.panel._scrub_frames is True

    backend = MediaBackend(tmp_path / "workspace")
    artifact = make_sequence_artifact(tmp_path, frames=3)

    result = node_class_by_kind("binarize").execute(
        [artifact], {"threshold": 128}, backend.for_node("bin")
    )
    for fp in result.frames:
        rgba = Image.open(fp).convert("RGBA")
        used = {p[:3] for p in rgba.getdata()}
        assert used <= {(0, 0, 0), (255, 255, 255)}, (fp, used)
        assert rgba.getpixel((0, 0))[3] == 255  # alpha 保留
    with pytest.raises(ValueError, match="阈值"):
        node_class_by_kind("binarize").execute([artifact], {"threshold": -1}, backend.for_node("bin2"))

    result = node_class_by_kind("grayscale").execute([artifact], {}, backend.for_node("gray"))
    for fp in result.frames:
        rgba = Image.open(fp).convert("RGBA")
        for pixel in list(rgba.getdata())[:32]:
            assert pixel[0] == pixel[1] == pixel[2], (fp, pixel)

    result = node_class_by_kind("contrast").execute([artifact], {"amount": 50}, backend.for_node("con"))
    assert len(result.frames) == 3
    with Image.open(result.frames[1]) as im:
        assert im.convert("RGBA").getpixel((1, 1)) != Image.open(artifact.frames[1]).convert("RGBA").getpixel((1, 1))


def test_invert_node(qapp, tmp_path):
    """反相节点：注册/参数正确；RGB 各通道取 255−原值，Alpha 保留；反相两次还原。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.node_base import NodeCategory
    from anime_gif_node_studio.nodes import definition_by_kind, node_class_by_kind

    definition = definition_by_kind("invert")
    assert definition.title == "反相"
    assert definition.category is NodeCategory.PROCESS
    assert [p.name for p in definition.inputs] == ["序列图片"]
    assert [p.name for p in definition.outputs] == ["序列图片"]
    assert [p.name for p in definition.params] == []
    node = node_class_by_kind("invert")()
    assert node.panel._scrub_frames is True

    backend = MediaBackend(tmp_path / "workspace")
    artifact = make_sequence_artifact(tmp_path, frames=3)
    result = node_class_by_kind("invert").execute([artifact], {}, backend.for_node("inv"))
    assert len(result.frames) == 3
    assert (result.width, result.height) == (artifact.width, artifact.height)
    assert result.has_alpha == artifact.has_alpha
    for index, fp in enumerate(result.frames):
        rgba = Image.open(fp).convert("RGBA")
        source = Image.open(artifact.frames[index]).convert("RGBA")
        for xy in [(0, 0), (3, 3), (7, 7)]:
            src = source.getpixel(xy)
            expected = tuple(255 - channel for channel in src[:3]) + (src[3],)
            assert rgba.getpixel(xy) == expected, (index, xy)

    # 反相两次应还原为原图（逐像素校验，PNG 压缩参数不同不做字节比较）。
    double = node_class_by_kind("invert").execute([result], {}, backend.for_node("inv2"))
    for index, fp in enumerate(double.frames):
        rgba = Image.open(fp).convert("RGBA")
        source = Image.open(artifact.frames[index]).convert("RGBA")
        assert list(rgba.getdata()) == list(source.getdata()), index


def test_image_sequence_input_allows_single_image(tmp_path):
    """静态图片序列输入：选择单张非序列图片（文件名无数字序号）时作为单帧序列。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import MediaKind
    from anime_gif_node_studio.nodes import node_class_by_kind

    source = tmp_path / "单张照片.png"  # 无数字序号
    Image.new("RGB", (16, 8), (10, 200, 30)).save(source)
    backend = MediaBackend(tmp_path / "workspace")
    manifest = node_class_by_kind("image_sequence_input").execute(
        [], {"path": str(source)}, backend.for_node("input")
    )
    assert manifest.kind is MediaKind.STATIC_SEQUENCE
    assert tuple(manifest.sources) == (str(source),)
    assert manifest.preview == str(source)


def test_gif_export_preview_1to1(qapp):
    """GIF 合成节点预览框与 1:1 分辨率查看节点一致（不缩放，框=动画原始像素尺寸）。"""
    from anime_gif_node_studio.nodes import node_class_by_kind

    node = node_class_by_kind("gif_export")()
    assert node.panel.export_button.isVisible()
    assert node.panel._preview_1to1 is True


def test_color_depth_enablement_disabled(qapp):
    """颜色深度互斥：黑白/受限(Web)/Windows/Mac OS 时颜色数置灰；
    仿色算法非「图案」时阈值图/均匀色阶置灰；恢复条件后重新可用。"""
    from anime_gif_node_studio.nodes import node_class_by_kind

    node = node_class_by_kind("dither")()
    panel = node.panel
    colors = panel.widgets["colors"]
    map_widget = panel.widgets["map"]
    levels = panel.widgets["levels"]
    algorithm = panel.widgets["algorithm"]
    dither = panel.widgets["dither"]

    # 默认：可感知(自适应) + 扩散 → 颜色数可用，图案参数置灰。
    assert colors.isEnabled() is True
    assert map_widget.isEnabled() is False and levels.isEnabled() is False

    # 算法切到固定色板/灰度以外 → 颜色数置灰（互斥时不可调整）。
    for algo in ("受限(Web)", "黑白", "Windows", "Mac OS"):
        algorithm.setCurrentText(algo)
        assert colors.isEnabled() is False, algo
    for algo in ("可感知(自适应)", "随样性(感知)", "灰度"):
        algorithm.setCurrentText(algo)
        assert colors.isEnabled() is True, algo

    # 仿色切到「图案」→ 阈值图/均匀色阶可用；其它仿色置灰。
    dither.setCurrentText("图案")
    assert map_widget.isEnabled() is True and levels.isEnabled() is True
    for d in ("扩散", "无仿色", "杂色"):
        dither.setCurrentText(d)
        assert map_widget.isEnabled() is False and levels.isEnabled() is False, d
