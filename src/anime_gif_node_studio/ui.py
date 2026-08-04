from __future__ import annotations

from pathlib import Path

from NodeGraphQt import BaseNode, NodeBaseWidget, NodeGraph
from PySide6 import QtCore, QtGui, QtWidgets

from .backend import MediaBackend
from .domain import MediaManifest, SequenceArtifact
from .executors import execute_node
from .nodes import CATEGORY_COLORS, DEFINITIONS_BY_KIND, NODE_DEFINITIONS, PORT_COLORS, NodeCategory, ParamDefinition
from .worker import ExecutionWorker


STATUS_STYLE = {
    "dirty": ("待运行", "#ffbd59", (125, 82, 24)),
    "running": ("运行中", "#62b4ff", (38, 88, 133)),
    "clean": ("完成", "#68df91", (31, 108, 62)),
    "error": ("错误", "#ff6868", (135, 38, 45)),
}
NODE_HELP = {
    "video_input": "选择单个视频文件，输出轻量格式化清单。媒体不会在连线上以内存帧传递。",
    "image_sequence_input": "选择文件名末尾带连续数字的任意一帧，自动发现同前后缀图片并按数字排序。",
    "gif_input": "选择单个 GIF。格式化时由 PyAV 解码为完整 RGBA PNG 帧。",
    "trim": "按秒或帧编号限制范围，并设置恒定采样帧率。结束值 0 表示直到结尾。",
    "crop": "用左、上、右、下百分比裁剪。必须满足左<右、上<下。",
    "format": "真正解码并物化为磁盘 RGBA PNG 序列；分辨率百分比跟随此节点。",
    "brightness": "调整序列亮度。0 为不变，负值变暗，正值变亮。",
    "saturation": "调整颜色饱和度。-100 为灰度，0 为不变。",
    "hue": "旋转色相，范围 -180° 到 180°。",
    "color_balance": "分别缩放红、绿、蓝通道，同时保留 Alpha。",
    "ping_pong": "把逆序帧附加到原序列，形成往复动画。",
    "gif_export": "运行时先写入专用缓存 GIF 供预览；只有点击“导出到指定路径”才写用户文件。",
    "png_export": "把上游 RGBA PNG 序列复制到所选文件夹。",
}


class SliderSpinBox(QtWidgets.QWidget):
    valueChanged = QtCore.Signal(float)

    def __init__(self, minimum: float, maximum: float, value: float, integer: bool = False, parent=None):
        super().__init__(parent)
        self.integer = integer
        self.factor = 1 if integer else 10
        layout = QtWidgets.QHBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0)
        self.slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.slider.setRange(round(minimum * self.factor), round(maximum * self.factor))
        self.spin = QtWidgets.QSpinBox() if integer else QtWidgets.QDoubleSpinBox()
        if not integer: self.spin.setDecimals(1)
        self.spin.setRange(minimum, maximum); self.spin.setFixedWidth(72)
        layout.addWidget(self.slider, 1); layout.addWidget(self.spin)
        self.slider.valueChanged.connect(self._from_slider)
        self.spin.valueChanged.connect(self._from_spin)
        self.setValue(value)

    def _from_slider(self, raw: int) -> None:
        value = raw / self.factor
        blocker = QtCore.QSignalBlocker(self.spin); self.spin.setValue(value); del blocker
        self.valueChanged.emit(float(value))

    def _from_spin(self, value: float) -> None:
        blocker = QtCore.QSignalBlocker(self.slider); self.slider.setValue(round(value * self.factor)); del blocker
        self.valueChanged.emit(float(value))

    def value(self):
        value = self.spin.value()
        return int(value) if self.integer else float(value)

    def setValue(self, value) -> None:
        self.spin.setValue(value); self.slider.setValue(round(float(value) * self.factor))


