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


# 单步看门狗超时（秒）：步骤的合法耗时可能很长（如 4K·256 色量化 >120s，
# 见 docs/limitations.md），默认给足余量；超过即视为「疑似卡死」——
# 自动重置运行器并从 failed 路径恢复，避免单线程永久瘫痪。
STEP_WATCHDOG_SECONDS = 300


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
    # 看门狗：单步超时（疑似卡死）时发出；随后自动重置运行器并走 failed 路径，
    # UI 可据此提示「疑似卡死、已恢复」。
    watchdog_timeout = QtCore.Signal(str)

    def __init__(self, parent=None, watchdog_seconds: int = STEP_WATCHDOG_SECONDS) -> None:
        super().__init__(parent)
        self.watchdog_seconds = watchdog_seconds
        self._busy = False
        self._cancel_event = threading.Event()
        # 被弃置（疑似卡死）的旧线程：保留引用防止 QThread 被 GC 销毁，
        # 由 shutdown() 统一尽力退出。
        self._abandoned: list[tuple[QtCore.QThread, _Runner]] = []
        self._watchdog = QtCore.QTimer(self)
        self._watchdog.setSingleShot(True)
        self._watchdog.timeout.connect(self._on_watchdog_timeout)
        self._watchdog_request_id: str | None = None
        self._thread: QtCore.QThread | None = None
        self._runner: _Runner | None = None
        self._connections: list[tuple[Any, Any]] = []
        self._spawn_thread()

    def _spawn_thread(self) -> None:
        """创建并启动新的工作线程 + runner。"""
        self._cancel_event = threading.Event()
        self._runner = _Runner(self._cancel_event)
        # 无父对象的 QThread：被弃置的旧线程需独立存活，不能被父对象级联销毁。
        self._thread = QtCore.QThread()
        self._runner.moveToThread(self._thread)
        connections = [
            (self._runner.succeeded, self._succeeded),
            (self._runner.failed, self._failed),
            (self._runner.cancelled, self._cancelled),
            (self._runner.step_started, self._on_step_started),
            (self._runner.step_succeeded, self.step_succeeded),
            (self._runner.operation_timing, self.operation_timing),
            (self._runner.progress, self.progress),
        ]
        self._connections = list(connections)
        for signal, slot in connections:
            signal.connect(slot)
        self._thread.start()

    def _disconnect_runner(self) -> None:
        """断开旧 runner 的全部转发连接：弃置后其迟到信号不再触发任何回调。"""
        for signal, slot in self._connections:
            try:
                signal.disconnect(slot)
            except RuntimeError:
                pass
        self._connections = []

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
        self._watchdog_request_id = request_id
        self._watchdog.start(self.watchdog_seconds * 1000)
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
        self._watchdog_request_id = request_id
        self._watchdog.start(self.watchdog_seconds * 1000)
        self.started.emit(request_id)
        self._runner.execute_steps.emit(request_id, steps, operation)
        return True

    @QtCore.Slot(str, str)
    def _on_step_started(self, request_id: str, node_id: str) -> None:
        # 单步看门狗：每步开始时重新计时，长计划不会因累计时长而误报。
        self._watchdog.start(self.watchdog_seconds * 1000)
        self.step_started.emit(request_id, node_id)

    @QtCore.Slot()
    def _on_watchdog_timeout(self) -> None:
        """单步超时：认为工作线程疑似卡死（原生调用死锁/崩溃导致无任何信号返回）。

        自动重置运行器（弃置旧线程、busy 复位）并走 failed 路径，使 UI 显示
        失败、节点可重试——把「永久瘫痪」降级为「本次失败」。定位卡死操作请查
        logs/faulthandler.log（见 logging_setup.install_hang_diagnostics）。
        """
        request_id = self._watchdog_request_id or ""
        logger.warning(
            "看门狗超时：运行疑似卡死（request={}，单步 >{}s），自动重置运行器",
            request_id, self.watchdog_seconds,
        )
        self.watchdog_timeout.emit(request_id)
        self._reset_machinery()
        self.failed.emit(
            request_id,
            f"运行超时（疑似卡死，单步超过 {self.watchdog_seconds}s），"
            "已自动重置运行器；logs/faulthandler.log 可定位卡死操作，请重试。",
        )

    def _reset_machinery(self) -> None:
        """弃置疑似卡死的线程并重建运行器；busy 复位，后续提交不再被拒。"""
        self._watchdog.stop()
        self._watchdog_request_id = None
        self._disconnect_runner()
        if self._thread is not None:
            # 旧线程可能正卡在原生调用中：不等待、不销毁，仅保留引用防 GC；
            # 其 job 目录均为随机名，孤儿线程不会污染后续运行。
            self._abandoned.append((self._thread, self._runner))
            try:
                self._thread.quit()  # 卡死时无效，但无妨
            except RuntimeError:
                pass
        self._busy = False
        self._spawn_thread()

    @QtCore.Slot(str, object)
    def _succeeded(self, request_id: str, result: Any) -> None:
        self._watchdog.stop()
        self._busy = False
        self.succeeded.emit(request_id, result)

    @QtCore.Slot(str, str)
    def _failed(self, request_id: str, message: str) -> None:
        self._watchdog.stop()
        self._busy = False
        self.failed.emit(request_id, message)

    @QtCore.Slot(str)
    def _cancelled(self, request_id: str) -> None:
        self._watchdog.stop()
        self._busy = False
        self.cancelled.emit(request_id)

    def shutdown(self) -> None:
        self._watchdog.stop()
        # 弃置线程（卡死遗留）尽力退出：只请求退出，不等待（可能正卡在原生调用）。
        for thread, runner in self._abandoned:
            try:
                if thread.isRunning():
                    thread.quit()
                    thread.wait(1000)
            except RuntimeError:
                pass
        self._abandoned.clear()
        if self._thread is None or not self._thread.isRunning():
            return
        if self._busy:
            # 先请求取消再等待线程退出，避免关闭窗口时无限等待长任务；
            # 若线程已卡死，看门狗超时也会触发 failed，两条路径都能退出等待。
            self._cancel_event.set()
            loop = QtCore.QEventLoop()
            self.succeeded.connect(loop.quit)
            self.failed.connect(loop.quit)
            self.cancelled.connect(loop.quit)
            self.watchdog_timeout.connect(loop.quit)
            loop.exec()
            self.succeeded.disconnect(loop.quit)
            self.failed.disconnect(loop.quit)
            self.cancelled.disconnect(loop.quit)
            self.watchdog_timeout.disconnect(loop.quit)
        self._thread.quit()
        self._thread.wait(5000)

    def __del__(self) -> None:
        try:
            self.shutdown()
        except RuntimeError:
            pass
