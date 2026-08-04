from __future__ import annotations

import sys

from PySide6 import QtWidgets

from .ui import MainWindow, apply_theme


def main() -> int:
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    app.setApplicationName("Anime GIF Node Studio")
    app.setOrganizationName("AnimeGifNodeStudio")
    apply_theme(app)
    window = MainWindow()
    window.show()
    return app.exec()