class FilePathWidget(QtWidgets.QWidget):
    changed = QtCore.Signal(str)

    def __init__(self, parameter: ParamDefinition, parent=None):
        super().__init__(parent); self.parameter = parameter
        layout = QtWidgets.QHBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0)
        self.edit = QtWidgets.QLineEdit()
        self.button = QtWidgets.QPushButton(self)
        self.button.setText("…")
        self.button.setFixedWidth(30)
        layout.addWidget(self.edit, 1)
        layout.addWidget(self.button)
        self.edit.editingFinished.connect(lambda: self.changed.emit(self.edit.text()))
        self.button.clicked.connect(self.browse)

    def browse(self) -> None:
        kind = self.parameter.kind
        if kind == "directory": value = QtWidgets.QFileDialog.getExistingDirectory(None, self.parameter.label, self.edit.text())
        elif kind == "save_gif": value, _ = QtWidgets.QFileDialog.getSaveFileName(None, self.parameter.label, self.edit.text(), "GIF (*.gif)")
        else:
            filters = {"video": "视频 (*.mp4 *.mkv *.mov *.webm *.avi)", "gif": "GIF (*.gif)", "image": "图片 (*.png *.jpg *.jpeg *.webp *.bmp)"}
            value, _ = QtWidgets.QFileDialog.getOpenFileName(None, self.parameter.label, self.edit.text(), filters.get(kind, "所有文件 (*)"))
        if value: self.edit.setText(value); self.changed.emit(value)


class ParameterPanel(QtWidgets.QWidget):
    changed = QtCore.Signal(dict)
    run_requested = QtCore.Signal()
    export_requested = QtCore.Signal()

    def __init__(self, definition, parent=None):
        super().__init__(parent); self.definition = definition; self.widgets = {}
        form = QtWidgets.QFormLayout(self)

        for parameter in definition.params:
            widget = self._make_widget(parameter)
            self.widgets[parameter.name] = widget
            form.addRow(parameter.label, widget)
        self.preview = QtWidgets.QLabel("无预览")
        self.preview.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumHeight(200)
        self.preview.setStyleSheet("background:#14161a;border:1px solid #444")
        self.run_button = QtWidgets.QToolButton(arrowType=QtCore.Qt.ArrowType.RightArrow)  # 手动运行按钮
        self.export_button = QtWidgets.QPushButton(self)
        self.export_button.setText("导出到指定路径")
        self.export_button.setVisible(definition.kind == "gif_export")
        self.status = QtWidgets.QToolButton()
        # self.status.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

        line3 = QtWidgets.QHBoxLayout(self)
        line3.addWidget(self.run_button)
        line3.addWidget(self.status)
        form.addRow(self.preview)
        # form.addRow(self.run_button)
        form.addRow(self.export_button)
        form.addRow(line3)
        # form.addRow(self.status)
        self.run_button.clicked.connect(self.run_requested); self.export_button.clicked.connect(self.export_requested)
        self.set_status("dirty")

    def _make_widget(self, p):
        if p.kind in {"video", "gif", "image", "directory", "save_gif"}:
            w = FilePathWidget(p); w.edit.setText(str(p.default)); w.changed.connect(lambda _v: self.changed.emit(self.values())); return w
        if p.kind == "choice":
            w = QtWidgets.QComboBox(); w.addItems(p.choices); w.setCurrentText(str(p.default)); w.currentTextChanged.connect(lambda _v: self.changed.emit(self.values())); return w
        if p.kind == "bool":
            w = QtWidgets.QCheckBox(); w.setChecked(bool(p.default)); w.toggled.connect(lambda _v: self.changed.emit(self.values())); return w
        if p.minimum is not None and p.maximum is not None:
            w = SliderSpinBox(float(p.minimum), float(p.maximum), float(p.default), p.kind == "int"); w.valueChanged.connect(lambda _v: self.changed.emit(self.values())); return w
        w = QtWidgets.QSpinBox() if p.kind == "int" else QtWidgets.QDoubleSpinBox(); w.setValue(p.default); w.valueChanged.connect(lambda _v: self.changed.emit(self.values())); return w

    def values(self):
        result = {}
        for p in self.definition.params:
            w = self.widgets[p.name]
            if isinstance(w, FilePathWidget): result[p.name] = w.edit.text()
            elif isinstance(w, QtWidgets.QComboBox): result[p.name] = w.currentText()
            elif isinstance(w, QtWidgets.QCheckBox): result[p.name] = w.isChecked()
            else: result[p.name] = w.value()
        return result

    def set_values(self, values):
        for name, value in values.items():
            w = self.widgets.get(name)
            if isinstance(w, FilePathWidget): w.edit.setText(str(value))
            elif isinstance(w, QtWidgets.QComboBox): w.setCurrentText(str(value))
            elif isinstance(w, QtWidgets.QCheckBox): w.setChecked(bool(value))
            elif w is not None: w.setValue(value)

    def set_status(self, state, detail=""):
        text, color, _ = STATUS_STYLE[state]
        self.status.setText(text + (f" · {detail}" if detail else ""));
        self.status.setStyleSheet(f"background:{color};color:ADR-0111;font-weight:bold")

    def show_preview(self, path):
        if not path: return
        movie = QtGui.QMovie(str(path)) if str(path).lower().endswith(".gif") else None
        if movie and movie.isValid(): self.preview.setMovie(movie); self._movie = movie; movie.start()
        else:
            pixmap = QtGui.QPixmap(str(path)); self.preview.setPixmap(pixmap.scaled(self.preview.size(), QtCore.Qt.AspectRatioMode.KeepAspectRatio, QtCore.Qt.TransformationMode.SmoothTransformation))


