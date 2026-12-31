"""拖入方案 JSON 走标准「读取方案」流程（ADR-0208）+ 精简方案嵌套参数提升。

- core.file_drop.resolve_solution_drop：单个 *.json 命中、多个 / 混其它文件给中文拒绝；
- 画布视图：方案 JSON 拖动被接受、落点发 solution_dropped（不再回落库的
  import_session 旁路——那条路节点画得出来但面板没绑、方案名/撤销基线都不对）；
- MainWindow.load_preset_file：面板全绑定、会话路径与标题更新、撤销栈基线归零；
- session.sanitize_session_data：手写方案只写 custom.node_parameters 时提升到
  custom 顶层（否则参数静默回落默认值，CLI 报「请选择输入文件」）。
"""

from __future__ import annotations

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtCore, QtGui

from gif_node_studio.core.file_drop import resolve_solution_drop

pytestmark = pytest.mark.decision("208")


def _mime(paths):
    mime = QtCore.QMimeData()
    mime.setUrls([QtCore.QUrl.fromLocalFile(str(p)) for p in paths])
    return mime


def _drop_event(paths, pos=QtCore.QPointF(20, 20)):
    mime = _mime(paths)
    event = QtGui.QDropEvent(
        pos,
        QtCore.Qt.DropAction.CopyAction,
        mime,
        QtCore.Qt.MouseButton.LeftButton,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    event._keep_mime = mime  # 防止临时 QMimeData 被回收（事件只持裸指针）
    return event


def _solution(tmp_path, name="demo.json"):
    path = tmp_path / name
    payload = {
        "nodes": {
            "frames": {
                "type_": "anime_gif.BlankSequenceNode",
                "name": "空白序列",
                "custom": {"img_width": 8, "img_height": 8, "frames": 1, "key_color": "#102030"},
            },
            "out": {
                "type_": "anime_gif.PathExportNode",
                "name": "输出到路径",
                "custom": {"output_path": str(tmp_path / "out")},
            },
        },
        "connections": [{"out": ["frames", "序列图片"], "in": ["out", "序列图片"]}],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_resolve_solution_drop_rules(tmp_path):
    one = tmp_path / "a.json"
    two = tmp_path / "b.json"
    png = tmp_path / "c.png"

    assert resolve_solution_drop([str(one)]) == (str(one), None)
    # 纯媒体文件不是方案拖放 → 交给输入节点路径逻辑
    assert resolve_solution_drop([str(png)]) == (None, None)
    assert resolve_solution_drop([]) == (None, None)
    reason = resolve_solution_drop([str(one), str(two)])[1]
    assert reason and "1 个方案 JSON" in reason
    reason = resolve_solution_drop([str(one), str(png)])[1]
    assert reason and "其它文件" in reason


def test_dropped_json_loads_solution_with_panels_bound(make_window, tmp_path):
    from gif_node_studio.nodes.node_base import StudioNode

    window = make_window()
    solution = _solution(tmp_path)
    viewer = window.graph.viewer()
    event = _drop_event([solution])

    viewer.dropEvent(event)

    assert event.isAccepted()
    studio_nodes = [n for n in window.graph.all_nodes() if isinstance(n, StudioNode)]
    assert len(studio_nodes) == 2
    # 关键断言：走的是 load_preset_file（面板全绑定），不是库的 import_session 旁路
    assert all(node.id in window.panels for node in studio_nodes)
    assert window._session_path == solution
    assert "demo" in window.windowTitle()
    message = window.statusBar().currentMessage()
    assert "已读取" in message
    stack = window.graph.undo_stack()
    assert window._clean_undo_pos == (stack.count(), stack.index())


def test_dropped_two_json_rejected_with_status_message(make_window, tmp_path):
    window = make_window()
    first = _solution(tmp_path, "a.json")
    second = _solution(tmp_path, "b.json")
    event = _drop_event([first, second])

    window.graph.viewer().dropEvent(event)

    assert window.graph.all_nodes() == []
    message = window.statusBar().currentMessage()
    assert "未读取拖入的方案" in message and "1 个方案 JSON" in message


def test_sanitize_hoists_nested_node_parameters(make_window, tmp_path):
    from gif_node_studio.ui.session import sanitize_session_data

    window = make_window()
    data = {
        "nodes": {
            "fmt": {
                "type_": "anime_gif.FormatNode",
                "custom": {"node_parameters": {"scale_percent": 55}},
            }
        },
        "connections": [],
    }
    report = sanitize_session_data(data, window.graph.node_factory)
    custom = data["nodes"]["fmt"]["custom"]
    # 嵌套值提升到顶层（反序列化才读得到），嵌套字典原样保留
    assert custom["scale_percent"] == 55
    assert custom["node_parameters"] == {"scale_percent": 55}
    assert [keys for _title, _type, keys in report.hoisted_params] == [("scale_percent",)]
    # 不算「不兼容」调整：不进 GUI 调整弹窗
    assert not report.has_adjustments()

    # 顶层已有时不覆盖（GUI 存档两处都写，以顶层为准）
    data2 = {
        "nodes": {
            "fmt": {
                "type_": "anime_gif.FormatNode",
                "custom": {"scale_percent": 100, "node_parameters": {"scale_percent": 55}},
            }
        },
        "connections": [],
    }
    report2 = sanitize_session_data(data2, window.graph.node_factory)
    assert data2["nodes"]["fmt"]["custom"]["scale_percent"] == 100
    assert report2.hoisted_params == []
