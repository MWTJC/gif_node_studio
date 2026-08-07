from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from PySide6 import QtCore

from .media_info import describe_output


@dataclass(frozen=True)
class TimedResult:
    value: Any
    elapsed_seconds: float
    metadata: dict[str, Any] | None = field(default=None)


class _Runner(QtCore.QObject):
    succeeded = QtCore.Signal(str, object)
    failed = QtCore.Signal(str, str)
    step_started = QtCore.Signal(str, str)
    step_succeeded = QtCore.Signal(str, str, object)
    operation_timing = QtCore.Signal(str, float)
    progress = QtCore.Signal(str, object, str)
    execute = QtCore.Signal(str, object)
    execute_steps = QtCore.Signal(str, object, object)

    def __init__(self) -> None:
        super().__init__()
        self.execute.connect(self._run)
        self.execute_steps.connect(self._run_steps)

    @QtCore.Slot(str, object)
    def _run(self, request_id: str, operation: Callable[[], Any]) -> None:
        try:
            started_at = time.perf_counter()

            def report(fraction: float | None, label: str) -> None:
                self.progress.emit(request_id, fraction, label)

            result = operation(report)
            # 输出元数据探测（大 GIF 的帧数/时长统计等）在工作线程完成，
            # 避免阻塞 UI；并计入本次运行耗时，使“上次运行耗时”反映真实总时长。
            metadata = describe_output(result)
            elapsed = time.perf_counter() - started_at
            self.operation_timing.emit(request_id, elapsed)
            self.succeeded.emit(request_id, TimedResult(result, elapsed, metadata))
        except Exception as exc:
            self.failed.emit(request_id, str(exc))

    @QtCore.Slot(str, object, object)
    def _run_steps(
        self,
        request_id: str,
        steps: list[Any],
        operation: Callable[[Any, dict[str, Any]], Any],
    ) -> None:
        """Execute a plan sequentially and publish each materialized result."""
        produced: dict[str, Any] = {}
        try:
            for step in steps:
                node_id = step[0]
                self.step_started.emit(request_id, node_id)
                started_at = time.perf_counter()

                def report(fraction: float | None, label: str) -> None:
                    self.progress.emit(request_id, fraction, label)

                result = operation(step, produced, report)
                produced[node_id] = result
                # 元数据在工作线程计算并计入耗时（见 _run 注释）。
                metadata = describe_output(result)
                elapsed = time.perf_counter() - started_at
                self.step_succeeded.emit(request_id, node_id, TimedResult(result, elapsed, metadata))
            self.succeeded.emit(request_id, produced)
        except Exception as exc:
            self.failed.emit(request_id, str(exc))


class ExecutionWorker(QtCore.QObject):
    started = QtCore.Signal(str)
    succeeded = QtCore.Signal(str, object)
    failed = QtCore.Signal(str, str)
    rejected = QtCore.Signal(str)
    step_started = QtCore.Signal(str, str)
    step_succeeded = QtCore.Signal(str, str, object)
    operation_timing = QtCore.Signal(str, float)
    progress = QtCore.Signal(str, object, str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._busy = False
        self._thread = QtCore.QThread(self)
        self._runner = _Runner()
        self._runner.moveToThread(self._thread)
        self._runner.succeeded.connect(self._succeeded)
        self._runner.failed.connect(self._failed)
        self._runner.step_started.connect(self.step_started)
        self._runner.step_succeeded.connect(self.step_succeeded)
        self._runner.operation_timing.connect(self.operation_timing)
        self._runner.progress.connect(self.progress)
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

    def submit_steps(
        self,
        request_id: str,
        steps: list[Any],
        operation: Callable[[Any, dict[str, Any]], Any],
    ) -> bool:
        """Submit a sequential plan whose results are observable step by step."""
        if self._busy:
            self.rejected.emit(request_id)
            return False
        self._busy = True
        self.started.emit(request_id)
        self._runner.execute_steps.emit(request_id, steps, operation)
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
        if self._busy:
            loop = QtCore.QEventLoop()
            self.succeeded.connect(loop.quit)
            self.failed.connect(loop.quit)
            loop.exec()
            self.succeeded.disconnect(loop.quit)
            self.failed.disconnect(loop.quit)
        self._thread.quit()
        self._thread.wait(5000)

    def __del__(self) -> None:
        try:
            self.shutdown()
        except RuntimeError:
            pass