class EmbeddedPanelWidget(NodeBaseWidget):
    def __init__(self, definition, parent=None):
        super().__init__(parent, name="node_parameters", label="")
        self.panel = ParameterPanel(definition)
        self.set_custom_widget(self.panel)

    def get_value(self): return self.panel.values()
    def set_value(self, value): self.panel.set_values(value or {})


class StudioNode(BaseNode):
    __identifier__ = "anime_gif"; NODE_NAME = "媒体节点"; KIND = ""
    def __init__(self):
        super().__init__(); self.definition = DEFINITIONS_BY_KIND[self.KIND]
        # self.base_color = CATEGORY_COLORS[self.definition.category]  # 此处设定node背景颜色为属性色
        # self.set_color(*self.base_color)
        for port in self.definition.inputs: self.add_input(port.name, display_name=False, color=PORT_COLORS[port.type])
        for port in self.definition.outputs: self.add_output(port.name, display_name=False, color=PORT_COLORS[port.type])
        self.params = self.definition.default_params()
        for name, value in self.params.items(): self.create_property(name, value)
        self.embedded = EmbeddedPanelWidget(self.definition)
        self.add_custom_widget(self.embedded)
        self.embedded.setParentItem(self.view)
        self.panel = self.embedded.panel; self.output_data = None; self.dirty = True; self.preview_output = None
        self.set_status("dirty")

    def set_status(self, state, detail=""):
        self.panel.set_status(state, detail)
        _, _, color = STATUS_STYLE[state]
        # self.set_color(*color)  # 此处可设定node背景色


def make_node_class(definition):
    return type(f"{definition.kind.title().replace('_', '')}Node", (StudioNode,), {"NODE_NAME": definition.title, "KIND": definition.kind})


NODE_CLASSES = tuple(make_node_class(d) for d in NODE_DEFINITIONS)


class HelpWidget(QtWidgets.QWidget):
    def __init__(self):
        super().__init__(); layout = QtWidgets.QVBoxLayout(self)
        self.title = QtWidgets.QLabel("节点说明"); self.title.setStyleSheet("font-size:18px;font-weight:bold")
        self.category = QtWidgets.QLabel(); self.text = QtWidgets.QLabel("选择节点以查看用途与操作说明。")
        self.text.setWordWrap(True); self.text.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.title); layout.addWidget(self.category); layout.addWidget(self.text, 1)

    def show_node(self, node):
        self.title.setText(node.definition.title); self.category.setText(f"类型：{node.definition.category.value}"); self.text.setText(NODE_HELP.get(node.KIND, ""))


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
        center = viewer.mapToScene(viewer.viewport().rect().topLeft()*0.8+viewer.viewport().rect().center()*0.2)  # 从视图左上方新建
        node = self.graph.create_node(f"anime_gif.{kind.title().replace('_', '')}Node")
        node.set_pos(center.x() , center.y())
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
            plan.append((current.id, current.KIND, params, upstream))
        return plan

    def _execute_plan(self, plan):
        produced = {}
        for node_id, kind, params, upstream in plan:
            inputs = [produced[value] if source == "planned" else value for source, value in upstream]
            produced[node_id] = execute_node(kind, inputs, params, self.backend)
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
        self.active_request = (node.id, [node], node); self.worker.submit(node.id, lambda: execute_node("gif_export", list(upstream), params, self.backend))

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
