from __future__ import annotations

import sys

from PySide6 import QtAsyncio, QtWidgets

from .logging_setup import install_hang_diagnostics, setup_logging
from .ui import MainWindow, apply_theme


def main() -> int:
    # 日志先行：节点执行日志写入软件根目录 logs/app.log（1 MB 覆盖）。
    setup_logging()
    # 卡死诊断（日志先行后安装）：进程挂起 30s 后自动把全部线程的
    # Python 栈转储到 logs/faulthandler.log，用于定位节点运行莫名卡死。
    install_hang_diagnostics()
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    app.setApplicationName("Anime GIF Node Studio")
    app.setOrganizationName("AnimeGifNodeStudio")
    apply_theme(app)
    window = MainWindow()
    window.show()
    # QtAsyncio：asyncio 循环骑在 Qt 事件循环上（生产执行路径由
    # AsyncExecutionWorker 使用）；关窗（quitOnLastWindowClosed）即退出。
    return QtAsyncio.run()
