"""未预期异常的提示弹窗（用户需求：报错必须有提示，不能只写日志）。

分层约定：``core`` 不认识 Qt，因此 ``core.logging_setup`` 只暴露
``set_exception_notifier`` 钩子；本模块提供**弹窗实现**，由 ``MainWindow``
注册进去。两处触发点：

1. **全局钩子**（``sys.excepthook``）：Qt 槽 / 事件回调里漏出的异常；
2. **动作兜底**（``MainWindow._guard_action``）：菜单/工具栏动作抛出的异常
   （先记日志再弹窗，避免整次点击静默失败）。

设计要点：

- **只在 GUI 线程弹**：Qt 控件不能跨线程访问，后台线程的异常只写日志；
- **重入保护**：弹窗期间再抛异常不再嵌套弹窗（否则异常风暴会卡死界面）；
- **可复制**：完整 traceback 进 ``setDetailedText``，正文给「类型: 消息」+
  日志路径，用户能直接贴给开发者。
"""

from __future__ import annotations

import traceback

from loguru import logger

from ..core.logging_setup import logs_dir

# 弹窗进行中标志（重入保护：异常风暴时不再嵌套弹窗）
_showing = False


def report_exception(exc: BaseException, *, parent=None, context: str | None = None) -> bool:
    """弹出错误提示框；返回是否真的弹了（非 GUI 线程/无 QApplication 时返回 False）。

    Args:
        exc: 待报告的异常（用其类型、消息与 traceback）。
        parent: 父窗口（None 时用当前活动窗口）。
        context: 面向用户的动作描述，如 ``"「智能布局」执行失败"``。
    """
    global _showing
    try:
        from PySide6 import QtCore, QtWidgets
    except Exception:  # pragma: no cover - Qt 缺失时无从弹窗
        return False
    app = QtWidgets.QApplication.instance()
    if app is None:
        return False
    if QtCore.QThread.currentThread() is not app.thread():
        return False  # 后台线程：只记日志
    if getattr(app, "closingDown", lambda: False)():
        return False  # 进程退出途中不再弹窗（否则关窗会被对话框卡住）
    if _showing:
        return False

    _showing = True
    try:
        box = QtWidgets.QMessageBox(parent if parent is not None else QtWidgets.QApplication.activeWindow())
        box.setIcon(QtWidgets.QMessageBox.Icon.Critical)
        box.setWindowTitle("程序出错")
        head = context or "操作未能完成"
        box.setText(f"{head}\n\n{type(exc).__name__}: {exc}")
        box.setInformativeText(f"详细信息已写入日志：\n{logs_dir() / 'app.log'}")
        box.setDetailedText("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
        box.setStandardButtons(QtWidgets.QMessageBox.StandardButton.Ok)
        box.exec()
        return True
    except Exception:  # pragma: no cover - 弹窗自身失败不影响主流程
        return False
    finally:
        _showing = False


def guard_action(handler, *, label: str, key: str = "", parent=None):
    """把一个动作处理函数包成「异常兜底」版本（保持 ``*args/**kwargs`` 签名）。

    动作是用户点一下就会触发的入口，异常不能只落日志：记日志 + 弹窗，
    并返回 ``None``（与动作普遍无返回值的约定一致）。
    """
    def _guarded(*args, **kwargs):
        try:
            return handler(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - 动作边界必须全兜
            logger.exception("动作 {} 执行失败", key or label)
            report_exception(exc, parent=parent, context=f"「{label}」执行失败")
            return None

    _guarded.__name__ = getattr(handler, "__name__", key or label)
    _guarded.__doc__ = getattr(handler, "__doc__", None)
    return _guarded
