import threading
import time

from PySide6 import QtCore

from anime_gif_node_studio.worker import ExecutionWorker


def test_execution_worker_runs_callable_off_gui_thread(qtbot):
    worker = ExecutionWorker()
    qtbot.addWidget if False else None
    gui_thread = threading.get_ident()
    seen = {}
    def operation():
        seen["thread"] = threading.get_ident()
        return "ok"
    with qtbot.waitSignal(worker.succeeded, timeout=2000) as signal:
        worker.submit("request-1", operation)
    assert signal.args[0] == "request-1"
    assert signal.args[1] == "ok"
    assert seen["thread"] != gui_thread
    worker.shutdown()


def test_worker_rejects_overlapping_request(qtbot):
    worker = ExecutionWorker()
    blocker = threading.Event()
    worker.submit("first", lambda: blocker.wait(1))
    with qtbot.waitSignal(worker.rejected, timeout=1000) as signal:
        worker.submit("second", lambda: None)
    assert signal.args == ["second"]
    blocker.set()
    with qtbot.waitSignal(worker.succeeded, timeout=2000):
        pass
    worker.shutdown()


def test_worker_reports_exception(qtbot):
    worker = ExecutionWorker()
    with qtbot.waitSignal(worker.failed, timeout=2000) as signal:
        worker.submit("bad", lambda: (_ for _ in ()).throw(ValueError("boom")))
    assert signal.args[0] == "bad"
    assert "boom" in signal.args[1]
    worker.shutdown()
