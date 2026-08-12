"""Tests for three new requirements:

- RGBA 通道合并（channel_merge）：红/绿/蓝/透明度四路序列 → 一个 RGBA 序列；
  透明度通道可空（按不透明处理）；各通道序列长度不等 → raise。
- 图片1:1分辨率查看（res1to1_view）「透明背景」勾选框：勾选后预览框背景
  使用绿幕/品红色/棋盘格（设置管理器 view/alpha_bg 定义，默认棋盘格），便于观察
  透明通道；纯显示选项不触发运行。
- 自动模式报错处理：自动模式下节点报错不再弹窗警告、不再关闭自动模式，
  报错由底部状态栏显示（手动运行仍弹窗）。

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


def make_sequence_artifact(tmp_path, frames: int, size=(4, 4), color=(100, 60, 220, 255)):
    """构造 N 帧 RGBA PNG SequenceArtifact（固定颜色，可逐像素校验）。"""
    output = tmp_path / "src_seq"
    output.mkdir(exist_ok=True)
    paths = []
    for index in range(frames):
        target = output / f"frame_{index:06d}.png"
        Image.new("RGBA", size, color).save(target)
        paths.append(str(target))
    return SequenceArtifact(tuple(paths), size[0], size[1], True, str(output))


def make_channel_artifact(tmp_path, name: str, frames: int, size=(4, 4), gray: int = 128):
    """构造单通道灰度序列（R==G==B==gray、不透明），模拟 channel_split 输出。"""
    output = tmp_path / f"ch_{name}"
    output.mkdir(exist_ok=True)
    paths = []
    for index in range(frames):
        target = output / f"frame_{index:06d}.png"
        Image.new("RGB", size, (gray, gray, gray)).save(target)
        paths.append(str(target))
    return SequenceArtifact(tuple(paths), size[0], size[1], False, str(output))


def make_window(tmp_path):
    from anime_gif_node_studio.settings_manager import SettingsManager
    from anime_gif_node_studio.ui import MainWindow

    return MainWindow(
        workspace=str(tmp_path / "ws"),
        settings=SettingsManager(str(tmp_path / "settings.ini")),
    )


# ---------------------------------------------------------------------------
# RGBA 通道合并
# ---------------------------------------------------------------------------


def test_channel_merge_node_registered(qapp):
    """RGBA 通道合并：一般处理分类、四输入（红/绿/蓝/透明度）、单输出、帧滑条预览。"""
    from anime_gif_node_studio.node_base import NodeCategory
    from anime_gif_node_studio.nodes import definition_by_kind, node_class_by_kind

    definition = definition_by_kind("channel_merge")
    assert definition.title == "RGBA通道合并"
    assert definition.category is NodeCategory.PROCESS
    assert [p.name for p in definition.inputs] == ["红通道", "绿通道", "蓝通道", "透明度通道"]
    assert [p.name for p in definition.outputs] == ["序列图片"]
    node = node_class_by_kind("channel_merge")()
    assert node.panel._scrub_frames is True


def test_channel_merge_round_trip(tmp_path):
    """合并与分离互逆：split→merge 往返像素级还原（含半透明像素）。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import MultiOutput
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    source = tmp_path / "src"
    source.mkdir()
    image = Image.new("RGBA", (4, 4), (100, 60, 220, 255))
    image.putpixel((0, 0), (10, 20, 30, 77))   # 半透明特殊像素
    image.putpixel((1, 0), (200, 100, 50, 0))  # 全透明特殊像素
    frames = []
    for i in range(2):
        target = source / f"frame_{i:06d}.png"
        image.save(target)
        frames.append(str(target))
    artifact = SequenceArtifact(tuple(frames), 4, 4, True, str(source))

    split = node_class_by_kind("channel_split").execute([artifact], {}, backend.for_node("split"))
    assert isinstance(split, MultiOutput)
    channels = [split.ports[name] for name in ("红通道", "绿通道", "蓝通道", "透明度通道")]
    merged = node_class_by_kind("channel_merge").execute(channels, {}, backend.for_node("merge"))
    assert len(merged.frames) == 2
    assert merged.width == 4 and merged.height == 4
    assert merged.has_alpha is True
    with Image.open(merged.frames[0]) as im:
        rgba = im.convert("RGBA")
        assert rgba.getpixel((1, 1)) == (100, 60, 220, 255)
        assert rgba.getpixel((0, 0)) == (10, 20, 30, 77)
        assert rgba.getpixel((1, 0)) == (200, 100, 50, 0)


