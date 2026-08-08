from __future__ import annotations

import shutil
import time
from pathlib import Path

from NodeGraphQt import NodeGraph, BackdropNode
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtWidgets import QMenuBar, QSpacerItem
import qtawesome as qta
from .backend import MediaBackend
from .domain import AnalysisResult, MediaKind, MediaManifest, SequenceArtifact
from .media_info import describe_output, display_metadata
from .node_base import ParameterPanel, PortType, SliderSpinBox, StudioNode
from .nodes import NODE_CLASSES, NodeCategory, node_class_by_kind, node_definitions
from .worker import ExecutionWorker, TimedResult

# 无输出端点的 GIF 终端节点：运行写入专用缓存 preview.gif，导出按钮才写用户文件。
GIF_SINK_KINDS = frozenset({"gif_export"})


class HelpWidget(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        layout = QtWidgets.QVBoxLayout(self)
        self.title = QtWidgets.QLabel("节点说明")
        self.title.setStyleSheet("font-size:18px;font-weight:bold")
        # 用 QGroupBox 对右侧面板的输出文本内容进行分割：节点说明一组、输出元数据一组，标题即分组名，便于按区块阅读。
        self.info_box = QtWidgets.QGroupBox("节点说明")
        info_layout = QtWidgets.QVBoxLayout(self.info_box)
        self.category = QtWidgets.QLabel()
        self.text = QtWidgets.QLabel("选择节点以查看用途与操作说明。")
        self.text.setWordWrap(True)
        self.text.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
        info_layout.addWidget(self.category)
        info_layout.addWidget(self.text)
        info_layout.addItem(QSpacerItem(20, 20, QtWidgets.QSizePolicy.Policy.Minimum, QtWidgets.QSizePolicy.Policy.Expanding))
        self.metadata_box = QtWidgets.QGroupBox("输出元数据")
        metadata_layout = QtWidgets.QVBoxLayout(self.metadata_box)
        self.metadata = QtWidgets.QLabel("运行节点后将在此显示输出元数据。")
        self.metadata.setWordWrap(True)
        self.metadata.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        metadata_layout.addWidget(self.metadata)
        metadata_layout.addItem(QSpacerItem(20, 20, QtWidgets.QSizePolicy.Policy.Minimum, QtWidgets.QSizePolicy.Policy.Expanding))
        layout.addWidget(self.title)
        layout.addWidget(self.info_box)
        layout.addWidget(self.metadata_box, 1)

    def show_node(self, node):
        if isinstance(node, BackdropNode):
            return
        self.title.setText(node.definition.title)
        self.category.setText(f"类型：{node.definition.category.value}")
        self.text.setText(node.help)
        self.metadata.setText(display_metadata(node.output_metadata))


class MainWindow(QtWidgets.QMainWindow):
    # 自动模式全局执行限频：每秒最多 3 次（防止拖动参数时频繁重算）。
    AUTO_MIN_INTERVAL = 1.0 / 3.0

    def __init__(self, workspace=None):
        super().__init__()
        self.setWindowTitle("GIF Node Studio")
        self.setWindowIcon(qta.icon('mdi.animation', color='grey'))
        self.backend = MediaBackend(workspace or Path.home() / ".anime-gif-node-studio" / "cache")
        self.backend.clear_workspace()
        self.worker = ExecutionWorker(self); self.active_request = None; self.active_revisions = {}; self.operation_elapsed = {}; self.auto_mode = False
        self._auto_pending: list[StudioNode] = []
        self._auto_last_run = 0.0
        self._auto_timer = QtCore.QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.timeout.connect(self._flush_auto_run)
        self.node_context_command_names = []
        self.graph = NodeGraph()
        # 上下文菜单（Graph/Nodes/Pipes）由代码构建，不再读取 hotkeys.json。
        self._build_graph_context_menu()

        self.graph.register_nodes(NODE_CLASSES)
        self.setCentralWidget(self.graph.widget)
        self.help = HelpWidget()
        help_dock = QtWidgets.QDockWidget("用法说明/元数据", self)
        help_dock.setFeatures(QtWidgets.QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
        help_dock.setFixedWidth(280)
        help_dock.setWidget(self.help)
        self.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, help_dock)
        self.panels = {}
        self.node_category_groups = {}
        self._build_node_library()
        self._build_toolbar()
        self._build_context_menus()
        self.graph.node_created.connect(self._on_node_created)
        self.graph.node_selected.connect(self._on_selected)
        self.graph.port_connected.connect(self._on_port_connected)
        self.graph.port_disconnected.connect(self._on_connection_changed)
        self.worker.succeeded.connect(self._run_succeeded)
        self.worker.failed.connect(self._run_failed)
        self.worker.cancelled.connect(self._run_cancelled)
        self.worker.started.connect(lambda _request_id: self.stop_action.setEnabled(True))
        self.worker.rejected.connect(lambda _id: self.statusBar().showMessage("已有任务运行中"))
        self.worker.step_started.connect(self._step_started)
        self.worker.step_succeeded.connect(self._step_succeeded)
        self.worker.operation_timing.connect(lambda request_id, elapsed: self.operation_elapsed.__setitem__(request_id, elapsed))
        self.worker.progress.connect(self._on_progress)
        self.statusBar().showMessage(f"临时工作区：{self.backend.workspace}")

    def _build_node_library(self):
        self.node_library_dock = QtWidgets.QDockWidget("节点库", self)
        self.node_library_dock.setFeatures(QtWidgets.QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
        self.node_library_dock.setFixedWidth(280)
        container = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(container)
        for category in NodeCategory:
            box = QtWidgets.QGroupBox(category.value)
            group = QtWidgets.QVBoxLayout(box)
            self.node_category_groups[category] = box
            for definition in (d for d in node_definitions() if d.category is category):
                button = QtWidgets.QPushButton(definition.title)
                button.clicked.connect(lambda _checked=False, kind=definition.kind: self.create_node(kind))
                group.addWidget(button)
            layout.addWidget(box)
        layout.addStretch()
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(container)
        # 共用进度条：运行行为决定了同一时刻只会执行一个节点，因此节点库底部只需一根进度条即可反映全部节点的执行进度。
        self.progress_bar = QtWidgets.QProgressBar()
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFormat("%p%")
        self.progress_bar.setVisible(False)
        outer = QtWidgets.QWidget()
        outer_layout = QtWidgets.QVBoxLayout(outer)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.addWidget(scroll, 1)
        outer_layout.addWidget(self.progress_bar)
        self.node_library_dock.setWidget(outer)
        self.addDockWidget(QtCore.Qt.DockWidgetArea.LeftDockWidgetArea, self.node_library_dock)

    # --- 执行进度（左侧节点库底部共用进度条） ---

    def _on_progress(self, request_id, fraction, label):
        """fraction 为 None 时显示不确定进度（仅文本）。"""
        if fraction is None:
            self.progress_bar.setRange(0, 0)
            self.progress_bar.setFormat(label or "处理中…")
        else:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(round(max(0.0, min(1.0, fraction)) * 100))
            self.progress_bar.setFormat(f"{label or '处理中'} %p%")
        self.progress_bar.setVisible(True)

    def _show_progress_indeterminate(self, label="运行中…"):
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFormat(label)
        self.progress_bar.setVisible(True)

    def _hide_progress(self):
        self.progress_bar.setVisible(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)

    def _build_toolbar(self):
        toolbar = self.addToolBar("方案与运行")
        toolbar.setOrientation(QtCore.Qt.Orientation.Horizontal)
        toolbar.setMovable(False)
        self.addToolBar(QtCore.Qt.ToolBarArea.TopToolBarArea, toolbar)

        self.auto_action = toolbar.addAction("自动")
        self.auto_action.setIcon(qta.icon('msc.run-all', color="green"))
        self.auto_action.setCheckable(True)
        self.auto_action.toggled.connect(self._on_auto_toggled)
        # 立即停止当前节点运行（顶栏按钮；仅运行中可用）。
        self.stop_action = toolbar.addAction("停止")
        self.stop_action.setIcon(qta.icon('msc.stop-circle', color="red"))
        self.stop_action.setEnabled(False)
        self.stop_action.triggered.connect(self._on_stop_clicked)
        self.save_json_action = toolbar.addAction("保存", self.save_preset)
        self.save_json_action.setIcon(qta.icon('msc.save-as'))
        self.read_json_action = toolbar.addAction("读取", self.load_preset)
        self.read_json_action.setIcon(qta.icon('msc.folder-opened'))
        self.del_node_action = toolbar.addAction("删除", self.delete_selection)
        self.del_node_action.setIcon(qta.icon('ri.chat-delete-fill'))
        self.clc_cache_action = toolbar.addAction("清缓存", self.clear_cache)
        self.clc_cache_action.setIcon(qta.icon('mdi.delete-empty-outline'))
        delete_node_action = QtGui.QAction("删除所选节点/连接", self)
        delete_node_action.setShortcut(QtGui.QKeySequence.StandardKey.Delete)
        delete_node_action.triggered.connect(self.delete_selection)
        self.addAction(delete_node_action)

    def _build_context_menus(self):
        menu = self.graph.context_nodes_menu()
        for node_class in NODE_CLASSES:
            menu.add_command("删除节点", lambda graph, node: self.delete_nodes([node]), node_class=node_class)
        self.node_context_command_names.append("删除节点")

    def _build_graph_context_menu(self):
        """用代码构建画布右键菜单（原 hotkeys.json 的 graph 段），仅保留
        Graph / Nodes / Pipes 三个菜单；功能函数仍复用 hotkey_functions。"""
        from .hotkeys.hotkey_functions import (
            angle_pipe,
            bg_grid_dots,
            bg_grid_lines,
            bg_grid_none,
            curved_pipe,
            expand_group_node,
            layout_graph_down,
            layout_graph_up,
            layout_h_mode,
            layout_v_mode,
            straight_pipe,
            toggle_node_search,
        )

        menu = self.graph.get_context_menu("graph")

        graph_menu = menu.add_menu("&Graph")
        background = graph_menu.add_menu("&Background")
        background.add_command("None", bg_grid_none, shortcut="Alt+1")
        background.add_command("Lines", bg_grid_lines, shortcut="Alt+2")
        background.add_command("Dots", bg_grid_dots, shortcut="Alt+3")
        layout = graph_menu.add_menu("&Layout")
        layout.add_command("Horizontal", layout_h_mode, shortcut="Shift+1")
        layout.add_command("Vertical", layout_v_mode, shortcut="Shift+2")

        nodes_menu = menu.add_menu("&Nodes")
        nodes_menu.add_command("Node Search", toggle_node_search, shortcut="Tab")
        nodes_menu.add_separator()
        nodes_menu.add_command("Auto Layout Up Stream", layout_graph_up, shortcut="L")
        nodes_menu.add_command("Auto Layout Down Stream", layout_graph_down, shortcut="Ctrl+L")
        nodes_menu.add_separator()
        nodes_menu.add_command("Expand Group Node", expand_group_node, shortcut="Alt+Enter")

        pipes_menu = menu.add_menu("&Pipes")
        pipes_menu.add_command("Curved", curved_pipe, shortcut="Ctrl+1")
        pipes_menu.add_command("Straight", straight_pipe, shortcut="Ctrl+2")
        pipes_menu.add_command("Angle", angle_pipe, shortcut="Ctrl+3")

    def create_node(self, kind):
        viewer = self.graph.viewer()
        center = viewer.mapToScene(viewer.viewport().rect().center())
        node_class = node_class_by_kind(kind)
        node = self.graph.create_node(
            f"{node_class.__identifier__}.{node_class.__name__}",
            # color='#1e1e1e'  # fution暗黑色
        )
        bounds = node.view.boundingRect()
        node.set_pos(center.x() - bounds.width() / 2, center.y() - bounds.height() / 2)
        return node

    def _on_node_created(self, node):
        self._bind_node(node)

    def _bind_node(self, node):
        """Attach application callbacks to both new and deserialized nodes."""
        if not isinstance(node, StudioNode) or node.id in self.panels:
            return
        self.panels[node.id] = node.panel
        node.panel.changed.connect(lambda values, n=node: self._params_changed(n, values))
        node.panel.run_requested.connect(lambda n=node: self.run_to(n, clear_preview=True))
        node.panel.export_requested.connect(lambda n=node: self.export_gif(n))

    def _on_selected(self, node):
        if node: self.help.show_node(node)
        # node.panel.show_preview(self.preview_path_for_node(node))  # 拟废弃，点击节点时，无需刷新prev

    def _params_changed(self, node, values):
        node.params = values
        for name, value in values.items(): node.set_property(name, value)
        self._mark_dirty(node)
        if self.auto_mode: self._request_auto_run(node)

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
        if self.auto_mode: self._request_auto_run(target)

    def _on_auto_toggled(self, enabled: bool) -> None:
        self.auto_mode = enabled
        if not enabled:
            self._auto_pending.clear()
            self._auto_timer.stop()
        else:
            # 手动启用自动模式时，立即开始自动运行：把全部脏节点的链末端排队。
            self._queue_dirty_runs()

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
            if self.auto_mode:
                # 计划校验失败（如端口类型不符）同样视为报错，自动关闭自动模式。
                self.auto_action.setChecked(False)
            QtWidgets.QMessageBox.critical(self, "无法运行", str(exc))
            return
        if clear_preview:
            # 手动点击运行时先清空预览框，避免旧结果在执行期间残留。
            for current in order:
                current.panel.release_preview()
        self.active_request = (request_id, order, node)
        self.active_revisions = {current.id: current.revision for current in order}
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
                for output_port in input_port.connected_ports():
                    mismatch = self._connection_type_mismatch(input_port, output_port)
                    if mismatch is not None:
                        raise ValueError(mismatch)
                    node = output_port.node()
                    upstream.append(("planned", node.id) if node.id in planned_ids else ("value", node.output_data))
            plan.append((current.id, type(current), params, upstream))
        return plan

    # --- 端口类型校验 ---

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
        inputs = [produced[value] if source == "planned" else value for source, value in upstream]
        backend = self.backend.for_node(node_id, progress_callback=progress)
        # 节点由脏状态重新运行：捕获上一次运行留下的缓存，成功后删除
        # （新产物的 job 目录均为随机名，不会与旧缓存冲突）。
        snapshot = backend.snapshot_workspace()
        result = node_class.execute(inputs, params, backend)
        # 保留被本次运行原地覆盖的固定文件（gif_export 的 preview.gif）；
        # 删除失败（如 Windows 上文件被占用）不中断运行，留待下次清理。
        backend.clear_previous_run(snapshot, {backend.workspace / "preview.gif"})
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
        if current.KIND in GIF_SINK_KINDS: current.preview_output = self.preview_export_path(current)
        current.set_status("clean")
        current.panel.show_preview(self.preview_path_for_node(current))
        if isinstance(result, SequenceArtifact):
            current.panel.set_sequence_frames(result.frames)
        current.panel.show_runtime_info(current.last_elapsed_seconds, self.backend.for_node(current.id).cache_size())
        if current in self.graph.selected_nodes(): self.help.show_node(current)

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
            if isinstance(result, SequenceArtifact):
                order[0].panel.set_sequence_frames(result.frames)
            order[0].panel.show_runtime_info(order[0].last_elapsed_seconds, self.backend.for_node(order[0].id).cache_size())
            if order[0] in self.graph.selected_nodes(): self.help.show_node(order[0])
        self.active_request = None; self.active_revisions = {}; self.statusBar().showMessage("节点运行完成")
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

    def _on_stop_clicked(self):
        """顶栏「停止」：请求工作线程在下一个进度检查点立即中断当前节点运行。"""
        self.stop_action.setEnabled(False)
        self.statusBar().showMessage("正在停止当前节点运行…")
        if self.auto_mode:
            # 自动模式下停止也要关闭自动模式，避免取消后立刻重算。
            self.auto_action.setChecked(False)
        self.worker.cancel()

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
            # 自动模式下遇节点报错自动关闭自动模式，避免错误状态下的连续重算。
            self.auto_action.setChecked(False)
            self.statusBar().showMessage(f"运行失败，自动模式已关闭：{message}")
        else:
            self.statusBar().showMessage(f"运行失败：{message}")
        QtWidgets.QMessageBox.critical(self, "节点运行失败", message)

    def preview_export_path(self, node): return self.backend.for_node(node.id).workspace / "preview.gif"

    def preview_path_for_node(self, node):
        output = node.preview_output or node.output_data
        if isinstance(output, AnalysisResult):
            path = Path(output.path)
            return path if path.exists() else None
        if isinstance(output, SequenceArtifact) and output.frames: return Path(output.frames[0])
        if isinstance(output, MediaManifest):
            if node.KIND == "gif_input" and output.kind is MediaKind.ANIMATED_IMAGE and output.sources:
                # gif 输入节点的预览框直接播放 gif 本身；首帧静态预览图仍经
                # manifest.preview 输出给下游（裁剪示意/格式化前预览）。
                return Path(output.sources[0])
            if output.preview: return Path(output.preview)
            if output.sources: return Path(output.sources[0])
        if isinstance(output, Path) and output.suffix.lower() == ".gif" and output.exists(): return output
        return None

    def export_gif(self, node):
        """导出缓存 GIF：弹保存框（默认 output.gif），把缓存里计算好的 preview.gif 复制到目标。"""
        if node.KIND not in GIF_SINK_KINDS:
            return
        if self.worker.busy:
            self.statusBar().showMessage("已有任务运行中")
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(None, "导出 GIF", "output.gif", "GIF (*.gif)")
        if not path:
            return
        preview = self.preview_export_path(node)
        if node.dirty or not preview.exists():
            QtWidgets.QMessageBox.information(self, "尚未生成缓存", "请先运行节点生成缓存 GIF，再点击导出。")
            return
        shutil.copy2(preview, path)
        self.statusBar().showMessage(f"已导出：{path}")

    def delete_selection(self):
        if self.worker.busy: self.statusBar().showMessage("节点运行中，暂不能删除"); return
        pipes = list(self.graph.selected_pipes())
        for pipe in pipes:
            try: pipe.input_port.disconnect_from(pipe.output_port)
            except AttributeError:
                try: pipe.port_from.disconnect_from(pipe.port_to)
                except AttributeError: pass
        nodes = self.graph.selected_nodes()
        if nodes: self.delete_nodes(nodes)

    def delete_nodes(self, nodes):
        if self.worker.busy: self.statusBar().showMessage("节点运行中，暂不能删除"); return
        self._release_previews(nodes)
        for node in nodes:
            self.backend.for_node(node.id).clear_cache()
            self.panels.pop(node.id, None)
        self.graph.delete_nodes(nodes)

    @staticmethod
    def _release_previews(nodes):
        """Synchronously release Qt media handles before touching cache files."""
        for node in nodes:
            if isinstance(node, StudioNode):
                node.panel.release_preview()
        app = QtWidgets.QApplication.instance()
        if app is not None:
            QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
            app.processEvents()

    def save_preset(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(None, "保存节点预设", "", "节点方案 (*.json)")
        if path: self.graph.save_session(path)

    def load_preset(self):
        if self.worker.busy: self.statusBar().showMessage("节点运行中，暂不能读取预设"); return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(None, "读取节点预设", "", "节点方案 (*.json)")
        if not path: return
        old_nodes = [node for node in self.graph.all_nodes() if isinstance(node, StudioNode)]
        self._release_previews(old_nodes)
        for node in old_nodes:
            self.backend.for_node(node.id).clear_cache()
            self.panels.pop(node.id, None)
        self.graph.load_session(path)
        for node in self.graph.all_nodes():
            if isinstance(node, StudioNode):
                self._bind_node(node)
                node.params = {k: node.get_property(k) for k in node.params}
                node.panel.set_values(node.params)
                node.output_data = None
                node.preview_output = None
                node.output_metadata = {}
                node.dirty = True
                node.set_status("dirty")

    def clear_cache(self):
        if self.worker.busy: self.statusBar().showMessage("运行中不能清理缓存"); return
        nodes = [node for node in self.graph.all_nodes() if isinstance(node, StudioNode)]
        self._release_previews(nodes)
        self.backend.clear_workspace()
        for node in nodes:
            node.output_data = None
            node.preview_output = None
            node.output_metadata = {}
            node.dirty = True
            node.set_status("dirty")
            node.panel.show_runtime_info(node.last_elapsed_seconds, 0)
            if node in self.graph.selected_nodes(): self.help.show_node(node)
        self.statusBar().showMessage("临时缓存已清理")

    def closeEvent(self, event):
        self.worker.shutdown()
        self._release_previews(self.graph.all_nodes())
        self.backend.clear_workspace()
        super().closeEvent(event)


def apply_theme(app):
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(QtGui.Qt.ColorScheme.Dark)
