from __future__ import annotations

from abc import ABC, abstractmethod
from copy import deepcopy
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, ClassVar

from NodeGraphQt import BaseNode, NodeBaseWidget
from PySide6 import QtCore, QtGui, QtWidgets

from .backend import MediaBackend
from .media_info import format_bytes


class PortType(str, Enum):
    MANIFEST = "manifest"
    SEQUENCE = "sequence"


class NodeCategory(str, Enum):
    INPUT = "输入"
    PREFORMAT = "预格式化"
    FORMAT = "格式化"
    PROCESS = "一般处理"
    OUTPUT = "输出"


@dataclass(frozen=True)
class PortDefinition:
    name: str
    type: PortType


@dataclass(frozen=True)
class ParamDefinition:
    name: str
    label: str
    kind: str
    default: Any
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class NodeDefinition:
    kind: str
    title: str
    category: NodeCategory
    inputs: tuple[PortDefinition, ...] = ()
    outputs: tuple[PortDefinition, ...] = ()
    params: tuple[ParamDefinition, ...] = ()

    def default_params(self) -> dict[str, Any]:
        return {parameter.name: deepcopy(parameter.default) for parameter in self.params}


class SliderSpinBox(QtWidgets.QWidget):
    valueChanged = QtCore.Signal(float)

    def __init__(self, minimum: float, maximum: float, value: float, integer: bool = False, parent=None):
        super().__init__(parent)
        self.integer = integer
        self.factor = 1 if integer else 10
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.slider.setRange(round(minimum * self.factor), round(maximum * self.factor))
        self.spin = QtWidgets.QSpinBox() if integer else QtWidgets.QDoubleSpinBox()
        if not integer:
            self.spin.setDecimals(1)
        self.spin.setRange(minimum, maximum)
        self.spin.setFixedWidth(72)
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.spin)
        self.slider.valueChanged.connect(self._from_slider)
        self.spin.valueChanged.connect(self._from_spin)
        self.setValue(value)

    def _from_slider(self, raw: int) -> None:
        value = raw / self.factor
        blocker = QtCore.QSignalBlocker(self.spin)
        self.spin.setValue(value)
        del blocker
        self.valueChanged.emit(float(value))

    def _from_spin(self, value: float) -> None:
        blocker = QtCore.QSignalBlocker(self.slider)
        self.slider.setValue(round(value * self.factor))
        del blocker
        self.valueChanged.emit(float(value))

    def value(self):
        value = self.spin.value()
        return int(value) if self.integer else float(value)

    def setValue(self, value) -> None:
        self.spin.setValue(value)
        self.slider.setValue(round(float(value) * self.factor))


class FilePathWidget(QtWidgets.QWidget):
    changed = QtCore.Signal(str)

    def __init__(self, parameter: ParamDefinition, parent=None):
        super().__init__(parent)
        self.parameter = parameter
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.edit = QtWidgets.QLineEdit()
        self.button = QtWidgets.QPushButton("…", self)
        self.button.setFixedWidth(30)
        layout.addWidget(self.edit, 1)
        layout.addWidget(self.button)
        self.edit.editingFinished.connect(lambda: self.changed.emit(self.edit.text()))
        self.button.clicked.connect(self.browse)

    def browse(self) -> None:
        kind = self.parameter.kind
        if kind == "directory":
            value = QtWidgets.QFileDialog.getExistingDirectory(None, self.parameter.label, self.edit.text())
        elif kind == "save_gif":
            value, _ = QtWidgets.QFileDialog.getSaveFileName(None, self.parameter.label, self.edit.text(), "GIF (*.gif)")
        else:
            filters = {
                "video": "视频 (*.mp4 *.mkv *.mov *.webm *.avi)",
                "gif": "GIF (*.gif)",
                "image": "图片 (*.png *.jpg *.jpeg *.webp *.bmp)",
            }
            value, _ = QtWidgets.QFileDialog.getOpenFileName(
                None, self.parameter.label, self.edit.text(), filters.get(kind, "所有文件 (*)")
            )
        if value:
            self.edit.setText(value)
            self.changed.emit(value)


