"""异步执行 worker（async_worker.AsyncExecutionWorker）看门狗与取消回归测试。

- 假卡死步骤（忽略取消、2s 才返回）在单步超时后被放弃：``watchdog_timeout``
  信号触发 → ``failed`` 路径 → busy 复位 → 可再次成功运行（被弃置的线程是
  守护线程，不阻塞进程退出）。
- 取消：运行中 ``cancel()`` → ``cancelled`` 信号 + busy 复位。
- 多步骤：``step_succeeded`` 逐步同步发出，顺序正确；总时长超限但每步未
  超时不误报（看门狗按步计时）。
"""

from __future__ import annotations

import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtCore, QtWidgets

from anime_gif_node_studio.async_worker import AsyncExecutionWorker


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app
    app.processEvents()


def _pump_until(qapp, predicate, timeout_ms=10000):
    """泵动 Qt 事件循环（同时驱动 QAsyncioEventLoop）直到谓词为真。"""
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        qapp.processEvents()
        QtCore.QThread.msleep(20)
        qapp.processEvents()
        if predicate():
            return True
    return False


_STUCK_RELEASE = threading.Event()


def _stuck_op(step, produced, report):
    _STUCK_RELEASE.wait(2.0)  # 模拟原生死锁：忽略取消、2s 后返回
    return "unreachable"


def test_watchdog_timeout_recovers(qapp):
    """假卡死步骤触发看门狗 → watchdog_timeout + failed → busy 复位 → 可再次运行。"""
    worker = AsyncExecutionWorker(step_timeout=0.3)
    outcomes = []
    worker.failed.connect(lambda rid, msg: outcomes.append(("failed", rid, msg)))
    worker.watchdog_timeout.connect(lambda rid: outcomes.append(("watchdog", rid)))

    assert worker.submit_steps("run-stuck", [("n1", object, {}, [])], _stuck_op) is True
    assert worker.busy
    assert _pump_until(qapp, lambda: any(tag == "watchdog" for tag, *_ in outcomes), timeout_ms=10000), "看门狗未触发"
    assert worker.busy is False, "超时后 busy 必须复位"
    assert any(tag == "failed" for tag, *_ in outcomes)

    # 弃置线程仍在后台（守护线程，2s 后自行结束），不阻塞；可再次成功运行
    ok = []
    worker.succeeded.connect(lambda rid, res: ok.append((rid, res)))
    assert worker.submit_steps("run-ok", [("n2", object, {}, [])], lambda step, produced, report: "done") is True
    assert _pump_until(qapp, lambda: bool(ok), timeout_ms=10000)
    assert ok[0][0] == "run-ok"
    assert worker.busy is False
    worker.shutdown()


def test_cancel_interrupts_and_clears_busy(qapp):
    """运行中 cancel() → 协作检查点中断 → cancelled 信号 + busy 复位。"""
    worker = AsyncExecutionWorker()
    outcomes = []
    worker.cancelled.connect(lambda rid: outcomes.append(("cancelled", rid)))

    def long_op(step, produced, report):
        for index in range(100000):
            report(index / 100000, "长任务")
            time.sleep(0.001)
        return {"done": True}

    assert worker.submit_steps("req", [("n1", object, {}, [])], long_op)
    time.sleep(0.3)
    assert worker.busy
    worker.cancel()
    assert _pump_until(qapp, lambda: not worker.busy, timeout_ms=10000)
    assert any(tag == "cancelled" for tag, *_ in outcomes)
    assert worker.busy is False
    worker.shutdown()


def test_steps_committed_in_order_and_per_step_watchdog(qapp):
    """多步骤：逐步同步提交、顺序正确；看门狗按步计时不误报。"""
    worker = AsyncExecutionWorker(step_timeout=1)  # 单步阈值 1s
    committed = []
    fired = []
    worker.step_succeeded.connect(
        lambda rid, node_id, timed: committed.append((node_id, timed.value))
    )
    worker.watchdog_timeout.connect(lambda rid: fired.append(rid))

    def op(step, produced, report):
        time.sleep(0.6)  # 每步 0.6s < 1s；两步合计 1.2s > 1s（不按步重置必误报）
        return step[0]

    steps = [("a", object, {}, []), ("b", object, {}, [])]
    assert worker.submit_steps("run-slow", steps, op) is True
    assert _pump_until(qapp, lambda: not worker.busy, timeout_ms=10000)
    assert [node_id for node_id, _ in committed] == ["a", "b"], "提交顺序应正确"
    assert not fired, "每步未超时不应触发看门狗"
    worker.shutdown()
