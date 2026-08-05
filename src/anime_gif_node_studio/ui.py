from __future__ import annotations

from pathlib import Path

from NodeGraphQt import NodeGraph
from PySide6 import QtCore, QtGui, QtWidgets

from .backend import MediaBackend
from .domain import MediaManifest, SequenceArtifact
from .node_base import ParameterPanel, SliderSpinBox, StudioNode
from .nodes import (
    NODE_CLASSES,
    NODE_CLASSES_BY_KIND,
    NODE_DEFINITIONS,
    NodeCategory,
)
from .worker import ExecutionWorker


class HelpWidget(QtWidgets.QWidget):
    def __init__(self):
        super().__init__(); layout = QtWidgets.QVBoxLayout(self)
        self.title = QtWidgets.QLabel("节点说明"); self.title.setStyleSheet("font-size:18px;font-weight:bold")
        self.category = QtWidgets.QLabel(); self.text = QtWidgets.QLabel("选择节点以查看用途与操作说明。")
        self.text.setWordWrap(True); self.text.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.title); layout.addWidget(self.category); layout.addWidget(self.text, 1)

    def show_node(self, node):
        self.title.setText(node.definition.title); self.category.setText(f"类型：{node.definition.category.value}"); self.text.setText(node.HELP)


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, workspace=None):
        super().__init__(); self.setWindowTitle("Anime GIF Node Studio"); self.resize(1500, 900)
        self.backend = MediaBackend(workspace or Path.home() / ".anime-gif-node-studio" / "cache")
        self.worker = ExecutionWorker(self); self.active_request = None; self.auto_mode = False
        self.node_context_command_names = []
        self.graph = NodeGraph(); self.graph.register_nodes(NODE_CLASSES); self.setCentralWidget(self.graph.widget)
        self.help = HelpWidget(); help_dock = QtWidgets.QDockWidget("节点说明与用法", self); help_dock.setWidget(self.help); self.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, help_dock)
        self.panels = {}; self.node_category_groups = {}; self._build_node_library(); self._build_toolbar(); self._build_context_menus()
        self.graph.node_created.connect(self._on_node_created); self.graph.node_selected.connect(self._on_selected)
        self.graph.port_connected.connect(self._on_connection_changed); self.graph.port_disconnected.connect(self._on_connection_changed)
        self.worker.succeeded.connect(self._run_succeeded); self.worker.failed.connect(self._run_failed); self.worker.rejected.connect(lambda _id: self.statusBar().showMessage("已有任务运行中"))
        self.statusBar().showMessage(f"临时工作区：{self.backend.workspace}")

    def _build_node_library(self):
        self.node_library_dock = QtWidgets.QDockWidget("节点库", self); container = QtWidgets.QWidget(); layout = QtWidgets.QVBoxLayout(container)
        for category in NodeCategory:
            box = QtWidgets.QGroupBox(category.value); group = QtWidgets.QVBoxLayout(box); self.node_category_groups[category] = box
            for definition in (d for d in NODE_DEFINITIONS if d.category is category):
                button = QtWidgets.QPushButton(definition.title)
                button.clicked.connect(lambda _checked=False, kind=definition.kind: self.create_node(kind))
                group.addWidget(button)
            layout.addWidget(box)
        layout.addStretch(); scroll = QtWidgets.QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(container); self.node_library_dock.setWidget(scroll)
        self.addDockWidget(QtCore.Qt.DockWidgetArea.LeftDockWidgetArea, self.node_library_dock)

    def _build_toolbar(self):
        toolbar = self.addToolBar("方案与运行")
        toolbar.setOrientation(QtCore.Qt.Orientation.Horizontal)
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
            menu.add_command("删除节点", lambda graph, node: graph.delete_node(node), node_class=node_class)
        self.node_context_command_names.append("删除节点")

    def create_node(self, kind):
        viewer = self.graph.viewer()
        center = viewer.mapToScene(viewer.viewport().rect().center())
        node_class = NODE_CLASSES_BY_KIND[kind]
        node = self.graph.create_node(f"{node_class.__identifier__}.{node_class.__name__}")
        bounds = node.view.boundingRect()
        node.set_pos(center.x() - bounds.width() / 2, center.y() - bounds.height() / 2)
        return node

    def _on_node_created(self, node):
        self.panels[node.id] = node.panel; node.panel.changed.connect(lambda values, n=node: self._params_changed(n, values)); node.panel.run_requested.connect(lambda n=node: self.run_to(n)); node.panel.export_requested.connect(lambda n=node: self.export_gif(n))

    def _on_selected(self, node):
        if node: self.help.show_node(node); node.panel.show_preview(self.preview_path_for_node(node))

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
        for current in self._downstream(node): current.dirty = True; current.set_status("dirty")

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
        for current in order: current.set_status("running" if current is order[0] else "dirty", "已排队" if current is not order[0] else "")
        self.worker.submit(request_id, lambda: self._execute_plan(plan))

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

    def _execute_plan(self, plan):
        produced = {}
        for node_id, node_class, params, upstream in plan:
            inputs = [produced[value] if source == "planned" else value for source, value in upstream]
            produced[node_id] = node_class.execute(inputs, params, self.backend)
        return produced

    def _run_succeeded(self, request_id, result):
        if not self.active_request or request_id != self.active_request[0]: return
        _, order, target = self.active_request
        if isinstance(result, dict):
            for current in order:
                if current.id in result: current.output_data = result[current.id]
        elif len(order) == 1:
            order[0].output_data = result
        for current in order: current.dirty = False; current.set_status("clean")
        if target.KIND == "gif_export": target.preview_output = self.preview_export_path(target)
        target.panel.show_preview(self.preview_path_for_node(target)); self.active_request = None; self.statusBar().showMessage("节点运行完成")

    def _run_failed(self, request_id, message):
        if self.active_request and request_id == self.active_request[0]:
            _, order, _ = self.active_request
            for current in order:
                if current.dirty: current.set_status("error", message[:30]); break
        self.active_request = None; self.statusBar().showMessage(f"运行失败：{message}"); QtWidgets.QMessageBox.critical(self, "节点运行失败", message)

    def preview_export_path(self, node): return self.backend.workspace / f"preview_{node.id}.gif"

    def preview_path_for_node(self, node):
        output = node.preview_output or node.output_data
        if isinstance(output, SequenceArtifact) and output.frames: return Path(output.frames[0])
        if isinstance(output, MediaManifest) and output.sources: return Path(output.sources[0])
        if isinstance(output, Path) and output.suffix.lower() == ".gif" and output.exists(): return output
        return None

    def export_gif(self, node):
        if node.KIND != "gif_export" or not node.params.get("path"): QtWidgets.QMessageBox.information(self, "指定导出路径", "请先在节点中选择 GIF 输出路径。"); return
        upstream = [up.output_data for nodes in node.connected_input_nodes().values() for up in nodes]
        if not upstream or upstream[0] is None: self.run_to(node); return
        node.set_status("running", "正在导出"); params = dict(node.params)
        self.active_request = (node.id, [node], node); self.worker.submit(node.id, lambda: type(node).execute(list(upstream), params, self.backend))

    def delete_selection(self):
        pipes = list(self.graph.selected_pipes())
        for pipe in pipes:
            try: pipe.input_port.disconnect_from(pipe.output_port)
            except AttributeError:
                try: pipe.port_from.disconnect_from(pipe.port_to)
                except AttributeError: pass
        nodes = self.graph.selected_nodes()
        if nodes: self.graph.delete_nodes(nodes)

    def save_preset(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(None, "保存节点预设", "", "节点方案 (*.json)")
        if path: self.graph.save_session(path)

    def load_preset(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(None, "读取节点预设", "", "节点方案 (*.json)")
        if not path: return
        self.graph.load_session(path)
        for node in self.graph.all_nodes():
            if isinstance(node, StudioNode): node.params = {k: node.get_property(k) for k in node.params}; node.panel.set_values(node.params); node.dirty = True; node.set_status("dirty")

    def clear_cache(self):
        if self.worker.busy: self.statusBar().showMessage("运行中不能清理缓存"); return
        self.backend.clear_workspace(); self.statusBar().showMessage("临时缓存已清理")

    def closeEvent(self, event):
        self.worker.shutdown(); super().closeEvent(event)


def apply_theme(app):
    app.setStyle("Fusion")