class ParameterPanel(QtWidgets.QWidget):
    changed = QtCore.Signal(dict)
    run_requested = QtCore.Signal()
    export_requested = QtCore.Signal()
    geometry_changed = QtCore.Signal()

    PREVIEW_MAX_WIDTH = 200
    PREVIEW_MAX_HEIGHT = 200
    STATUS_STYLE = {
        "dirty": ("待运行", "#ffbd59", (125, 82, 24)),
        "running": ("运行", "#62b4ff", (38, 88, 133)),
        "clean": ("完成", "#68df91", (31, 108, 62)),
        "error": ("错误", "#ff6868", (135, 38, 45)),
    }

    def __init__(self, definition: NodeDefinition, parent=None, *, export_enabled: bool = False):
        super().__init__(parent)
        self.definition = definition
        self.widgets: dict[str, QtWidgets.QWidget] = {}
        form = QtWidgets.QFormLayout(self)
        form.setContentsMargins(8, 8, 8, 8)
        for parameter in definition.params:
            widget = self.make_parameter_widget(parameter)
            self.widgets[parameter.name] = widget
            form.addRow(parameter.label, widget)
        self.preview = QtWidgets.QLabel("无预览")
        self.preview.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedSize(200, 200)
        self.preview.setStyleSheet("background:#14161a;border:1px solid #444")
        self.node_info = QtWidgets.QLabel("上次运行耗时：—\n缓存大小：0 B")
        self.node_info.setWordWrap(True)
        self.node_info.setStyleSheet("color:#b8bdc7;background:#202329;padding:5px;border-radius:3px")
        self.run_button = QtWidgets.QToolButton(arrowType=QtCore.Qt.ArrowType.RightArrow)
        self.export_button = QtWidgets.QPushButton("导出到指定路径", self)
        self.export_button.setVisible(export_enabled)
        self.status = QtWidgets.QToolButton()
        actions = QtWidgets.QHBoxLayout()
        actions.addWidget(self.run_button)
        actions.addWidget(self.status)
        form.addRow(self.preview)
        form.addRow(self.export_button)
        form.addRow(actions)
        form.addRow(self.node_info)
        self.run_button.clicked.connect(self.run_requested)
        self.export_button.clicked.connect(self.export_requested)
        self.set_status("dirty")

    def show_runtime_info(self, elapsed_seconds: float | None, cache_bytes: int) -> None:
        if elapsed_seconds is None:
            elapsed = "—"
        elif elapsed_seconds < 1:
            elapsed = f"{elapsed_seconds * 1000:.0f} ms"
        else:
            elapsed = f"{elapsed_seconds:.2f} s"
        self.node_info.setText(f"上次运行耗时：{elapsed}\n缓存大小：{format_bytes(cache_bytes)}")
        self.adjustSize()
        self.geometry_changed.emit()

    def make_parameter_widget(self, parameter: ParamDefinition):
        if parameter.kind in {"video", "gif", "image", "directory", "save_gif"}:
            widget = FilePathWidget(parameter)
            widget.edit.setText(str(parameter.default))
            widget.changed.connect(lambda _value: self.changed.emit(self.values()))
            return widget
        if parameter.kind == "choice":
            widget = QtWidgets.QComboBox()
            widget.addItems(parameter.choices)
            widget.setCurrentText(str(parameter.default))
            widget.currentTextChanged.connect(lambda _value: self.changed.emit(self.values()))
            return widget
        if parameter.kind == "bool":
            widget = QtWidgets.QCheckBox()
            widget.setChecked(bool(parameter.default))
            widget.toggled.connect(lambda _value: self.changed.emit(self.values()))
            return widget
        if parameter.minimum is not None and parameter.maximum is not None:
            widget = SliderSpinBox(
                float(parameter.minimum), float(parameter.maximum), float(parameter.default), parameter.kind == "int"
            )
            widget.valueChanged.connect(lambda _value: self.changed.emit(self.values()))
            return widget
        widget = QtWidgets.QSpinBox() if parameter.kind == "int" else QtWidgets.QDoubleSpinBox()
        widget.setValue(parameter.default)
        widget.valueChanged.connect(lambda _value: self.changed.emit(self.values()))
        return widget

    def values(self) -> dict[str, Any]:
        result = {}
        for parameter in self.definition.params:
            widget = self.widgets[parameter.name]
            if isinstance(widget, FilePathWidget):
                result[parameter.name] = widget.edit.text()
            elif isinstance(widget, QtWidgets.QComboBox):
                result[parameter.name] = widget.currentText()
            elif isinstance(widget, QtWidgets.QCheckBox):
                result[parameter.name] = widget.isChecked()
            else:
                result[parameter.name] = widget.value()
        return result

    def set_values(self, values: dict[str, Any]) -> None:
        for name, value in values.items():
            widget = self.widgets.get(name)
            if isinstance(widget, FilePathWidget):
                widget.edit.setText(str(value))
            elif isinstance(widget, QtWidgets.QComboBox):
                widget.setCurrentText(str(value))
            elif isinstance(widget, QtWidgets.QCheckBox):
                widget.setChecked(bool(value))
            elif widget is not None:
                widget.setValue(value)

    def set_status(self, state: str, detail: str = "") -> None:
        text, color, _ = self.STATUS_STYLE[state]
        self.status.setText(text + (f" {detail}" if detail else ""))
        self.status.setStyleSheet(f"background:{color};color:ADR-0111;font-weight:bold")

    def show_preview(self, path: str | Path | None) -> None:
        # A QMovie keeps its source file open on Windows.  Always detach the
        # previous preview before replacing it, otherwise old cache files stay
        # locked even though a different preview is visible.
        self.release_preview()
        if not path:
            return
        movie = QtGui.QMovie(str(path)) if str(path).lower().endswith(".gif") else None
        if movie and movie.isValid():
            movie.jumpToFrame(0)
            self._resize_preview(movie.currentPixmap().size())
            self.preview.setMovie(movie)
            self._movie = movie
            movie.start()
        else:
            pixmap = QtGui.QPixmap(str(path))
            if pixmap.isNull():
                return
            self._resize_preview(pixmap.size())
            self.preview.setPixmap(pixmap.scaled(
                self.preview.size(),
                QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                QtCore.Qt.TransformationMode.SmoothTransformation,
            ))

    def release_preview(self) -> None:
        movie = getattr(self, "_movie", None)
        if movie is not None:
            movie.stop()
            self.preview.setMovie(None)
            movie.setFileName("")
            movie.deleteLater()
            self._movie = None
        self.preview.setPixmap(QtGui.QPixmap())
        self.preview.clear()
        self.preview.setText("无预览")

    def _resize_preview(self, source_size: QtCore.QSize) -> None:
        if source_size.isEmpty():
            return
        fitted = source_size.scaled(
            self.PREVIEW_MAX_WIDTH,
            self.PREVIEW_MAX_HEIGHT,
            QtCore.Qt.AspectRatioMode.KeepAspectRatio,
        )
        self.preview.setFixedSize(fitted.expandedTo(QtCore.QSize(1, 1)))
        self.adjustSize()
        self.geometry_changed.emit()


