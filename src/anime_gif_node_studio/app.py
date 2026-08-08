from __future__ import annotations

import sys

from PySide6 import QtWidgets

from .logging_setup import setup_logging
from .ui import MainWindow, apply_theme


def main() -> int:
    # 日志先行：节点执行日志写入软件根目录 logs/app.log（1 MB 覆盖）。
    setup_logging()
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    app.setApplicationName("Anime GIF Node Studio")
    app.setOrganizationName("AnimeGifNodeStudio")
    apply_theme(app)
    window = MainWindow()
    window.show()
    return app.exec()
