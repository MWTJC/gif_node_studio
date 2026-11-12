"""ADR-0088：启动构建期事件泵动（splash 动画不冻结）。

- 定义缓存**首次**构建期间每 PUMP_EVERY 个节点调用一次 pump；
- 缓存命中后不再调用；不传 pump 的调用（运行时/工作线程路径）不泵动；
- MainWindow 构造全程在阶段边界与节点库热点内调用 _pump_startup_events。
"""
import os
import tempfile
from pathlib import Path
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6.QtWidgets import QApplication

pytestmark = pytest.mark.decision("103")


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_definitions_cache_build_pumps_every_n_nodes():
    # 节点类实例化含 Qt 控件（嵌入式参数面板），必须先有 QApplication（见 app 引导顺序约定）。
    _ensure_app()
    from gif_node_studio.nodes import registry

    # 清缓存强制首次构建（与其它测试隔离）。
    registry._definitions_by_class_cache = None
    registry._help_by_kind_cache = None

    pump = Mock()
    defs = registry.node_definitions(pump=pump)
    n = len(registry.NODE_CLASSES)
    assert len(defs) == n
    # 每 PUMP_EVERY 个节点泵动一次：ceil(n / PUMP_EVERY)
    assert pump.call_count == (n + registry.PUMP_EVERY - 1) // registry.PUMP_EVERY

    # 缓存命中后不再泵动（细粒度泵动只属于首次构建）。
    pump.reset_mock()
    registry.node_definitions(pump=pump)
    assert pump.call_count == 0


def test_mainwindow_construction_pumps_at_stage_boundaries(monkeypatch):
    _ensure_app()
    from gif_node_studio.nodes import registry
    from gif_node_studio.ui import ui as ui_module
    from gif_node_studio.ui.settings_manager import SettingsManager

    # 清定义缓存，让节点库热点（细粒度泵动）在本次构造中真实执行。
    registry._definitions_by_class_cache = None
    registry._help_by_kind_cache = None

    tmp = Path(tempfile.mkdtemp(prefix="agif_pump_"))
    pump_mock = Mock()
    monkeypatch.setattr(ui_module, "_pump_startup_events", pump_mock)
    window = ui_module.MainWindow(
        workspace=str(tmp / "cache"),
        settings=SettingsManager(str(tmp / "settings.ini")),
    )
    try:
        # 阶段边界（NodeGraph/撤销栈/工厂/节点库/工具栏/右键菜单/菜单栏/
        # 信号连接 + addPermanentWidget 前后，用户实测补充）+ 节点定义缓存
        # 热点内（每 4 节点）额外调用。
        assert pump_mock.call_count >= 8
    finally:
        window.worker.shutdown()
