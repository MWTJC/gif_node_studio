"""测试基建契约（ADR-0177）：GUI 脚手架集中在 conftest，窗口销毁走 cleanup_window。

覆盖：
- conftest 暴露共享 fixture：``qt_app`` / ``settings`` / ``window`` / ``make_window`` 与
  ``cleanup_window``；``qt_app`` 是进程内唯一 QApplication；
- 测试模块不自建 ``qt_app`` fixture、不直接构造 ``MainWindow(...)``（脚手架只在
  ``tests/conftest.py`` 一处）；违反时列出文件与原因；
- ``cleanup_window`` 真的删除 C++ 对象（``shiboken6.isValid`` → False），且对已删对象
  幂等（可重复调用不抛异常）。

QApplication 由 conftest 的 ``qt_app`` 提供（offscreen）。
"""
from __future__ import annotations

import ast
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytestmark = pytest.mark.decision("177")

TESTS_DIR = Path(__file__).resolve().parent


def test_conftest_exposes_shared_gui_fixtures():
    import conftest

    for name in ("qt_app", "settings", "window", "make_window"):
        assert callable(getattr(conftest, name, None)), f"conftest 缺少共享 GUI fixture：{name}"
    assert callable(getattr(conftest, "cleanup_window", None)), "conftest 缺少 cleanup_window"


def test_qt_app_is_process_singleton(qt_app):
    from PySide6 import QtWidgets

    assert isinstance(qt_app, QtWidgets.QApplication)
    assert QtWidgets.QApplication.instance() is qt_app


def _calls_main_window(tree: ast.AST) -> bool:
    """AST 层面找 ``MainWindow(...)`` 调用（字符串里提到不算）。"""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
        if name == "MainWindow":
            return True
    return False


def test_test_modules_do_not_hand_roll_gui_scaffolding():
    offenders = []
    for path in sorted(TESTS_DIR.glob("test_*.py")):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == "qt_app":
                offenders.append(f"{path.name}: 自建 qt_app fixture")
        if _calls_main_window(tree):
            offenders.append(f"{path.name}: 直接构造 MainWindow")
    assert not offenders, (
        "GUI 脚手架应只用 tests/conftest.py 的共享 fixture（ADR-0177）：" + "; ".join(offenders)
    )


def test_cleanup_window_deletes_cpp_object_and_is_idempotent(make_window):
    import shiboken6

    from conftest import cleanup_window

    window = make_window()
    assert shiboken6.isValid(window)
    cleanup_window(window)
    assert not shiboken6.isValid(window), "cleanup_window 应删除 MainWindow 的 C++ 对象"
    cleanup_window(window)  # 幂等：对已删除的 C++ 对象不抛异常