class EmbeddedPanelWidget(NodeBaseWidget):
    def __init__(self, panel: ParameterPanel, parent=None):
        super().__init__(parent, name="node_parameters", label="")
        self.panel = panel
        self.set_custom_widget(panel)

    def sync_geometry(self) -> None:
        """Propagate a changing QWidget size through the proxy to NodeGraphQt."""
        self.panel.updateGeometry()
        self.panel.adjustSize()
        container = self.widget()
        if container is not None:
            container.layout().invalidate()
            container.layout().activate()
            container.adjustSize()
            self.resize(container.sizeHint())
        if self.node is not None:
            self.node.view.prepareGeometryChange()
            self.node.view.draw_node()

    def get_value(self):
        return self.panel.values()

    def set_value(self, value):
        self.panel.set_values(value or {})


class StudioNode(BaseNode, ABC):
    """Base for one cohesive node type: declaration, UI factory and algorithm.

    Mirrors the ``TestModule`` convention from GnssUAVApp's TestModuleLib
    (see GBT43504_2023.py / EXAMPLE.py): every concrete subclass declares its
    whole definition inline and passes it to ``super().__init__(
    definition=..., help=...)`` — the parameterless-construction equivalent of
    ``super().__init__(test_type=..., name=..., ...)``. This base stores the
    declaration on ``self`` and provides the shared NodeGraphQt machinery.
    """

    __identifier__ = "anime_gif"
    NODE_NAME = "媒体节点"
    PORT_COLORS: ClassVar[dict[PortType, tuple[int, int, int]]] = {
        PortType.MANIFEST: (200, 100, 0),
        PortType.SEQUENCE: (0, 100, 200),
    }

    def __init__(self, definition: NodeDefinition, *, help: str = ""):
        super().__init__()
        self.definition = definition
        self.help = help
        # NodeGraphQt registers and titles nodes from the class-level NODE_NAME;
        # shadow it with the concrete title so newly created nodes are named
        # after their declaration instead of the base default.
        self.NODE_NAME = definition.title
        for port in self.definition.inputs:
            self.add_input(port.name, display_name=False, color=self.PORT_COLORS[port.type])
        for port in self.definition.outputs:
            self.add_output(port.name, display_name=False, color=self.PORT_COLORS[port.type])
        self.params = self.definition.default_params()
        for name, value in self.params.items():
            self.create_property(name, value)
        self.panel = self.create_panel()
        self.embedded = EmbeddedPanelWidget(self.panel)
        self.add_custom_widget(self.embedded)
        self.embedded.setParentItem(self.view)
        self.panel.geometry_changed.connect(
            lambda: QtCore.QTimer.singleShot(0, self.embedded.sync_geometry)
        )
        self.embedded.sync_geometry()
        self.output_data = None
        self.dirty = True
        self.revision = 0
        self.preview_output = None
        self.output_metadata: dict[str, Any] = {}
        self.last_elapsed_seconds: float | None = None
        self.set_status("dirty")

    @property
    def KIND(self) -> str:
        return self.definition.kind

    def create_panel(self) -> ParameterPanel:
        """Override in a concrete node when its controls need a custom layout."""
        return ParameterPanel(self.definition)

    @classmethod
    @abstractmethod
    def execute(cls, inputs: list[Any], params: dict[str, Any], backend: MediaBackend) -> Any:
        raise NotImplementedError

    @staticmethod
    def require_input(inputs: list[Any]) -> Any:
        if not inputs or inputs[0] is None:
            raise ValueError("节点无输入")
        return inputs[0]

    def set_status(self, state: str, detail: str = "") -> None:
        self.panel.set_status(state, detail)
