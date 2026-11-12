"""链式剃刀/通道分离的上游预览分支解析回归测试（ADR-0128）。

背景：胶片条/裁剪框接管组件从上游取「源图/源序列」时，多输出上游
（序列剃刀 MultiOutput(段A/段B)、RGBA 通道分离 MultiOutput(R/G/B/A)）
此前固定取「首个通道」——链式剃刀连「段B」仍显示段A（用户实测）、
连 G 通道仍显示 R；执行（_execute_step 按端口名取 ports[name]）与
预览分叉。修复：_resolve_port_preview 让预览取数镜像执行取数。

本测试在真实 MainWindow + NodeGraphQt 图里建连，直接断言两个上游
预览 helper 按**实际连接的输出端口名**返回对应分支产物。

QApplication 必须先于任何节点定义实例化（offscreen）。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6 import QtWidgets

from gif_node_studio.core.domain import MultiOutput, SequenceArtifact
from gif_node_studio.ui.ui import _resolve_port_preview

pytestmark = pytest.mark.decision("128")


def _ensure_app() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


@pytest.fixture(scope="module")
def window():
    from gif_node_studio.ui import ui as ui_module
    from gif_node_studio.ui.settings_manager import SettingsManager

    _ensure_app()
    tmp = Path(tempfile.mkdtemp(prefix="agif_razor_chain_"))
    win = ui_module.MainWindow(
        workspace=str(tmp / "cache"),
        settings=SettingsManager(str(tmp / "settings.ini")),
    )
    yield win
    win.worker.shutdown()


def _make_node(window, class_name: str):
    """经 NodeGraphQt 工厂创建真实节点（端口对象/连线均真实）。"""
    return window.graph.create_node(f"anime_gif.{class_name}")


def _out(node, name: str):
    return next(p for p in node.output_ports() if p.name() == name)


def _in(node, name: str = "序列图片"):
    return next(p for p in node.input_ports() if p.name() == name)


def _artifact(tag: str, n: int = 3) -> SequenceArtifact:
    frames = tuple(f"{tag}_frame_{i:06d}.png" for i in range(n))
    return SequenceArtifact(frames, 640, 480, True, f"{tag}_dir")


def _split_result(tag_a: str = "a", tag_b: str = "b") -> MultiOutput:
    """剃刀式输出：段A/段B 各一个序列产物。"""
    return MultiOutput({"段A": _artifact(tag_a), "段B": _artifact(tag_b)})


# --- 纯函数：_resolve_port_preview 按端口名解析 ---


class _FakePort:
    """只实现 name() 的最小端口替身（纯函数单测用）。"""

    def __init__(self, name: str):
        self._name = name

    def name(self) -> str:
        return self._name


def test_resolve_multioutput_by_port_name():
    data = _split_result()
    assert _resolve_port_preview(data, _FakePort("段A")) is data.ports["段A"]
    assert _resolve_port_preview(data, _FakePort("段B")) is data.ports["段B"]


def test_resolve_multioutput_missing_branch_returns_none():
    data = _split_result()
    assert _resolve_port_preview(data, _FakePort("不存在")) is None


def test_resolve_non_multioutput_passthrough():
    art = _artifact("plain")
    assert _resolve_port_preview(art, _FakePort("序列图片")) is art
    assert _resolve_port_preview(None, _FakePort("序列图片")) is None


# --- 集成：真实图连线 + 上游产物 ---


def test_razor2_strip_uses_connected_branch(window):
    """剃刀链：razor2 连 razor1「段B」→ 胶片条喂段B（旧行为固定喂段A）。"""
    razor1 = _make_node(window, "SequenceRazorNode")
    razor2 = _make_node(window, "SequenceRazorNode")
    razor1.output_data = _split_result(tag_a="a", tag_b="b")

    _out(razor1, "段B").connect_to(_in(razor2))
    frames = window._upstream_sequence_frames(razor2)
    assert frames is razor1.output_data.ports["段B"]

    # 改连「段A」→ 胶片条随端口切换喂段A。
    _in(razor2).disconnect_from(_out(razor1, "段B"))
    _out(razor1, "段A").connect_to(_in(razor2))
    assert window._upstream_sequence_frames(razor2) is razor1.output_data.ports["段A"]


def test_trim_strip_uses_connected_razor_branch(window):
    """序列截取接剃刀分支：连「段B」→ 双手柄胶片条喂段B。"""
    razor1 = _make_node(window, "SequenceRazorNode")
    trim = _make_node(window, "SequenceTrimNode")
    razor1.output_data = _split_result()

    _out(razor1, "段B").connect_to(_in(trim))
    assert window._upstream_sequence_frames(trim) is razor1.output_data.ports["段B"]


def test_crop_overlay_source_uses_connected_razor_branch(window):
    """画面裁剪接剃刀分支：连「段B」→ overlay 源图 = 段B 首帧
    （旧行为：多输出上游无分支解析 → 源图为空）。"""
    razor1 = _make_node(window, "SequenceRazorNode")
    crop = _make_node(window, "SequenceCropNode")
    razor1.output_data = _split_result()

    _out(razor1, "段B").connect_to(_in(crop))
    source = window._upstream_first_frame_path(crop)
    assert source == Path(razor1.output_data.ports["段B"].frames[0])
    assert source != Path(razor1.output_data.ports["段A"].frames[0])


def test_razor2_strip_uses_connected_channel_branch(window):
    """剃刀接 RGBA 通道分离：连 G 通道 → 胶片条喂 G（旧行为固定喂 R）。"""
    split = _make_node(window, "ChannelSplitNode")
    razor2 = _make_node(window, "SequenceRazorNode")
    split.output_data = MultiOutput(
        {
            "R": _artifact("R"),
            "G": _artifact("G"),
            "B": _artifact("B"),
            "A": _artifact("A"),
        }
    )

    _out(split, "G").connect_to(_in(razor2))
    frames = window._upstream_sequence_frames(razor2)
    assert frames is split.output_data.ports["G"]
