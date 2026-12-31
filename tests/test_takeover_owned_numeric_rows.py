"""接管型参数的 owned 参数保留常规数值输入行（editable_owned，ADR-0200）。

画面裁剪（left/top/right/bottom）与序列叠加（offset_x/offset_y）的数值输入框
与接管控件（可视化裁剪画布 / 可视化定位画布）双向同步：
- 数值框改值 → 写回接管控件（钳制/重投影后数值框跟随实际值）→ 发 changed；
- 接管控件拖拽/联动 → 数值镜像行跟随刷新 → 发 changed；
- set_values 程序化恢复同时写两边，既不触发 changed 也不反向震荡；
- 未声明 editable_owned 的接管（序列剃刀 cut / 序列截取 start,end / 曲线 curve）
  行为不变：owned 参数不生成常规行。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtWidgets
from PySide6.QtTest import QSignalSpy

from gif_node_studio.nodes.definitions import (
    CropOverlayParam,
    FloatParam,
    OverlayPositionParam,
)
from gif_node_studio.nodes.registry import definition_by_kind

pytestmark = pytest.mark.decision("200")


def test_crop_and_overlay_declare_editable_owned_spins(qt_app):
    crop = {p.name: p for p in definition_by_kind("sequence_crop").params}
    for name in ("left", "top", "right", "bottom"):
        param = crop[name]
        assert isinstance(param, FloatParam)
        assert param.widget == "spin"
        assert param.decimals == 2
    assert isinstance(crop["crop"], CropOverlayParam)
    assert crop["crop"].editable_owned is True

    overlay = {p.name: p for p in definition_by_kind("sequence_overlay").params}
    for name in ("offset_x", "offset_y"):
        param = overlay[name]
        assert isinstance(param, FloatParam)
        assert param.widget == "spin"
        assert param.decimals == 2
    assert isinstance(overlay["position"], OverlayPositionParam)
    assert overlay["position"].editable_owned is True


def test_crop_numeric_rows_sync_both_ways(qt_app):
    from gif_node_studio.nodes.process_nodes import SequenceCropNode

    node = SequenceCropNode()
    panel = node.panel
    for name in ("left", "top", "right", "bottom"):
        widget = panel.widgets[name]
        assert isinstance(widget, QtWidgets.QDoubleSpinBox)
        assert widget.decimals() == 2
    canvas = panel._takeover_widgets["crop"].canvas
    spy = QSignalSpy(panel.changed)

    # 数值框改值 → 接管控件归一化值跟随 + changed 携带新值
    panel.widgets["left"].setValue(12.5)
    assert panel.values()["left"] == 12.5
    assert canvas.values()["left"] == pytest.approx(0.125)
    assert spy.count() == 1
    assert spy.at(0)[0]["left"] == 12.5

    # set_values 程序化恢复：数值框同步显示，不触发 changed
    count = spy.count()
    panel.set_values({"left": 20.0, "top": 10.0, "right": 80.0, "bottom": 90.0})
    assert panel.widgets["left"].value() == 20.0
    assert panel.widgets["bottom"].value() == 90.0
    assert spy.count() == count

    # 接管控件拖拽（values_changed）→ 数值框跟随 + changed
    canvas._values = {"left": 0.05, "top": 0.1, "right": 0.9, "bottom": 0.8}
    canvas.values_changed.emit(dict(canvas._values))
    assert panel.widgets["left"].value() == 5.0
    assert panel.widgets["right"].value() == 90.0
    assert spy.count() == count + 1

    # 非法输入被接管控件钳制后，数值框跟随实际值（左 50% → 右填 1% 会被钳制回边界）
    panel.widgets["left"].setValue(50.0)
    panel.widgets["right"].setValue(1.0)
    assert panel.values()["right"] > panel.values()["left"]
    assert panel.widgets["right"].value() == pytest.approx(panel.values()["right"])


def test_overlay_numeric_rows_sync_both_ways(qt_app):
    from gif_node_studio.nodes.sequence_nodes import SequenceOverlayNode

    node = SequenceOverlayNode()
    panel = node.panel
    for name in ("offset_x", "offset_y"):
        widget = panel.widgets[name]
        assert isinstance(widget, QtWidgets.QDoubleSpinBox)
        assert widget.decimals() == 2
    canvas = panel._takeover_widgets["position"].canvas
    spy = QSignalSpy(panel.changed)

    panel.widgets["offset_x"].setValue(25.0)
    assert panel.values()["offset_x"] == 25.0
    assert canvas.values()["offset_x"] == pytest.approx(25.0)
    assert spy.count() == 1

    count = spy.count()
    panel.set_values({"offset_x": -12.5, "offset_y": 33.25})
    assert panel.widgets["offset_x"].value() == -12.5
    assert panel.widgets["offset_y"].value() == 33.25
    assert spy.count() == count

    canvas.set_values({"offset_x": 45.5, "offset_y": -5.0})
    canvas.values_changed.emit(canvas.values())
    assert panel.widgets["offset_x"].value() == 45.5
    assert panel.widgets["offset_y"].value() == -5.0
    assert panel.values()["offset_y"] == -5.0
    assert spy.count() == count + 1


def test_non_editable_takeovers_keep_no_numeric_rows(qt_app):
    from gif_node_studio.nodes.process_nodes import CurvesNode
    from gif_node_studio.nodes.sequence_nodes import SequenceRazorNode, SequenceTrimNode

    razor = SequenceRazorNode()
    assert not isinstance(razor.panel.widgets.get("cut"), QtWidgets.QAbstractSpinBox)
    trim = SequenceTrimNode()
    assert "start" not in trim.panel.widgets and "end" not in trim.panel.widgets
    curves = CurvesNode()
    assert not isinstance(curves.panel.widgets.get("curve"), QtWidgets.QAbstractSpinBox)