def test_channel_merge_alpha_empty_is_opaque(tmp_path):
    """透明度通道未连接（None）→ 按不透明处理（alpha=255）。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    red = make_channel_artifact(tmp_path, "red", 2, gray=100)
    green = make_channel_artifact(tmp_path, "green", 2, gray=60)
    blue = make_channel_artifact(tmp_path, "blue", 2, gray=220)
    merged = node_class_by_kind("channel_merge").execute(
        [red, green, blue, None], {}, backend.for_node("merge")
    )
    with Image.open(merged.frames[0]) as im:
        rgba = im.convert("RGBA")
        assert rgba.getpixel((1, 1)) == (100, 60, 220, 255)
        assert rgba.getchannel("A").getextrema() == (255, 255)  # 全部不透明


def test_channel_merge_optional_input_slot_position(tmp_path):
    """占位解析：透明度未连接时节点 execute 也能正确区分（位置按端口定义顺序）。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    # 直接以省略 alpha 的 3 元素 inputs 调用（绕过执行计划）：
    # 位置 0/1/2 仍对应红/绿/蓝（定义顺序），alpha 缺省 → 不透明。
    red = make_channel_artifact(tmp_path, "red", 1, gray=10)
    green = make_channel_artifact(tmp_path, "green", 1, gray=20)
    blue = make_channel_artifact(tmp_path, "blue", 1, gray=30)
    merged = node_class_by_kind("channel_merge").execute(
        [red, green, blue], {}, backend.for_node("merge")
    )
    with Image.open(merged.frames[0]) as im:
        assert im.convert("RGBA").getpixel((0, 0)) == (10, 20, 30, 255)


def test_channel_merge_mismatched_lengths_raise(tmp_path):
    """各通道序列长度不等 → raise 清晰中文错误。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    red = make_channel_artifact(tmp_path, "red", 2)
    green = make_channel_artifact(tmp_path, "green", 1)
    blue = make_channel_artifact(tmp_path, "blue", 2)
    alpha = make_channel_artifact(tmp_path, "alpha", 2)
    with pytest.raises(ValueError, match="各通道序列长度不一致"):
        node_class_by_kind("channel_merge").execute([red, green, blue, alpha], {}, backend.for_node("m"))


def test_channel_merge_missing_required_raise(tmp_path):
    """必填通道（红/绿/蓝）未连接 → raise 清晰中文错误。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    green = make_channel_artifact(tmp_path, "green", 2)
    blue = make_channel_artifact(tmp_path, "blue", 2)
    with pytest.raises(ValueError, match="红通道未连接"):
        node_class_by_kind("channel_merge").execute([None, green, blue, None], {}, backend.for_node("m"))
    with pytest.raises(ValueError, match="蓝通道未连接"):
        node_class_by_kind("channel_merge").execute(
            [make_channel_artifact(tmp_path, "red", 2), green, None, None], {}, backend.for_node("m")
        )


def test_channel_merge_empty_sequence_raise(tmp_path):
    """空序列 → raise 清晰中文错误。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    empty = SequenceArtifact((), 4, 4, False, str(tmp_path))
    red = make_channel_artifact(tmp_path, "red", 2)
    green = make_channel_artifact(tmp_path, "green", 2)
    blue = make_channel_artifact(tmp_path, "blue", 2)
    with pytest.raises(ValueError, match="红通道为空序列"):
        node_class_by_kind("channel_merge").execute([empty, green, blue, None], {}, backend.for_node("m"))


def test_channel_merge_mismatched_sizes_raise(tmp_path):
    """各通道帧尺寸不一致 → raise 清晰中文错误。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    red = make_channel_artifact(tmp_path, "red", 1, size=(4, 4))
    green = make_channel_artifact(tmp_path, "green", 1, size=(4, 4))
    blue = make_channel_artifact(tmp_path, "blue", 1, size=(8, 8))
    with pytest.raises(ValueError, match="帧尺寸不一致"):
        node_class_by_kind("channel_merge").execute([red, green, blue, None], {}, backend.for_node("m"))


