from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6 import QtCore


class _Runner(QtCore.QObject):
    succeeded = QtCore.Signal(str, object)
    failed = QtCore.Signal(str, str)
    execute = QtCore.Signal(str, object)

    def __init__(self) -> None:
        super().__init__()
        self.execute.connect(self._run)

    @QtCore.Slot(str, object)
    def _run(self, request_id: str, operation: Callable[[], Any]) -> None:
        try:
            self.succeeded.emit(request_id, operation())
        except Exception as exc:
            self.failed.emit(request_id, str(exc))


class ExecutionWorker(QtCore.QObject):
    started = QtCore.Signal(str)
    succeeded = QtCore.Signal(str, object)
    failed = QtCore.Signal(str, str)
    rejected = QtCore.Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._busy = False
        self._thread = QtCore.QThread(self)
        self._runner = _Runner()
        self._runner.moveToThread(self._thread)
        self._runner.succeeded.connect(self._succeeded)
        self._runner.failed.connect(self._failed)
        self._thread.start()

    @property
    def busy(self) -> bool:
        return self._busy

    def submit(self, request_id: str, operation: Callable[[], Any]) -> bool:
        if self._busy:
            self.rejected.emit(request_id)
            return False
        self._busy = True
        self.started.emit(request_id)
        self._runner.execute.emit(request_id, operation)
        return True

    @QtCore.Slot(str, object)
    def _succeeded(self, request_id: str, result: Any) -> None:
        self._busy = False
        self.succeeded.emit(request_id, result)

    @QtCore.Slot(str, str)
    def _failed(self, request_id: str, message: str) -> None:
        self._busy = False
        self.failed.emit(request_id, message)

    def shutdown(self) -> None:
        if not self._thread.isRunning():
            return
        self._thread.quit()
        self._thread.wait(5000)

    def __del__(self) -> None:
        try:
            self.shutdown()
        except RuntimeError:
            pass
