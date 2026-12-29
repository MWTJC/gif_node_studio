"""pytest 全局配置：**测试与决策绑定**（ADR-0150）+ 共享离屏 GUI fixture（ADR-0177）。

- 每条用例必须用 ``@pytest.mark.decision("N")``（可多个）声明它守护的决策；
  没有关联决策的用例应删除（`test_decision_binding.py` 会逐条点出漏网的）。
- 用例失败时把该决策的标题与文档锚点打印进失败输出，先看「破坏了哪条决策」，
  再读断言。

共享 GUI fixture（ADR-0177）——GUI 脚手架只在本文件一处定义，测试模块不再各自复制
QApplication / MainWindow 构造：

- ``qt_app``（session）：整个测试进程共用同一个离屏 QApplication；
- ``settings``（module）：每个测试模块独立的 SettingsManager（临时目录）；
- ``window``（module）：模块内共用一个离屏 MainWindow（临时 workspace）；
- ``make_window``（function）：按需新建 MainWindow（可传 settings）的工厂。

窗口的销毁一律走 ``cleanup_window``：清画布/预览/缓存 → 撤销栈清空 → 关窗 →
``shiboken6.delete`` 删除 C++ 对象。不把销毁留给 GC：单进程整跑 50 个 GUI 模块时
残留窗口累积，曾在第 178 条构造 MainWindow 时 access violation（ADR-0177 实测记录）。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from _decision_index import decision_lines


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        'decision(*numbers): 用例守护的决策号（docs/decisions/NNNN.md#dN），如 "146"',
    )
    config.addinivalue_line(
        "markers",
        "slow: 重测：真实外部二进制 / 真实时间等待的播放与计时 / 子进程整启动（ADR-0178）",
    )


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report.when != "call" or not report.failed:
        return
    lines = decision_lines(item)
    if lines:
        report.sections.insert(0, ("决策关联", "\n".join(lines)))


def cleanup_window(win) -> None:
    """确定性清理并销毁一个离屏 MainWindow（ADR-0177）。幂等：C++ 对象已删除则跳过。"""
    if win is None:
        return
    import shiboken6

    if not shiboken6.isValid(win):
        return
    from PySide6 import QtWidgets

    from gif_node_studio.nodes.node_base import StudioNode
    from gif_node_studio.ui.ui import release_previews

    nodes = [node for node in win.graph.all_nodes() if isinstance(node, StudioNode)]
    release_previews(nodes)
    for node in nodes:
        win.backend.for_node(node.id).clear_cache()
        win.panels.pop(node.id, None)
    win.graph.clear_session()
    win.graph.undo_stack().clear()
    win._session_path = None
    win._clean_undo_pos = None
    win._remove_autosave()
    win.worker.shutdown()
    # 用例自己可能已调过 close()：重复 close 时撤销栈信号第二次断开会让
    # libpyside 发 RuntimeWarning；清理路径不关心这条告警。
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        win.close()
    app = QtWidgets.QApplication.instance()
    if app is not None:
        app.processEvents()
    shiboken6.delete(win)


@pytest.fixture(scope="session")
def qt_app():
    from PySide6 import QtWidgets

    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture(scope="module")
def settings(qt_app, tmp_path_factory):
    from gif_node_studio.ui.settings_manager import SettingsManager

    tmp = tmp_path_factory.mktemp("settings")
    return SettingsManager(str(tmp / "settings.ini"))


@pytest.fixture(scope="module")
def window(qt_app, settings, tmp_path_factory):
    from gif_node_studio.ui import ui as ui_module

    tmp = tmp_path_factory.mktemp("mainwindow")
    win = ui_module.MainWindow(workspace=str(tmp / "cache"), settings=settings)
    yield win
    cleanup_window(win)


@pytest.fixture()
def make_window(qt_app, tmp_path):
    """函数级工厂：每次调用新建一个 MainWindow（临时 workspace），用例结束统一清理销毁。"""
    from gif_node_studio.ui import ui as ui_module
    from gif_node_studio.ui.settings_manager import SettingsManager

    created = []

    def _make(settings=None):
        tmp = tmp_path / f"win{len(created)}"
        tmp.mkdir(parents=True, exist_ok=True)
        win = ui_module.MainWindow(
            workspace=str(tmp / "cache"),
            settings=settings if settings is not None else SettingsManager(str(tmp / "settings.ini")),
        )
        created.append(win)
        return win

    yield _make
    for win in created:
        cleanup_window(win)