def test_channel_merge_full_chain_alpha_optional(qapp, tmp_path):
    """全链路（真实执行计划）：输入→格式化→分离→合并（透明度不连接→不透明）。"""
    import os as _os

    from anime_gif_node_studio.domain import SequenceArtifact as SA

    window = make_window(tmp_path)
    try:
        seq_dir = tempfile.mkdtemp(prefix="agif_merge_src_")
        for i in range(2):
            Image.new("RGBA", (4, 4), (100, 60, 220, 255)).save(
                _os.path.join(seq_dir, f"frame_{i:06d}.png")
            )
        input_node = window.create_node("image_sequence_input")
        window._params_changed(input_node, {"path": _os.path.join(seq_dir, "frame_000000.png")})
        fmt = window.create_node("format")
        split = window.create_node("channel_split")
        merge = window.create_node("channel_merge")
        input_node.outputs()["格式化清单"].connect_to(fmt.inputs()["格式化清单"])
        fmt.outputs()["序列图片"].connect_to(split.inputs()["序列图片"])
        split.outputs()["红通道"].connect_to(merge.inputs()["红通道"])
        split.outputs()["绿通道"].connect_to(merge.inputs()["绿通道"])
        split.outputs()["蓝通道"].connect_to(merge.inputs()["蓝通道"])
        # 透明度通道故意不连接：占位 None → 输出不透明。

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

        run_and_wait(merge)
        assert isinstance(merge.output_data, SA)
        with Image.open(merge.output_data.frames[0]) as im:
            rgba = im.convert("RGBA")
            assert rgba.getpixel((1, 1)) == (100, 60, 220, 255)
            assert rgba.getchannel("A").getextrema() == (255, 255)  # 未连透明度 → 不透明

        # 元数据描述正常（帧数/尺寸/包含透明通道）。
        assert merge.output_metadata["帧数"] == 2
        assert merge.output_metadata["包含透明通道"] == "是"
    finally:
        window._release_previews(window.graph.all_nodes())
        window.worker.shutdown()


# ---------------------------------------------------------------------------
# 图片1:1分辨率查看「透明背景」勾选框
# ---------------------------------------------------------------------------


def test_res1to1_transparent_bg_param(qapp):
    """1:1 查看节点：带「透明背景」bool 参数（默认不勾选），面板接入 preview_bg_param。"""
    from anime_gif_node_studio.nodes import node_class_by_kind

    node = node_class_by_kind("res1to1_view")()
    params = {p.name: p for p in node.definition.params}
    assert params["transparent_bg"].kind == "bool"
    assert params["transparent_bg"].default is False
    assert node.panel._preview_bg_param == "transparent_bg"
    assert node.panel.widgets["transparent_bg"] is not None


def test_res1to1_transparent_bg_checkbox_refreshes_style(qapp, tmp_path):
    """勾选「透明背景」→ 预览框背景变绿幕色；取消 → 恢复默认深色。"""
    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.nodes import node_class_by_kind

    backend = MediaBackend(tmp_path / "workspace")
    artifact = make_sequence_artifact(tmp_path, frames=2)
    node = node_class_by_kind("res1to1_view")()
    # 注入默认透明背景色（MainWindow._bind_node 会做同样的事）。
    node.panel.set_preview_bg_color("#00b140")
    assert "14161a" in node.panel.preview.styleSheet()  # 未勾选 → 深色

    node.panel.widgets["transparent_bg"].setChecked(True)
    assert "#00b140" in node.panel.preview.styleSheet()  # 勾选 → 绿幕

    node.panel.widgets["transparent_bg"].setChecked(False)
    assert "14161a" in node.panel.preview.styleSheet()  # 取消 → 恢复


def test_res1to1_transparent_bg_does_not_trigger_run(qapp, tmp_path):
    """「透明背景」是纯显示选项：勾选不触发 changed/自动运行（节点保持待运行）。"""
    from anime_gif_node_studio.nodes import node_class_by_kind

    node = node_class_by_kind("res1to1_view")()
    changed = []
    node.panel.changed.connect(lambda values: changed.append(values))
    node.panel.widgets["transparent_bg"].setChecked(True)
    node.panel.widgets["transparent_bg"].setChecked(False)
    assert changed == [], "透明背景勾选不应触发 changed/运行"


