"""MainWindow 执行计划/运行/进度/自动模式 mixin。"""

from __future__ import annotations

import time

from PySide6 import QtWidgets

from ..core.domain import AnalysisResult, MultiOutput, SequenceArtifact
from ..media.media_info import describe_output, format_bytes
from ..nodes.definitions import PortType
from ..nodes.node_base import StudioNode
from ..runner.async_worker import TimedResult


class MainWindowExecutionMixin:
    """执行/运行/进度（MainWindow 的一部分）。"""

    def _on_unstable_detected(self, marker: str) -> None:
        """faulthandler 检测到疑似卡死（GUI 线程，经信号排队执行）。

        显示常驻红色警告并提示立即保存；软件恢复响应（下次运行成功/保存
        方案）后自动隐藏。
        """
        self._unstable_warning.show()
        self.statusBar().showMessage("检测到软件不稳定，请立即保存节点方案！")

    # --- 执行进度（左侧节点库底部共用进度条） ---



    def _on_progress(self, request_id, fraction, label):
        """进度回调：fraction 为 None 时进度条走不确定动画、文本进独立标签。

        （QProgressBar 在 range(0,0) 忙模式下 text() 恒为空，label 无法
        显示，故文本统一由 progress_label 承载，进度条只负责百分比/动画。）
        """
        text = label or "处理中"
        if fraction is None:
            self.progress_bar.setRange(0, 0)
        else:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(round(max(0.0, min(1.0, fraction)) * 100))
        self.progress_label.setText(text)
        self.progress_bar.setVisible(True)
        self.progress_label.setVisible(True)



    def _show_progress_indeterminate(self, label="运行中…"):
        self.progress_bar.setRange(0, 0)
        self.progress_label.setText(label)
        self.progress_bar.setVisible(True)
        self.progress_label.setVisible(True)



    def _hide_progress(self):
        self.progress_bar.setVisible(False)
        self.progress_label.setVisible(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)

    # --- 动作构建（单 action 管理器）：定义唯一源头在 actions.py ---
    # 画布菜单 / 节点菜单 / 顶栏都只消费 actions.ACTIONS 里的定义；
    # 命令函数统一接受 graph 参数（GraphAction.executed 发出 graph），
    # MainWindow 方法统一 *_args 兼容工具栏无参 triggered。



    def _downstream(self, node):
        result, queue = [], [node]
        while queue:
            current = queue.pop(0)
            if current in result: continue
            result.append(current)
            for nodes in current.connected_output_nodes().values(): queue.extend(nodes)
        return result



    def _mark_dirty(self, node):
        for current in self._downstream(node):
            current.revision += 1
            current.dirty = True
            current.set_status("dirty")



    def _on_port_connected(self, input_port, output_port):
        """连线建立后立即校验端口类型：不符则撤销连线并提示非法连接。"""
        mismatch = self._connection_type_mismatch(input_port, output_port)
        if mismatch is not None:
            try:
                input_port.disconnect_from(output_port, push_undo=False, emit_signal=False)
            except Exception:
                pass
            QtWidgets.QMessageBox.warning(self, "非法连接", mismatch)
            return
        self._on_connection_changed(input_port, output_port)



    def _on_connection_changed(self, input_port, _output_port):
        target = input_port.node(); self._mark_dirty(target)
        self._session_dirty = True
        if self.auto_mode: self._request_auto_run(target)



    def _on_auto_toggled(self, enabled: bool) -> None:
        self.auto_mode = enabled
        if not enabled:
            self._auto_pending.clear()
            self._auto_timer.stop()
        else:
            # # 手动启用自动模式时，立即开始自动运行：把全部脏节点的链末端排队。
            # self._queue_dirty_runs()  # 当存在多条独立链路时，也不该全部都运行，先注释掉
            pass



    def _queue_dirty_runs(self) -> None:
        dirty = {n for n in self.graph.all_nodes() if isinstance(n, StudioNode) and n.dirty}
        sinks = [
            n for n in dirty
            if not any(d in dirty for d in self._downstream(n) if d is not n)
        ]
        for sink in sinks:
            self._request_auto_run(sink)



    def _request_auto_run(self, node) -> None:
        """自动模式运行请求：合并为待执行节点队列，按全局限频稍后执行。"""
        if not self.auto_mode:
            return
        if node not in self._auto_pending:
            self._auto_pending.append(node)
        self._auto_timer.start(round(self.AUTO_MIN_INTERVAL * 1000))



    def _arm_next_auto(self) -> None:
        if self._auto_pending:
            self._auto_timer.start(round(self.AUTO_MIN_INTERVAL * 1000))



    def _auto_can_run(self, node) -> bool:
        """自动模式下可运行判定：执行链中任何脏节点声明了输入端口却无连线则跳过
        （例如其上游节点被删除），避免自动运行误报“节点无输入”。"""
        for current in self._ancestors(node):
            if not current.dirty:
                continue
            if current.definition.inputs and not any(p.connected_ports() for p in current.input_ports()):
                return False
        return True



    def _flush_auto_run(self) -> None:
        """限频执行挂起的自动模式运行；仅重算到当前调整的节点为止。"""
        if not self.auto_mode:
            self._auto_pending.clear()
            return
        if not self._auto_pending:
            return
        if self.worker.busy:
            self._auto_timer.start(60)
            return
        node = self._auto_pending[0]
        if not self._auto_can_run(node):
            # 输入已断开：跳过本次自动运行，等待重新连线后再触发。
            self._auto_pending.pop(0)
            self._arm_next_auto()
            return
        wait = self._auto_last_run + self.AUTO_MIN_INTERVAL - time.monotonic()
        if wait > 0:
            self._auto_timer.start(round(wait * 1000) + 1)
            return
        self._auto_last_run = time.monotonic()
        self._auto_pending.pop(0)
        self._arm_next_auto()
        self.run_to(node)



    def _ancestors(self, node):
        order, seen = [], set()
        def visit(current):
            if current.id in seen: return
            seen.add(current.id)
            for nodes in current.connected_input_nodes().values():
                for parent in nodes: visit(parent)
            order.append(current)
        visit(node); return order



    def run_to(self, node, *, clear_preview: bool = False):
        if self.worker.busy: self.statusBar().showMessage("已有任务运行中"); return
        order = [current for current in self._ancestors(node) if current.dirty]
        if not order: node.panel.show_preview(self.preview_path_for_node(node)); return
        request_id = node.id
        try:
            plan = self._execution_plan(order)
        except ValueError as exc:
            self.statusBar().showMessage(f"无法运行：{exc}")
            if not self.auto_mode:
                # 手动运行时计划校验失败（如端口类型不符）弹窗提示；
                # 自动模式下不弹窗、不关闭自动模式（改善用户注意力体验）。
                QtWidgets.QMessageBox.critical(self, "无法运行", str(exc))
            return
        if clear_preview:
            # 手动点击运行时先清空预览框，避免旧结果在执行期间残留。
            for current in order:
                current.panel.release_preview()
        self.active_request = (request_id, order, node)
        self.active_revisions = {current.id: current.revision for current in order}
        # 缓存大小上限在提交前（UI 线程）读取一次，工作线程不再触碰 QSettings。
        self._active_cache_limit_bytes = self.settings.cache_limit_mb() * 1024 * 1024
        for current in order:
            current.set_status("running" if current is order[0] else "dirty", "排队" if current is not order[0] else "")
        self.worker.submit_steps(request_id, plan, self._execute_step)



    def _execution_plan(self, order):
        planned_ids = {node.id for node in order}
        plan = []
        for current in order:
            params = dict(current.params)
            upstream = []
            for input_port in current.input_ports():
                connected = list(input_port.connected_ports())
                if not connected:
                    # 未连接的输入端口生成占位条目：多输入节点（如 RGBA 通道合并
                    # 的透明度通道可空）必须能区分「未连接」与「连接了空值」——
                    # 占位条目在 _execute_step 里解析为 None 输入。
                    upstream.append(("none", None, ""))
                    continue
                for output_port in connected:
                    mismatch = self._connection_type_mismatch(input_port, output_port)
                    if mismatch is not None:
                        raise ValueError(mismatch)
                    node = output_port.node()
                    # 记录上游输出端口名：多输出节点（如 RGBA 通道分离）按端口名
                    # 取出对应值；单输出节点输出端口名无影响（值即整个产物）。
                    source = ("planned", node.id) if node.id in planned_ids else ("value", node.output_data)
                    upstream.append((*source, output_port.name()))
            plan.append((current.id, type(current), params, upstream))
        return plan

    # --- 端口类型校验 ---

    @staticmethod


    @staticmethod
    def _port_type_of(node, port_name: str, *, is_input: bool):
        if not isinstance(node, StudioNode):
            return None
        ports = node.definition.inputs if is_input else node.definition.outputs
        for port in ports:
            if port.name == port_name:
                return port.type
        return None

    @staticmethod


    @staticmethod
    def _port_type_label(port_type) -> str:
        return {
            PortType.MANIFEST: "格式化清单",
            PortType.SEQUENCE: "序列图片",
        }.get(port_type, str(port_type))



    def _connection_type_mismatch(self, input_port, output_port):
        """返回端口类型不符的描述；类型匹配时返回 None。"""
        expected = self._port_type_of(input_port.node(), input_port.name(), is_input=True)
        actual = self._port_type_of(output_port.node(), output_port.name(), is_input=False)
        if expected is None or actual is None or expected == actual:
            return None
        return (
            "非法连接：{out_name} -> {in_name}"
        ).format(
            target=input_port.node().NODE_NAME,
            in_name=input_port.name(),
            expected=self._port_type_label(expected),
            source=output_port.node().NODE_NAME,
            out_name=output_port.name(),
            actual=self._port_type_label(actual),
        )



    def _execute_step(self, step, produced, progress):
        node_id, node_class, params, upstream = step
        inputs = []
        for entry in upstream:
            source_kind, value, port_name = entry
            if source_kind == "none":
                # 未连接的输入端口占位：解析为 None（多输入节点据此判断可空输入）。
                inputs.append(None)
                continue
            result = produced[value] if source_kind == "planned" else value
            if isinstance(result, MultiOutput) and port_name:
                # 多输出节点（RGBA 通道分离）：按上游输出端口名取出对应通道。
                inputs.append(result.ports.get(port_name))
            else:
                inputs.append(result)
        backend = self.backend.for_node(node_id, progress_callback=progress)
        # 节点由脏状态重新运行：捕获上一次运行留下的缓存，成功后删除
        # （新产物的 job 目录均为随机名，不会与旧缓存冲突）。
        snapshot = backend.snapshot_workspace()
        result = node_class.execute(inputs, params, backend)
        # 保留被本次运行原地覆盖的固定文件/目录（导出型节点声明的 CACHE_FILENAME，
        # 如 gif 合成节点的 preview.gif、PNG 输出节点的 preview_frames/）；
        # 删除失败（如 Windows 上文件被占用）不中断运行，留待下次清理。
        cache_name = getattr(node_class, "CACHE_FILENAME", None)
        keep = {backend.workspace / cache_name} if cache_name else set()
        backend.clear_previous_run(snapshot, keep)
        # 缓存总量超限时自动淘汰最旧中间缓存（保留各节点最新结果与导出固定缓存）；
        # 限额在提交时已由 UI 线程读入，工作线程只读这个值。
        limit_bytes = getattr(self, "_active_cache_limit_bytes", None)
        if limit_bytes is not None:
            freed, removed = backend.enforce_cache_limit(limit_bytes)
            if removed:
                self._cache_eviction_note = f"缓存超限，已自动清理 {removed} 项（{format_bytes(freed)}）"
        return result



    def _active_node(self, request_id, node_id):
        if not self.active_request or request_id != self.active_request[0]: return None
        return next((node for node in self.active_request[1] if node.id == node_id), None)



    def _step_started(self, request_id, node_id):
        current = self._active_node(request_id, node_id)
        if current is not None and current.revision == self.active_revisions.get(node_id):
            current.set_status("running")
        self._show_progress_indeterminate()



    def _step_succeeded(self, request_id, node_id, timed_result):
        current = self._active_node(request_id, node_id)
        if current is None or current.revision != self.active_revisions.get(node_id): return
        result = timed_result.value if isinstance(timed_result, TimedResult) else timed_result
        current.output_data = result
        current.last_elapsed_seconds = timed_result.elapsed_seconds if isinstance(timed_result, TimedResult) else None
        # 元数据已在工作线程计算（避免大 GIF 探测阻塞 UI），并计入运行耗时。
        current.output_metadata = (
            timed_result.metadata
            if isinstance(timed_result, TimedResult) and timed_result.metadata is not None
            else describe_output(result)
        )
        current.dirty = False
        if getattr(type(current), "EXPORT_KIND", None) == "gif":
            current.preview_output = self.preview_export_path(current)
        current.set_status("clean")
        current.panel.show_preview(self.preview_path_for_node(current))
        self._feed_sequence_frames(current.panel, result)
        current.panel.show_runtime_info(current.last_elapsed_seconds, self.backend.for_node(current.id).cache_size())
        if current in self.graph.selected_nodes(): self._refresh_help()



    def _run_succeeded(self, request_id, result):
        if not self.active_request or request_id != self.active_request[0]: return
        _, order, target = self.active_request
        timed_result = result if isinstance(result, TimedResult) else None
        result = timed_result.value if timed_result is not None else result
        if (
            not isinstance(result, dict)
            and len(order) == 1
            and order[0].revision == self.active_revisions.get(order[0].id)
        ):
            order[0].output_data = result
            order[0].last_elapsed_seconds = timed_result.elapsed_seconds if timed_result is not None else self.operation_elapsed.pop(request_id, None)
            order[0].output_metadata = (
                timed_result.metadata
                if timed_result is not None and timed_result.metadata is not None
                else describe_output(result)
            )
            order[0].preview_output = None
            order[0].dirty = False
            order[0].set_status("clean")
            order[0].panel.show_preview(self.preview_path_for_node(order[0]))
            self._feed_sequence_frames(order[0].panel, result)
            order[0].panel.show_runtime_info(order[0].last_elapsed_seconds, self.backend.for_node(order[0].id).cache_size())
            if order[0] in self.graph.selected_nodes(): self._refresh_help()
        self.active_request = None; self.active_revisions = {}; self.statusBar().showMessage("节点运行完成")
        # 运行成功 = 软件恢复响应：隐藏不稳定警告（若此前 faulthandler 触发过）。
        self._unstable_warning.hide()
        # 本次运行发生过缓存超限淘汰：附带提示（读完即清空，避免残留到下轮）。
        note = getattr(self, "_cache_eviction_note", None)
        if note:
            self._cache_eviction_note = None
            self.statusBar().showMessage(note)
        self.stop_action.setEnabled(False)
        self._hide_progress()



    def _run_cancelled(self, request_id):
        """用户点击「停止」后：运行被中断，相关节点回到待运行状态。"""
        if self.active_request and request_id == self.active_request[0]:
            _, order, _ = self.active_request
            for current in order:
                if current.dirty:
                    # 未完成的节点保持脏状态（运行结果作废，不标记为错误）。
                    current.set_status("dirty")
        self.active_request = None; self.active_revisions = {}
        self.stop_action.setEnabled(False)
        self._hide_progress()
        self.statusBar().showMessage("已停止运行")



    def _on_node_run_clicked(self, node):
        """节点「运行」键：空闲时运行该节点；有任务运行中时该键承担「停止」职责，
        立即中断当前节点运行（与顶栏「停止」等价）。"""
        if self.worker.busy:
            self._stop_running()
            return
        self.run_to(node, clear_preview=True)



    def _stop_running(self):
        """请求工作线程在下一个进度检查点中断当前节点运行
        （顶栏「停止」与节点内「运行」键共用）。"""
        self.stop_action.setEnabled(False)
        self.statusBar().showMessage("正在停止当前节点运行…")
        if self.auto_mode:
            # 自动模式下停止也要关闭自动模式，避免取消后立刻重算。
            self.auto_action.setChecked(False)
        self.worker.cancel()



    def _on_stop_clicked(self):
        """顶栏「停止」：请求工作线程在下一个进度检查点立即中断当前节点运行。"""
        self._stop_running()



    def _run_failed(self, request_id, message):
        if self.active_request and request_id == self.active_request[0]:
            _, order, _ = self.active_request
            for current in order:
                if current.dirty:
                    current.set_status("error", message[:0])  # 改为不显示具体报错信息
                break
        self.active_request = None; self.active_revisions = {}
        self.stop_action.setEnabled(False)
        self._hide_progress()
        if self.auto_mode:
            # 自动模式下遇节点报错：不弹窗警告、不关闭自动模式（改善用户注意力
            # 体验）——错误由底部状态栏显示即可；节点面板已标记为 error。
            self.statusBar().showMessage(f"运行失败：{message}")
        else:
            self.statusBar().showMessage(f"运行失败：{message}")
            QtWidgets.QMessageBox.critical(self, "节点运行失败", message)



    def _feed_sequence_frames(self, panel, result) -> None:
        """把可逐帧查看的帧路径喂给面板滑条。

        - ``SequenceArtifact`` → 全部帧；
        - ``AnalysisResult`` 携带 ``frames``（图片1:1分辨率查看的序列输入）→ 全部帧；
        - ``MultiOutput``（RGBA 通道分离）→ 首个通道的帧（红通道）；
        - 其余结果（1:1 查看节点的 GIF/视频清单项等）→ **清空滑条帧状态**，
          否则旧序列帧残留导致「串台」：先预览序列、再浏览清单项时，
          拖动滑条会混入上一轮的帧（历史回归点，见 docs/testing.md「历史验证清单」）。
        """
        if isinstance(result, SequenceArtifact):
            panel.set_sequence_frames(result.frames)
        elif isinstance(result, AnalysisResult) and result.frames:
            panel.set_sequence_frames(list(result.frames))
        elif isinstance(result, MultiOutput):
            first = next(iter(result.ports.values()), None)
            if isinstance(first, SequenceArtifact):
                panel.set_sequence_frames(first.frames)
            else:
                panel.set_sequence_frames([])
        else:
            panel.set_sequence_frames([])
