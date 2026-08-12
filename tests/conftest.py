"""测试环境：创建 QApplication 并安装 QAsyncioEventLoop 为当前事件循环。

生产环境由 app.py 的 ``QtAsyncio.run()`` 提供**运行中**的 QAsyncioEventLoop；
测试环境没有 run()，这里把它安装为当前事件循环即可——QAsyncioEventLoop 的
``call_soon`` 走 ``QTimer.singleShot(0, …)``，现有测试的
``processEvents()`` / ``QEventLoop.exec()`` / pump 循环会泵动它，使
``AsyncExecutionWorker`` 的任务照常推进，**既有测试无需改造**。

防御污染：``asyncio.run()``（如 test_async_proto 的纯逻辑场景）结束时会把
当前事件循环清成 None；函数级 autouse fixture 在每个测试前**重新安装**循环，
即使前面测试清掉了也不影响后续。
"""

from __future__ import annotations

import asyncio
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtWidgets
from PySide6.QtAsyncio.events import QAsyncioEventLoop


@pytest.fixture(scope="session")
def qasync_event_loop():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    loop = QAsyncioEventLoop(app)
    yield loop
    loop.close()


@pytest.fixture(autouse=True)
def _qasync_current_loop(qasync_event_loop):
    asyncio.set_event_loop(qasync_event_loop)
    yield
