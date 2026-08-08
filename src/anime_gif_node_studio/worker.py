from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from PySide6 import QtCore

from .logging_setup import logger
from .media_info import describe_output


class ExecutionCancelled(Exception):
    """工作线程内抛出的取消信号：用户点击「停止」后，在下一个进度检查点中断运行。"""


@dataclass(frozen=True)
class TimedResult:
    value: Any
    elapsed_seconds: float
    metadata: dict[str, Any] | None = field(default=None)


class _Runner(QtCore.QObject):
    succeeded = QtCore.Signal(str, object)
    failed = QtCore.Signal(str, str)
    cancelled = QtCore.Signal(str)
    step_started = QtCore.Signal(str, str)
    step_succeeded = QtCore.Signal(str, str, object)
    operation_timing = QtCore.Signal(str, float)
    progress = QtCore.Signal(str, object, str)
    execute = QtCore.Signal(str, object)
    execute_steps = QtCore.Signal(str, object, object)

    def __init__(self, cancel_event: threading.Event) -> None:
        super().__init__()
        self._cancel_event = cancel_event
        self.execute.connect(self._run)
        self.execute_steps.connect(self._run_steps)

    def _check_cancelled(self) -> None:
        """进度检查点：用户请求停止时抛出 ExecutionCancelled，立即中断当前运行。"""
        if self._cancel_event.is_set():
            raise ExecutionCancelled()

    @staticmethod
    def _step_label(step) -> str:
        """步骤的日志标签：节点标题（如 时间截取）+ 具体类名。"""
        node_class = step[1]
        name = getattr(node_class, "NODE_NAME", None) or getattr(node_class, "__name__", str(node_class))
        return f"[{step[0]}] {name}({getattr(node_class, '__name__', type(node_class).__name__)})"

    @QtCore.Slot(str, object)
    def _run(self, request_id: str, operation: Callable[[], Any]) -> None:
        try:
            self._check_cancelled()
            started_at = time.perf_counter()
            logger.info("开始执行（request={}）", request_id)

            def report(fraction: float | None, label: str) -> None:
                self._check_cancelled()
                self.progress.emit(request_id, fraction, label)

            result = operation(report)
            self._check_cancelled()
            # 输出元数据探测（大 GIF 的帧数/时长统计等）在工作线程完成，
            # 避免阻塞 UI；并计入本次运行耗时，使“上次运行耗时”反映真实总时长。
            metadata = describe_output(result)
            elapsed = time.perf_counter() - started_at
            logger.info("执行完成（request={}）耗时={:.3f}s", request_id, elapsed)
            self.operation_timing.emit(request_id, elapsed)
            self.succeeded.emit(request_id, TimedResult(result, elapsed, metadata))
        except ExecutionCancelled:
            logger.warning("执行被取消（request={}）", request_id)
            self.cancelled.emit(request_id)
        except Exception as exc:
            logger.exception("执行失败（request={}）：{}", request_id, exc)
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
            logger.info("开始执行计划（request={}）：共 {} 个节点", request_id, len(steps))
            for step in steps:
                self._check_cancelled()
                node_id = step[0]
                label = self._step_label(step)
                params = step[2]
                self.step_started.emit(request_id, node_id)
                started_at = time.perf_counter()
                logger.info("节点开始执行 {} params={}", label, params)

                def report(fraction: float | None, label: str) -> None:
                    self._check_cancelled()
                    self.progress.emit(request_id, fraction, label)

                result = operation(step, produced, report)
                produced[node_id] = result
                self._check_cancelled()
                # 元数据在工作线程计算并计入耗时（见 _run 注释）。
                metadata = describe_output(result)
                elapsed = time.perf_counter() - started_at
                logger.info("节点执行完成 {} 耗时={:.3f}s", label, elapsed)
                self.step_succeeded.emit(request_id, node_id, TimedResult(result, elapsed, metadata))
            logger.info("执行计划完成（request={}）：{} 个节点全部成功", request_id, len(steps))
            self.succeeded.emit(request_id, produced)
        except ExecutionCancelled:
            logger.warning("执行计划被取消（request={}）", request_id)
            self.cancelled.emit(request_id)
        except Exception as exc:
            logger.exception("执行计划失败（request={}）：{}", request_id, exc)
            self.failed.emit(request_id, str(exc))


class ExecutionWorker(QtCore.QObject):
    started = QtCore.Signal(str)
    succeeded = QtCore.Signal(str, object)
    failed = QtCore.Signal(str, str)
    cancelled = QtCore.Signal(str)
    rejected = QtCore.Signal(str)
    step_started = QtCore.Signal(str, str)
    step_succeeded = QtCore.Signal(str, str, object)
    operation_timing = QtCore.Signal(str, float)
    progress = QtCore.Signal(str, object, str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._busy = False
        self._cancel_event = threading.Event()
        self._thread = QtCore.QThread(self)
        self._runner = _Runner(self._cancel_event)
        self._runner.moveToThread(self._thread)
        self._runner.succeeded.connect(self._succeeded)
        self._runner.failed.connect(self._failed)
        self._runner.cancelled.connect(self._cancelled)
        self._runner.step_started.connect(self.step_started)
        self._runner.step_succeeded.connect(self.step_succeeded)
        self._runner.operation_timing.connect(self.operation_timing)
        self._runner.progress.connect(self.progress)
        self._thread.start()

    @property
    def busy(self) -> bool:
        return self._busy

    def cancel(self) -> None:
        """请求立即停止当前运行：工作线程在下一个进度检查点抛出
        ``ExecutionCancelled`` 并发出 ``cancelled`` 信号。"""
        self._cancel_event.set()

    def submit(self, request_id: str, operation: Callable[[], Any]) -> bool:
        if self._busy:
            self.rejected.emit(request_id)
            return False
        self._busy = True
        self._cancel_event.clear()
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
        self._cancel_event.clear()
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

    @QtCore.Slot(str)
    def _cancelled(self, request_id: str) -> None:
        self._busy = False
        self.cancelled.emit(request_id)

    def shutdown(self) -> None:
        if not self._thread.isRunning():
            return
        if self._busy:
            # 先请求取消再等待线程退出，避免关闭窗口时无限等待长任务。
            self._cancel_event.set()
            loop = QtCore.QEventLoop()
            self.succeeded.connect(loop.quit)
            self.failed.connect(loop.quit)
            self.cancelled.connect(loop.quit)
            loop.exec()
            self.succeeded.disconnect(loop.quit)
            self.failed.disconnect(loop.quit)
            self.cancelled.disconnect(loop.quit)
        self._thread.quit()
        self._thread.wait(5000)

    def __del__(self) -> None:
        try:
            self.shutdown()
        except RuntimeError:
            pass
