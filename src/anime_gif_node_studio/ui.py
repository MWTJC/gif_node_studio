from __future__ import annotations

from pathlib import Path

from NodeGraphQt import NodeGraph, BackdropNode
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtWidgets import QMenuBar

from .backend import MediaBackend
from .domain import MediaManifest, SequenceArtifact
from .media_info import describe_output, display_metadata
from .node_base import ParameterPanel, SliderSpinBox, StudioNode
from .nodes import NODE_CLASSES, NodeCategory, node_class_by_kind, node_definitions
from .worker import ExecutionWorker, TimedResult


class HelpWidget(QtWidgets.QWidget):
    def __init__(self):
        super().__init__(); layout = QtWidgets.QVBoxLayout(self)
        self.title = QtWidgets.QLabel("节点说明"); self.title.setStyleSheet("font-size:18px;font-weight:bold")
        self.category = QtWidgets.QLabel(); self.text = QtWidgets.QLabel("选择节点以查看用途与操作说明。")
        self.text.setWordWrap(True); self.text.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
        self.metadata_title = QtWidgets.QLabel("输出元数据"); self.metadata_title.setStyleSheet("font-size:16px;font-weight:bold")
        self.metadata = QtWidgets.QLabel("运行节点后将在此显示输出元数据。")
        self.metadata.setWordWrap(True); self.metadata.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.title); layout.addWidget(self.category); layout.addWidget(self.text); layout.addWidget(self.metadata_title); layout.addWidget(self.metadata, 1)

    def show_node(self, node):
        if isinstance(node, BackdropNode):
            return
        self.title.setText(node.definition.title); self.category.setText(f"类型：{node.definition.category.value}"); self.text.setText(node.help); self.metadata.setText(display_metadata(node.output_metadata))


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, workspace=None):
        super().__init__(); self.setWindowTitle("Anime GIF Node Studio")
        self.backend = MediaBackend(workspace or Path.home() / ".anime-gif-node-studio" / "cache")
        self.backend.clear_workspace()
        self.worker = ExecutionWorker(self); self.active_request = None; self.active_revisions = {}; self.operation_elapsed = {}; self.auto_mode = False
        self.node_context_command_names = []
        self.graph = NodeGraph()
        # set up context menu for the node graph.
        hotkey_path = Path(__file__).resolve().parent / "hotkeys" / "hotkeys.json"
        self.graph.set_context_menu_from_file(hotkey_path, "graph")

        self.graph.register_nodes(NODE_CLASSES)
        self.setCentralWidget(self.graph.widget)
        self.help = HelpWidget()
        help_dock = QtWidgets.QDockWidget("节点说明与用法", self)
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
        self.graph.port_connected.connect(self._on_connection_changed)
        self.graph.port_disconnected.connect(self._on_connection_changed)
        self.worker.succeeded.connect(self._run_succeeded)
        self.worker.failed.connect(self._run_failed)
        self.worker.rejected.connect(lambda _id: self.statusBar().showMessage("已有任务运行中"))
        self.worker.step_started.connect(self._step_started)
        self.worker.step_succeeded.connect(self._step_succeeded)
        self.worker.operation_timing.connect(lambda request_id, elapsed: self.operation_elapsed.__setitem__(request_id, elapsed))
        self.statusBar().showMessage(f"临时工作区：{self.backend.workspace}")

    def _build_node_library(self):
        self.node_library_dock = QtWidgets.QDockWidget("节点库", self)
        self.node_library_dock.setFeatures(QtWidgets.QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
        self.node_library_dock.setFixedWidth(180)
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
        layout.addStretch(); scroll = QtWidgets.QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(container); self.node_library_dock.setWidget(scroll)
        self.addDockWidget(QtCore.Qt.DockWidgetArea.LeftDockWidgetArea, self.node_library_dock)

    def _build_toolbar(self):
        toolbar = self.addToolBar("方案与运行")
        toolbar.setOrientation(QtCore.Qt.Orientation.Horizontal)
        toolbar.setMovable(False)
        self.addToolBar(QtCore.Qt.ToolBarArea.TopToolBarArea, toolbar)

        self.auto_action = toolbar.addAction("自动")
        self.auto_action.setCheckable(True)
        self.auto_action.toggled.connect(lambda v: setattr(self, "auto_mode", v))
        toolbar.addAction("保存", self.save_preset)
        toolbar.addAction("读取", self.load_preset)
        toolbar.addAction("删除", self.delete_selection)
        toolbar.addAction("清缓存", self.clear_cache)
        delete_action = QtGui.QAction("删除所选节点/连接", self); delete_action.setShortcut(QtGui.QKeySequence.StandardKey.Delete); delete_action.triggered.connect(self.delete_selection); self.addAction(delete_action)

    def _build_context_menus(self):
        menu = self.graph.context_nodes_menu()
        for node_class in NODE_CLASSES:
            menu.add_command("删除节点", lambda graph, node: self.delete_nodes([node]), node_class=node_class)
        self.node_context_command_names.append("删除节点")

    def create_node(self, kind):
        viewer = self.graph.viewer()
        center = viewer.mapToScene(viewer.viewport().rect().center())
        node_class = node_class_by_kind(kind)
        node = self.graph.create_node(f"{node_class.__identifier__}.{node_class.__name__}")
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
        node.panel.run_requested.connect(lambda n=node: self.run_to(n))
        node.panel.export_requested.connect(lambda n=node: self.export_gif(n))

    def _on_selected(self, node):
        if node: self.help.show_node(node)
        # node.panel.show_preview(self.preview_path_for_node(node))  # 拟废弃，点击节点时，无需刷新prev

    def _params_changed(self, node, values):
        node.params = values
        for name, value in values.items(): node.set_property(name, value)
        self._mark_dirty(node)
        if self.auto_mode: self.run_from(node)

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

    def _on_connection_changed(self, input_port, _output_port):
        target = input_port.node(); self._mark_dirty(target)
        if self.auto_mode: self.run_from(target)

    def _ancestors(self, node):
        order, seen = [], set()
        def visit(current):
            if current.id in seen: return
            seen.add(current.id)
            for nodes in current.connected_input_nodes().values():
                for parent in nodes: visit(parent)
            order.append(current)
        visit(node); return order

    def run_to(self, node):
        if self.worker.busy: self.statusBar().showMessage("已有任务运行中"); return
        order = [current for current in self._ancestors(node) if current.dirty]
        if not order: node.panel.show_preview(self.preview_path_for_node(node)); return
        request_id = node.id
        plan = self._execution_plan(order, preview_target=node if node.KIND == "gif_export" else None)
        self.active_request = (request_id, order, node)
        self.active_revisions = {current.id: current.revision for current in order}
        for current in order:
            current.set_status("running" if current is order[0] else "dirty", "排队" if current is not order[0] else "")
        self.worker.submit_steps(request_id, plan, self._execute_step)

    def run_from(self, node):
        targets = self._downstream(node)
        if targets: self.run_to(targets[-1])

    def _execution_plan(self, order, preview_target=None):
        planned_ids = {node.id for node in order}
        plan = []
        for current in order:
            params = dict(current.params)
            if current is preview_target: params["path"] = str(self.preview_export_path(current))
            upstream = []
            for nodes in current.connected_input_nodes().values():
                for node in nodes:
                    upstream.append(("planned", node.id) if node.id in planned_ids else ("value", node.output_data))
            plan.append((current.id, type(current), params, upstream))
        return plan

    def _execute_step(self, step, produced):
        node_id, node_class, params, upstream = step
        inputs = [produced[value] if source == "planned" else value for source, value in upstream]
        return node_class.execute(inputs, params, self.backend.for_node(node_id))

    def _active_node(self, request_id, node_id):
        if not self.active_request or request_id != self.active_request[0]: return None
        return next((node for node in self.active_request[1] if node.id == node_id), None)

    def _step_started(self, request_id, node_id):
        current = self._active_node(request_id, node_id)
        if current is not None and current.revision == self.active_revisions.get(node_id):
            current.set_status("running")

    def _step_succeeded(self, request_id, node_id, timed_result):
        current = self._active_node(request_id, node_id)
        if current is None or current.revision != self.active_revisions.get(node_id): return
        result = timed_result.value if isinstance(timed_result, TimedResult) else timed_result
        current.output_data = result
        current.last_elapsed_seconds = timed_result.elapsed_seconds if isinstance(timed_result, TimedResult) else None
        current.output_metadata = describe_output(result)
        current.dirty = False
        if current.KIND == "gif_export": current.preview_output = self.preview_export_path(current)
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
            order[0].output_metadata = describe_output(result)
            order[0].preview_output = None
            order[0].dirty = False
            order[0].set_status("clean")
            order[0].panel.show_preview(self.preview_path_for_node(order[0]))
            if isinstance(result, SequenceArtifact):
                order[0].panel.set_sequence_frames(result.frames)
            order[0].panel.show_runtime_info(order[0].last_elapsed_seconds, self.backend.for_node(order[0].id).cache_size())
            if order[0] in self.graph.selected_nodes(): self.help.show_node(order[0])
        self.active_request = None; self.active_revisions = {}; self.statusBar().showMessage("节点运行完成")

    def _run_failed(self, request_id, message):
        if self.active_request and request_id == self.active_request[0]:
            _, order, _ = self.active_request
            for current in order:
                if current.dirty:
                    current.set_status("error", message[:0])  # 改为不显示具体报错信息
                break
        self.active_request = None; self.active_revisions = {}
        self.statusBar().showMessage(f"运行失败：{message}")
        QtWidgets.QMessageBox.critical(self, "节点运行失败", message)

    def preview_export_path(self, node): return self.backend.for_node(node.id).workspace / "preview.gif"

    def preview_path_for_node(self, node):
        output = node.preview_output or node.output_data
        if isinstance(output, SequenceArtifact) and output.frames: return Path(output.frames[0])
        if isinstance(output, MediaManifest):
            if output.preview: return Path(output.preview)
            if output.sources: return Path(output.sources[0])
        if isinstance(output, Path) and output.suffix.lower() == ".gif" and output.exists(): return output
        return None

    def export_gif(self, node):
        if node.KIND != "gif_export" or not node.params.get("path"): QtWidgets.QMessageBox.information(self, "指定导出路径", "请先在节点中选择 GIF 输出路径。"); return
        upstream = [up.output_data for nodes in node.connected_input_nodes().values() for up in nodes]
        if not upstream or upstream[0] is None: self.run_to(node); return
        node.set_status("running", "正在导出"); params = dict(node.params)
        self.active_request = (node.id, [node], node); self.active_revisions = {node.id: node.revision}; self.worker.submit(node.id, lambda: type(node).execute(list(upstream), params, self.backend))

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
    pass
    # app.setStyle("Fusion")