def test_settings_alpha_bg_default_and_round_trip(qapp, tmp_path):
    """设置管理器：view/alpha_bg 默认棋盘格，可切换品红并落盘，非法值回退默认。"""
    from anime_gif_node_studio.settings_manager import (
        ALPHA_BG_CHECKER,
        ALPHA_BG_MAGENTA,
        SettingsManager,
    )

    settings = SettingsManager(str(tmp_path / "settings.ini"))
    assert settings.alpha_bg() == ALPHA_BG_CHECKER
    settings.set_alpha_bg(ALPHA_BG_MAGENTA)
    assert settings.alpha_bg() == ALPHA_BG_MAGENTA
    reloaded = SettingsManager(str(tmp_path / "settings.ini"))
    assert reloaded.alpha_bg() == ALPHA_BG_MAGENTA  # 落盘往返
    settings.set("view/alpha_bg", "neon")
    assert settings.alpha_bg() == ALPHA_BG_CHECKER    # 非法值回退默认
    with pytest.raises(ValueError):
        settings.set_alpha_bg("neon")
    settings.reset()
    assert settings.alpha_bg() == ALPHA_BG_CHECKER    # 重置恢复棋盘格


def test_settings_dialog_alpha_bg_combo(qapp, tmp_path):
    """设置对话框：透明背景色下拉 [绿幕色, 品红色, 棋盘格]，变更即时保存并发信号。"""
    from anime_gif_node_studio.settings_manager import (
        ALPHA_BG_CHECKER,
        ALPHA_BG_GREEN,
        ALPHA_BG_MAGENTA,
        SettingsDialog,
        SettingsManager,
    )

    settings = SettingsManager(str(tmp_path / "settings.ini"))
    dialog = SettingsDialog(settings)
    emitted = []
    dialog.alpha_bg_changed.connect(emitted.append)
    try:
        combo = dialog.alpha_bg_combo
        assert [combo.itemText(i) for i in range(combo.count())] == ["绿幕色", "品红色", "棋盘格"]
        assert [combo.itemData(i) for i in range(combo.count())] == [
            ALPHA_BG_GREEN,
            ALPHA_BG_MAGENTA,
            ALPHA_BG_CHECKER,
        ]
        assert combo.currentData() == ALPHA_BG_CHECKER  # 默认棋盘格
        combo.setCurrentText("品红色")
        assert settings.alpha_bg() == ALPHA_BG_MAGENTA
        assert emitted == [ALPHA_BG_MAGENTA]
    finally:
        dialog.close()


def test_mainwindow_alpha_bg_color_injection(qapp, tmp_path):
    """MainWindow：绑定节点时注入透明背景色；设置变更后应用到所有节点。"""
    from anime_gif_node_studio.settings_manager import ALPHA_BG_CHECKER, ALPHA_BG_MAGENTA

    window = make_window(tmp_path)
    try:
        rv = window.create_node("res1to1_view")
        # 默认棋盘格注入：与设置管理器同源（存储值即 CSS 色值或 checker，不再有第二份映射）。
        assert rv.panel._preview_bg_color == ALPHA_BG_CHECKER
        window.settings.set_alpha_bg(ALPHA_BG_MAGENTA)
        window._apply_alpha_bg_color()
        assert rv.panel._preview_bg_color == ALPHA_BG_MAGENTA
        rv.panel.widgets["transparent_bg"].setChecked(True)
        assert f"background:{ALPHA_BG_MAGENTA}" in rv.panel.preview.styleSheet()
    finally:
        window._release_previews(window.graph.all_nodes())
        window.worker.shutdown()


# ---------------------------------------------------------------------------
# 自动模式报错处理
# ---------------------------------------------------------------------------


def _run_and_wait(window, node):
    loop = QtCore.QEventLoop()
    QtCore.QTimer.singleShot(60000, loop.quit)
    window.worker.succeeded.connect(loop.quit)
    window.worker.failed.connect(loop.quit)
    window.run_to(node)
    loop.exec()
    window.worker.succeeded.disconnect(loop.quit)
    window.worker.failed.disconnect(loop.quit)
    assert not window.worker.busy, "运行未完成（疑似挂起）"


