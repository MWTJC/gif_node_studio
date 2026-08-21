from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from PySide6 import QtAsyncio, QtWidgets, QtCore, QtGui

from .core.logging_setup import install_hang_diagnostics, setup_logging
from .core.paths import APP_NAME, ORG_NAME
from .ui.settings_manager import SettingsManager
from .ui.theme import apply_theme
from .ui.ui import MainWindow
# rcc 生成的资源模块（pyside6-rcc，app 图标等）：包内相对导入兼容开发运行
# （python -m anime_gif_node_studio）与 Nuitka 打包；__main__.py 里
# --include-data-files=img_resource_rc.py=./ 指令保留，打包端即使走顶层
# 拷贝也无冲突。
from . import img_resource_rc


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    # 自检模式（--test）：与生产启动走完全相同的初始化路径（日志、卡死诊断、
    # QApplication、主题、MainWindow 全构造——节点注册表、全部 UI 构建、设置
    # 恢复、ImageMagick 运行时探测），初始化完毕后打印 SMOKE_OK 并以 0 退出；
    # 任何未捕获异常向上抛出，进程以非 0 退出。自检用临时工作区与设置文件，
    # 不触碰真实 cache/ 与 settings.ini。这是验证「程序可运行」的唯一自动化
    # 手段（tests/test_selftest.py 子进程调用），功能与 UI 细节见 docs/ 文档。
    selftest = "--test" in argv
    if selftest:
        argv = [arg for arg in argv if arg != "--test"]
    # 日志先行：节点执行日志写入用户数据目录 logs/app.log（1 MB 覆盖）。
    setup_logging()
    # 卡死诊断（日志先行后安装）：进程挂起 30s 后自动把全部线程的
    # Python 栈转储到 logs/faulthandler.log，用于定位节点运行莫名卡死。
    install_hang_diagnostics()
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORG_NAME)
    apply_theme(app)
    if selftest:
        tmp = Path(tempfile.mkdtemp(prefix="agif_selftest_"))
        window = MainWindow(
            workspace=str(tmp / "cache"),
            settings=SettingsManager(str(tmp / "settings.ini")),
        )
        window.show()
        window.worker.shutdown()
        print("SMOKE_OK: initialization complete", flush=True)
        return 0
    window = MainWindow()
    icon = QtGui.QIcon()
    icon.addFile(u":/ico/app_icon.ico", QtCore.QSize(), QtGui.QIcon.Mode.Normal, QtGui.QIcon.State.Off)
    window.setWindowIcon(icon)
    window.show()
    # QtAsyncio：asyncio 循环骑在 Qt 事件循环上（生产执行路径由
    # AsyncExecutionWorker 使用）；关窗（quitOnLastWindowClosed）即退出。
    return QtAsyncio.run()