def test_auto_mode_error_no_popup_keeps_auto(qapp, tmp_path, monkeypatch):
    """自动模式下节点报错：不弹窗警告、不关闭自动模式、状态栏显示报错。"""
    from anime_gif_node_studio.ui import MainWindow

    window = make_window(tmp_path)
    critical_calls = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "critical", lambda *a, **k: critical_calls.append(a))
    try:
        fmt = window.create_node("format")  # 无输入 → 运行报错「节点无输入」
        window.auto_action.setChecked(True)
        assert window.auto_mode is True
        _run_and_wait(window, fmt)
        assert critical_calls == [], "自动模式下不应弹窗"
        assert window.auto_mode is True, "自动模式应保持开启"
        assert "运行失败" in window.statusBar().currentMessage()
        assert fmt.panel.status.text().startswith("错误")
    finally:
        window._release_previews(window.graph.all_nodes())
        window.worker.shutdown()


def test_manual_mode_error_still_popup(qapp, tmp_path, monkeypatch):
    """手动运行节点报错：仍弹窗提示（自动模式不开启时行为不变）。"""
    window = make_window(tmp_path)
    critical_calls = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "critical", lambda *a, **k: critical_calls.append(a))
    try:
        fmt = window.create_node("format")
        _run_and_wait(window, fmt)
        assert critical_calls, "手动模式报错应弹窗"
    finally:
        window._release_previews(window.graph.all_nodes())
        window.worker.shutdown()


def test_auto_mode_plan_error_no_popup(qapp, tmp_path, monkeypatch):
    """自动模式下执行计划校验失败（如端口类型不符）：不弹窗、不关闭自动模式。"""
    window = make_window(tmp_path)
    critical_calls = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "critical", lambda *a, **k: critical_calls.append(a))
    # 模拟计划校验失败（端口类型不符等）：_execution_plan 抛 ValueError。
    def boom(*args, **kwargs):
        raise ValueError("非法连接：端口类型不符（模拟）")
    try:
        fmt = window.create_node("format")
        window.auto_action.setChecked(True)
        assert window.auto_mode is True
        monkeypatch.setattr(window, "_execution_plan", boom)
        window.run_to(fmt)
        assert critical_calls == [], "自动模式下计划校验失败不应弹窗"
        assert window.auto_mode is True, "自动模式应保持开启"
        assert "无法运行" in window.statusBar().currentMessage()
        monkeypatch.undo()
    finally:
        window._release_previews(window.graph.all_nodes())
        window.worker.shutdown()


def test_auto_mode_error_then_recovers(qapp, tmp_path, monkeypatch):
    """自动模式报错后保持开启：修正输入重新运行可恢复（不关闭自动模式）。"""
    from anime_gif_node_studio.domain import SequenceArtifact as SA

    window = make_window(tmp_path)
    monkeypatch.setattr(QtWidgets.QMessageBox, "critical", lambda *a, **k: None)
    try:
        seq_dir = tempfile.mkdtemp(prefix="agif_recover_")
        for i in range(2):
            Image.new("RGBA", (4, 4), (100, 60, 220, 255)).save(
                os.path.join(seq_dir, f"frame_{i:06d}.png")
            )
        input_node = window.create_node("image_sequence_input")
        fmt = window.create_node("format")
        input_node.outputs()["格式化清单"].connect_to(fmt.inputs()["格式化清单"])
        window.auto_action.setChecked(True)

        # 先报错：输入节点路径为空 → 「请选择输入文件」（错误标记在 input_node 上）。
        _run_and_wait(window, fmt)
        assert window.auto_mode is True
        assert input_node.panel.status.text().startswith("错误")

        # 修正输入路径 → 自动模式下重新运行成功。
        window._params_changed(input_node, {"path": os.path.join(seq_dir, "frame_000000.png")})
        window._params_changed(fmt, {"scale_percent": 100})
        _run_and_wait(window, fmt)
        assert window.auto_mode is True
        assert isinstance(fmt.output_data, SA)
        assert fmt.panel.status.text().startswith("完成")
    finally:
        window._release_previews(window.graph.all_nodes())
        window.worker.shutdown()
