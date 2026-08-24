"""节点参数面板：按参数定义 isinstance 分派控件，含运行/导出按钮与预览区。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6 import QtCore, QtGui, QtWidgets
import qtawesome as qta

from ..media.media_info import format_bytes, gif_playback_info
from ..ui.settings_manager import ALPHA_BG, ALPHA_BG_CHECKER
from .crop_overlay import CropOverlayWidget
from .razor_strip import RazorStripWidget
from .definitions import (
    BoolParam,
    ChoiceParam,
    ColorParam,
    FileParam,
    IntParam,
    NodeDefinition,
    ParamDefinition,
)
from .preview_widgets import CheckerPreviewLabel, GifPreviewPlayer
from .widgets import ColorPickerWidget, FilePathWidget, SliderSpinBox, StudioComboBox

class ParameterPanel(QtWidgets.QWidget):
    changed = QtCore.Signal(dict)
    run_requested = QtCore.Signal()
    export_requested = QtCore.Signal()
    geometry_changed = QtCore.Signal()
    # 连续控件（滑条/可视化裁剪）拖拽手势的开始/结束：MainWindow 据此把整个
    # 手势折叠为一条撤销记录（begin_undo/end_undo 宏），避免逐 tick 压撤销。
    gesture_begin = QtCore.Signal()
    gesture_end = QtCore.Signal()

    PREVIEW_SIZE = 200  # 固定预览框边长（1:1），不随预览内容变化
    # 可视化裁剪模式（crop_overlay=True）：被 CropOverlayWidget 接管的参数名
    # 不再生成滑条行，值由 overlay 直接读写（面板侧为百分比、overlay 内为归一化）。
    # 参数名集合由**节点定义的 params 派生**（裁剪节点声明即唯一源头），
    # 不再维护与节点声明平行的常量表（曾因 CropNode 改参数名需两处同步）。
    RESULT_PREVIEW_SIZE = 96  # 裁剪结果缩略图边长（随拖拽实时更新，不依赖运行）
    # 自定义 GIF 播放器（GifPreviewPlayer）的适用范围：带透明索引的小尺寸 GIF。
    # 估算 RGBA 内存 = 帧数 × 宽 × 高 × 4，超过预算或帧数过多时回退 QMovie
    # 流式播放（big.gif 1185 帧 956×488 估算 ≈2.2GB，coalesce ≈8.7s，不可接受）。
    GIF_PREVIEW_MEMORY_BUDGET = 64 * 1024 * 1024
    GIF_PREVIEW_MAX_FRAMES = 512
    RUN_BUTTON_ICON = "fa6s.play"          # 节点「运行」键图标（空闲：播放）
    STOP_BUTTON_ICON = "fa6s.stop" # 节点「运行」键图标（运行中：可中断）
    STATUS_STYLE = {
        "dirty": ("待运行", "#ffbd59", (125, 82, 24)),
        "running": ("运行", "#62b4ff", (38, 88, 133)),
        "clean": ("完成", "#68df91", (31, 108, 62)),
        "error": ("错误", "#ff6868", (135, 38, 45)),
    }

    def __init__(self, definition: NodeDefinition, parent=None, *, export_enabled: bool = False, scrub_frames: bool = False, export_path_param: str | None = None, preview_1to1: bool = False, crop_overlay: bool = False, razor_strip: bool = False, preview_bg_param: str | None = None):
        super().__init__(parent)
        self.definition = definition
        self.widgets: dict[str, QtWidgets.QWidget] = {}
        self._scrub_frames = scrub_frames
        self._preview_1to1 = preview_1to1
        self._crop_overlay = crop_overlay
        # 序列剃刀模式（razor_strip=True）：被 RazorStripWidget 接管的参数名
        # （「切割帧」cut）不再生成数值行，值由胶片条拖拽直接读写——参数名
        # 由**节点定义的 params 派生**（剃刀节点声明即唯一源头），不维护
        # 与节点声明平行的常量表（与 crop_overlay 同约定）。
        self._razor_strip = razor_strip
        self._razor_param = next((p.name for p in definition.params), None) if razor_strip else None
        self._razor_frames: list[str] = []
        # 透明背景显示选项（如 1:1 查看节点的「透明背景」勾选框）：参数名
        # 对应的 bool 控件变化时只刷新预览框背景色，不触发运行。
        self._preview_bg_param = preview_bg_param
        # 默认绿幕色与设置管理器同源（settings_manager.ALPHA_BG 选项组的默认值）；
        # 绑定节点时由 MainWindow 按当前设置注入（绿幕/品红）。
        self._preview_bg_color = ALPHA_BG.default
        # 可视化裁剪接管的参数名：仅数值型（left/top/right/bottom）由 overlay
        # 直接读写（面板侧为百分比、overlay 内为归一化）；choice 型参数
        # （如「纵横比」下拉）保留为普通参数行并与 overlay 联动锁定比例。
        # 参数名集合由**节点定义的 params 派生**（裁剪节点声明即唯一源头），
        # 不再维护与节点声明平行的常量表（曾因 CropNode 改参数名需两处同步）。
        self._crop_overlay_params = (
            tuple(p.name for p in definition.params if not isinstance(p, ChoiceParam)) if crop_overlay else ()
        )
        # crop_overlay 模式下的纵横比参数（choice 型）：联动 overlay 锁定。
        self._aspect_param: str | None = None
        self._aspect_param_def: ParamDefinition | None = None
        if crop_overlay:
            self._aspect_param_def = next(
                (p for p in definition.params if isinstance(p, ChoiceParam)), None
            )
            self._aspect_param = self._aspect_param_def.name if self._aspect_param_def else None
        self._frames: list[str] = []
        form = QtWidgets.QFormLayout(self)
        form.setContentsMargins(8, 8, 8, 8)
        for parameter in definition.params:
            if parameter.name == export_path_param:
                continue  # 该参数行延后到“导出到指定路径”按钮上方
            if crop_overlay and parameter.name in self._crop_overlay_params:
                continue  # 可视化裁剪：参数由 overlay 控件接管，不生成滑条行
            if razor_strip and parameter.name == self._razor_param:
                continue  # 序列剃刀：切割位置由胶片条拖拽设置，不生成数值行
            widget = self.make_parameter_widget(parameter)
            self.widgets[parameter.name] = widget
            form.addRow(parameter.label, widget)
        if crop_overlay:
            # 可视化裁剪面板：源图 + 红色裁剪线（可拖拽）+ 结果缩略图 + 数值只读。
            # 预览框默认 1:1（素材物理像素 ÷ DPR，跟随图片，交互直面原始像素）；
            # 传 preview_1to1=False 可退回旧「固定 200×200 等比适配」交互区。
            self.crop_overlay = CropOverlayWidget()
            self.crop_overlay.set_1to1(self._preview_1to1)
            self.crop_overlay.values_changed.connect(self._on_crop_overlay_changed)
            self.crop_overlay.gesture_begin.connect(self.gesture_begin)
            self.crop_overlay.gesture_end.connect(self.gesture_end)
            # 1:1 框跟随图片尺寸变化 → 面板几何变化 → 节点重排（与预览标签同约定）。
            self.crop_overlay.geometry_changed.connect(self.geometry_changed.emit)
            # 纵横比下拉（choice 参数）变化 → 同步 overlay 锁定并重投影裁剪框。
            if self._aspect_param is not None:
                widget = self.widgets.get(self._aspect_param)
                if widget is not None:
                    widget.currentTextChanged.connect(self._on_crop_aspect_changed)
            self.result_preview = QtWidgets.QLabel("—")
            self.result_preview.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self.result_preview.setFixedSize(self.RESULT_PREVIEW_SIZE, self.RESULT_PREVIEW_SIZE)
            self.result_preview.setStyleSheet("background:#14161a;border:1px solid #444;color:#8a9099;")
            self.crop_readout = QtWidgets.QLabel("左 0% · 上 0% · 右 100% · 下 100%")
            self.crop_readout.setWordWrap(True)
            self.crop_readout.setStyleSheet("color:#ff8a8a;")
        else:
            self.preview = CheckerPreviewLabel("无预览")
            self.preview.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            # 1:1 查看节点按素材原始像素尺寸 1:1 显示（÷ 当前标签 DPR）；
            # 其余节点预览框固定 200×200（只缩不放，逻辑单位随 UI 缩放）。
            # 背景/边框由标签自绘（CheckerPreviewLabel），不设样式表
            # （QSS border 在分数 DPR 下亚像素偏移，见预览 DPI 修复）。
            self.preview.set_1to1(self._preview_1to1)
            self.preview.set_fit_box(self.PREVIEW_SIZE, self.PREVIEW_SIZE)
            self.preview.geometry_changed.connect(self.geometry_changed.emit)
        if razor_strip:
            # 序列剃刀面板：胶片条 + 可拖动剃刀线 + 切割处两侧帧实时预览 +
            # 切割位置只读。帧由 MainWindow 按上游序列喂入（set_razor_frames）。
            self.razor_strip = RazorStripWidget()
            self.razor_strip.cut_changed.connect(self._on_razor_cut_changed)
            self.razor_strip.gesture_begin.connect(self.gesture_begin)
            self.razor_strip.gesture_end.connect(self.gesture_end)
            # 两侧预览（96×96 适配框）：段A末帧（切割线左侧）/ 段B首帧（右侧），
            # 拖拽剃刀线时实时更新，不依赖运行。
            def _side_preview(caption: str):
                column = QtWidgets.QVBoxLayout()
                column.setContentsMargins(0, 0, 0, 0)
                cap = QtWidgets.QLabel(caption)
                cap.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                cap.setStyleSheet("color:#b8bdc7;")
                label = CheckerPreviewLabel("—")
                label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                label.set_fit_box(self.RESULT_PREVIEW_SIZE, self.RESULT_PREVIEW_SIZE)
                column.addWidget(cap)
                column.addWidget(label, 1)
                wrap = QtWidgets.QWidget()
                wrap.setLayout(column)
                return wrap, label
            side_a, self.razor_preview_a = _side_preview("段A末帧")
            side_b, self.razor_preview_b = _side_preview("段B首帧")
            sides = QtWidgets.QHBoxLayout()
            sides.setContentsMargins(0, 0, 0, 0)
            sides.addWidget(side_a, 1)
            sides.addWidget(side_b, 1)
            self.razor_sides_row = QtWidgets.QWidget()
            self.razor_sides_row.setLayout(sides)
            self.razor_readout = QtWidgets.QLabel("切割位置：—")
            self.razor_readout.setWordWrap(True)
            self.razor_readout.setStyleSheet("color:#ff8a8a;")
        if scrub_frames:
            self.frame_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
            self.frame_slider.setEnabled(False)
            self.frame_slider.valueChanged.connect(self._on_scrub)
            self.frame_label = QtWidgets.QLabel("—")
            scrub_row = QtWidgets.QHBoxLayout()
            scrub_row.addWidget(self.frame_slider, 1)
            scrub_row.addWidget(self.frame_label)
            form.addRow(scrub_row)
        self.node_info = QtWidgets.QLabel("上次运行耗时：—\n缓存大小：0 B")
        self.node_info.setWordWrap(True)
        self.node_info.setStyleSheet("color:#b8bdc7;background:#202329;padding:5px;border-radius:3px")
        self.run_button = QtWidgets.QToolButton()
        # self.run_button.setIconSize(QtCore.QSize(16, 16))
        self.set_run_button_state(False)
        self.export_button = QtWidgets.QPushButton("导出…", self)
        self.export_button.setVisible(export_enabled)
        self.status = QtWidgets.QToolButton()
        actions = QtWidgets.QHBoxLayout()
        actions.addWidget(self.run_button)
        actions.addWidget(self.status)
        if self._razor_strip:
            form.addRow(self.razor_strip)
            form.addRow(self.razor_sides_row)
            form.addRow(self.razor_readout)
        elif self._crop_overlay:
            form.addRow(self.crop_overlay)
            form.addRow("结果", self.result_preview)
            form.addRow("数值", self.crop_readout)
        else:
            form.addRow(self.preview)
        if export_path_param:
            parameter = next(p for p in definition.params if p.name == export_path_param)
            widget = self.make_parameter_widget(parameter)
            self.widgets[parameter.name] = widget
            form.addRow(parameter.label, widget)
        form.addRow(self.export_button)
        form.addRow(actions)
        form.addRow(self.node_info)
        self.run_button.clicked.connect(self.run_requested)
        self.export_button.clicked.connect(self.export_requested)
        self._wire_enablement()
        self.set_status("dirty")

    # --- 互斥启用规则：依赖参数取值不满足时，对应控件置灰（disabled）---

    def _wire_enablement(self) -> None:
        """按 ParamDefinition.enabled_when 建立依赖并刷新启用状态。

        只在依赖参数变化时刷新，不触发 changed（置灰/恢复不会引发运行）。
        """
        self._enable_rules: dict[str, tuple[str, tuple[str, ...]]] = {}
        for parameter in self.definition.params:
            if parameter.enabled_when is not None:
                self._enable_rules[parameter.name] = parameter.enabled_when
        if not self._enable_rules:
            return
        watched = {rule[0] for rule in self._enable_rules.values()}
        for name in watched:
            widget = self.widgets.get(name)
            signal = self._widget_change_signal(widget)
            if signal is not None:
                signal.connect(lambda _value: self._refresh_enablement())
        self._refresh_enablement()

    @staticmethod
    def _widget_change_signal(widget):
        """返回控件的主变更信号（用于互斥规则监听依赖参数）。"""
        if isinstance(widget, QtWidgets.QComboBox):
            return widget.currentTextChanged
        if isinstance(widget, QtWidgets.QCheckBox):
            return widget.toggled
        if isinstance(widget, (QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox, SliderSpinBox)):
            return widget.valueChanged
        return None

    def _refresh_enablement(self) -> None:
        """按当前参数值刷新各控件的启用状态（互斥时不可调整）。"""
        values = self.values()
        for name, (watch, allowed) in self._enable_rules.items():
            widget = self.widgets.get(name)
            if widget is not None:
                widget.setEnabled(values.get(watch) in allowed)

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
        if isinstance(parameter, FileParam):
            widget = FilePathWidget(parameter)
            widget.edit.setText(str(parameter.default))
            widget.changed.connect(lambda _value: self.changed.emit(self.values()))
            return widget
        if isinstance(parameter, ColorParam):
            widget = ColorPickerWidget(parameter)
            widget.changed.connect(lambda _value: self.changed.emit(self.values()))
            return widget
        if isinstance(parameter, ChoiceParam):
            widget = StudioComboBox()
            widget.addItems(parameter.choices)
            widget.setCurrentText(str(parameter.default))
            widget.currentTextChanged.connect(lambda _value: self.changed.emit(self.values()))
            return widget
        if isinstance(parameter, BoolParam):
            widget = QtWidgets.QCheckBox()
            widget.setChecked(bool(parameter.default))
            if parameter.name == self._preview_bg_param:
                # 透明背景显示选项：只刷新预览框背景色，不触发 changed/运行。
                widget.toggled.connect(lambda _value: self._refresh_preview_bg())
            else:
                widget.toggled.connect(lambda _value: self.changed.emit(self.values()))
            return widget
        # 数值参数（IntParam / FloatParam）
        is_int = isinstance(parameter, IntParam)
        if parameter.widget == "spin":
            # 仅数值框（无滑条）：用于截取节点的“持续秒数/帧数”等数值输入。
            widget = QtWidgets.QSpinBox() if is_int else QtWidgets.QDoubleSpinBox()
            if not is_int:
                widget.setDecimals(1)
            if parameter.minimum is not None:
                widget.setMinimum(parameter.minimum)
            if parameter.maximum is not None:
                widget.setMaximum(parameter.maximum)
            widget.setKeyboardTracking(False)  # 键盘编辑仅在提交时发值（见 SliderSpinBox 注释）
            widget.setValue(parameter.default)
            widget.valueChanged.connect(lambda _value: self.changed.emit(self.values()))
            return widget
        if parameter.minimum is not None and parameter.maximum is not None:
            widget = SliderSpinBox(
                float(parameter.minimum), float(parameter.maximum), float(parameter.default), is_int
            )
            widget.valueChanged.connect(lambda _value: self.changed.emit(self.values()))
            # 滑条拖拽手势 → 面板手势 → MainWindow 撤销宏折叠（整个拖拽 = 一条撤销）。
            widget.gesture_begin.connect(self.gesture_begin)
            widget.gesture_end.connect(self.gesture_end)
            return widget
        widget = QtWidgets.QSpinBox() if is_int else QtWidgets.QDoubleSpinBox()
        widget.setKeyboardTracking(False)  # 键盘编辑仅在提交时发值（见 SliderSpinBox 注释）
        widget.setValue(parameter.default)
        widget.valueChanged.connect(lambda _value: self.changed.emit(self.values()))
        return widget

    def values(self) -> dict[str, Any]:
        result = {}
        for parameter in self.definition.params:
            if self._crop_overlay and parameter.name in self._crop_overlay_params:
                continue  # 由 crop_overlay 的归一化值换算为百分比（下方统一处理）
            widget = self.widgets.get(parameter.name)
            if widget is None:
                continue  # 安全兜底（不应发生）
            if isinstance(widget, FilePathWidget):
                result[parameter.name] = widget.edit.text()
            elif isinstance(widget, QtWidgets.QComboBox):
                result[parameter.name] = widget.currentText()
            elif isinstance(widget, QtWidgets.QCheckBox):
                result[parameter.name] = widget.isChecked()
            else:
                result[parameter.name] = widget.value()
        if self._crop_overlay:
            for name, value in self.crop_overlay.values().items():
                result[name] = round(value * 100.0, 2)
        if self._razor_strip and self._razor_param:
            result[self._razor_param] = self.razor_strip.cut()
        return result

    def set_values(self, values: dict[str, Any]) -> None:
        # 纵横比先于裁剪值生效：overlay 的投影依赖锁定状态，若先写裁剪值，
        # 随后的 set_aspect_ratio 会把存档裁剪值重投影（违背“存档即所见”）。
        if self._aspect_param and self._aspect_param in values:
            label = str(values[self._aspect_param])
            ratio = (
                self._aspect_param_def.options.value_of(label)
                if self._aspect_param_def is not None and self._aspect_param_def.options is not None
                else None
            )
            self.crop_overlay.set_aspect_ratio(ratio, label=label)
        for name, value in values.items():
            if self._crop_overlay and name in self._crop_overlay_params:
                continue  # 由 crop_overlay 接管（下方统一写入）
            widget = self.widgets.get(name)
            if isinstance(widget, FilePathWidget):
                widget.edit.setText(str(value))
            elif isinstance(widget, QtWidgets.QComboBox):
                widget.setCurrentText(str(value))
            elif isinstance(widget, QtWidgets.QCheckBox):
                widget.setChecked(bool(value))
            elif widget is not None:
                widget.setValue(value)
        if self._crop_overlay:
            overlay_values = {
                name: float(value) / 100.0
                for name, value in values.items()
                if name in self._crop_overlay_params
            }
            if overlay_values:
                self.crop_overlay.set_values(overlay_values)
            self._refresh_crop_ui(self.crop_overlay.values())
        if self._razor_strip and self._razor_param in values:
            self.razor_strip.set_cut(int(values[self._razor_param]))
            self._refresh_razor_ui()
        self._refresh_preview_bg()

    def set_preview_bg_color(self, color: str) -> None:
        """注入透明背景色（绿幕/品红，来自设置管理器）；刷新当前预览框背景。"""
        self._preview_bg_color = color
        self._refresh_preview_bg()

    def _refresh_preview_bg(self) -> None:
        """按透明背景勾选状态刷新预览框底纹（纯显示选项，不触发运行）。

        - 未勾选：默认深色背景；
        - 勾选 + 纯色（绿幕/品红）：预览框背景使用注入的透明背景色，
          透明像素直接透出背景色；
        - 勾选 + 棋盘格（设置中可选）：预览框绘制 PS 式棋盘格底纹
          （固定格子设备像素尺寸，不受预览框尺寸/长宽比影响）。

        背景/边框由 CheckerPreviewLabel 自绘（不设样式表）。
        """
        if not self._preview_bg_param or self._crop_overlay:
            return
        enabled = bool(self.values().get(self._preview_bg_param))
        if enabled and self._preview_bg_color == ALPHA_BG_CHECKER:
            self.preview.set_bg_color(None)
            self.preview.set_checker_enabled(True)
        else:
            self.preview.set_checker_enabled(False)
            if enabled:
                self.preview.set_bg_color(self._preview_bg_color)
            else:
                self.preview.set_bg_color(None)

    def set_status(self, state: str, detail: str = "") -> None:
        text, color, _ = self.STATUS_STYLE[state]
        self.status.setText(text + (f" {detail}" if detail else ""))
        self.status.setStyleSheet(f"background:{color};color:ADR-0111;font-weight:bold")
        # 运行键外观跟随节点状态：运行中变为红色停止图标（可中断），
        # 空闲恢复播放图标。图标本身由 qtawesome 提供，不再使用 Qt 内置箭头。
        self.set_run_button_state(state == "running")

    def set_run_button_state(self, running: bool) -> None:
        """节点「运行」键外观：空闲=播放图标（点击运行）；运行中=停止图标（点击中断）。"""
        if running:
            self.run_button.setIcon(qta.icon(self.STOP_BUTTON_ICON, color="red"))
            self.run_button.setToolTip("停止运行")
        else:
            self.run_button.setIcon(qta.icon(self.RUN_BUTTON_ICON, ))
            self.run_button.setToolTip("运行节点")

    def set_sequence_frames(self, frames: list[str]) -> None:
        """Feed decoded sequence frames to the preview scrubber (if enabled).

        传入空列表 = 清空滑条状态（禁用滑条、复位范围与标签）：结果不携带
        帧时（如 1:1 查看节点改显 GIF/视频清单项）必须清空，否则旧序列帧
        残留会导致「串台」（拖动滑条显示上一轮的帧，见 ui._feed_sequence_frames）。
        """
        if not self._scrub_frames:
            return
        self._frames = list(frames or [])
        if not self._frames:
            self.frame_slider.setEnabled(False)
            self.frame_slider.setRange(0, 0)
            self.frame_slider.setValue(0)
            self.frame_label.setText("—")
            return
        self.frame_slider.setEnabled(True)
        self.frame_slider.setRange(0, len(self._frames) - 1)
        self.frame_slider.setValue(0)
        self._on_scrub(0)

    def _on_scrub(self, index: int) -> None:
        if not (0 <= index < len(self._frames)):
            return
        self.frame_label.setText(f"帧 {index + 1}/{len(self._frames)}")
        self.show_preview(self._frames[index])

    def show_preview(self, path: str | Path | None) -> None:
        # A QMovie keeps its source file open on Windows.  Always detach the
        # previous preview before replacing it, otherwise old cache files stay
        # locked even though a different preview is visible.
        self.release_preview()
        if not path:
            return
        if self._razor_strip:
            # 剃刀条面板：帧由 set_razor_frames 喂入（MainWindow 按上游序列），
            # 这里仅按当前切割刷新两侧预览与只读（拖拽/程序化/运行完成共用）。
            self._refresh_razor_ui()
            return
        if self._crop_overlay:
            # 可视化裁剪：overlay 显示「未应用本节点裁剪」的源图（由
            # MainWindow.preview_path_for_node 提供），结果缩略图按当前
            # 参数实时裁剪源图（拖拽时亦即时更新，不依赖运行）。
            self.crop_overlay.set_image(path)
            self._refresh_crop_ui(self.crop_overlay.values())
            return
        if str(path).lower().endswith(".gif"):
            # 带透明的 GIF 走自定义播放器（透明区域与序列预览一致）；其余回退 QMovie。
            info = gif_playback_info(str(path))
            if self._should_use_custom_gif_player(info) and self._start_custom_gif_player(str(path), info):
                return
            movie = QtGui.QMovie(str(path))
            if movie and movie.isValid():
                # QMovie 不 setMovie（QLabel 按帧物理尺寸绘制，高 DPI 无法
                # 1:1、逻辑尺寸 < 帧尺寸时裁剪）：frameChanged → currentPixmap
                # → set_content，由预览标签统一做 DPR 感知绘制/定框。
                self._movie = movie
                movie.frameChanged.connect(self._on_movie_frame)
                movie.jumpToFrame(0)
                self._on_movie_frame(0)
                movie.start()
                return
        pixmap = QtGui.QPixmap(str(path))
        if pixmap.isNull():
            return
        self.preview.set_content(pixmap)

    # --- 自定义 GIF 播放器（透明区域正确显示；Qt QMovie 会忽略透明色索引） ---

    def _should_use_custom_gif_player(self, info: dict | None) -> bool:
        """是否用自定义播放器：GIF 声明了透明索引，且估算解码成本在预算内。"""
        if info is None or info["transparent_index"] is None:
            return False
        estimated = info["frame_count"] * info["width"] * info["height"] * 4
        return (
            info["frame_count"] <= self.GIF_PREVIEW_MAX_FRAMES
            and estimated <= self.GIF_PREVIEW_MEMORY_BUDGET
        )

    def _start_custom_gif_player(self, path: str, info: dict) -> bool:
        """启动 Wand 解码的自定义 GIF 播放器；失败返回 False（调用方回退 QMovie）。"""
        player = GifPreviewPlayer(self)
        loop = info["loop"] if info["loop"] is not None else 1  # 未声明循环 → 播放一次
        if not player.start(path, info["durations_ms"], loop, self._on_gif_frame):
            player.deleteLater()
            return False
        self._gif_player = player
        return True

    def _on_movie_frame(self, _frame: int) -> None:
        """QMovie 回退路径每帧回调：currentPixmap → set_content（标签统一定框/绘制）。"""
        movie = getattr(self, "_movie", None)
        if movie is None:
            return
        pixmap = movie.currentPixmap()
        if pixmap is not None and not pixmap.isNull():
            self.preview.set_content(pixmap)

    def _on_gif_frame(self, raw: bytes, width: int, height: int) -> None:
        """自定义播放器每帧回调：把 RGBA 字节显示到预览框（透明区域保留 alpha）。"""
        image = QtGui.QImage(raw, width, height, width * 4, QtGui.QImage.Format.Format_RGBA8888)
        if image.isNull():
            return
        image = image.copy()  # 与原始 bytes 缓冲解耦
        pixmap = QtGui.QPixmap.fromImage(image)
        # 1:1/适配统一由标签处理：set_content 在帧尺寸不变时不重排节点
        # （GIF 帧尺寸恒定，逐帧 setFixedSize 会把每帧变成一次完整的节点
        # 重排——sync_geometry → draw_node → align_widgets，空转数分钟后
        # 有几率在 Qt/shiboken 侧触发原生访问违例 0xC0000005）。
        self.preview.set_content(pixmap)

    def release_preview(self) -> None:
        if self._razor_strip:
            # 剃刀条帧由 set_razor_frames 显式管理——清空会误伤上游源
            # （show_preview 每次都会先 release）；只清两侧预览与只读。
            self.razor_preview_a.clear_content()
            self.razor_preview_b.clear_content()
            self.razor_readout.setText("切割位置：—")
            return
        if self._crop_overlay:
            # 可视化裁剪：清空 overlay 源图与结果缩略图。
            self.crop_overlay.set_image(None)
            self.result_preview.setPixmap(QtGui.QPixmap())
            self.result_preview.setText("—")
            return
        player = getattr(self, "_gif_player", None)
        if player is not None:
            player.stop()
            player.deleteLater()
            self._gif_player = None
        movie = getattr(self, "_movie", None)
        if movie is not None:
            movie.stop()
            movie.setFileName("")
            movie.deleteLater()
            self._movie = None
        # 清空内容并复位 1:1 框尺寸（标签内静默复位，不触发重排）。
        self.preview.clear_content()

    def refresh_preview_dpr(self, dpr: float) -> None:
        """窗口跨屏/系统缩放变化后重建 1:1 预览：按显式 DPR 重算框尺寸并重绘。

        仅 1:1 面板需要（框 = 素材物理像素 ÷ 当前 DPR，跟随所在屏幕缩放）；
        固定 200×200 缩略图框不依赖 DPR，跳过。显式传窗口句柄的实时 DPR
        （嵌入代理的标签 devicePixelRatioF 跨屏后实测不更新）。可视化裁剪
        overlay 为 1:1 时同样重建（与预览标签同约定）。
        """
        if not self._preview_1to1:
            return
        if self._crop_overlay:
            overlay = getattr(self, "crop_overlay", None)
            if overlay is not None:
                overlay.refresh_dpr(dpr)
            return
        preview = getattr(self, "preview", None)
        if preview is not None:
            preview.refresh_dpr(dpr)

    def set_preview_playing(self, playing: bool) -> None:
        """暂停/恢复预览动画播放（窗口最小化/非前台时由 MainWindow 调用）。

        - 自定义 GIF 播放器（``GifPreviewPlayer``）→ 停止/重启帧定时器；
        - QMovie 回退播放 → ``setPaused``；
        - 静态图片/无预览 → 空操作。暂停时当前帧保持显示，恢复后继续播放。
        """
        player = getattr(self, "_gif_player", None)
        if player is not None:
            if playing:
                player.resume()
            else:
                player.pause()
        movie = getattr(self, "_movie", None)
        if movie is not None:
            movie.setPaused(not playing)

    # --- 可视化裁剪（crop_overlay）：拖拽回调 / 缩略图 / 数值只读 ---

    def _on_crop_overlay_changed(self, values: dict) -> None:
        """overlay 拖拽回调：刷新缩略图与数值只读，并按面板惯例发出 changed（百分比）。"""
        self._refresh_crop_ui(values)
        self.changed.emit(self.values())

    def _on_crop_aspect_changed(self, label: str) -> None:
        """纵横比下拉变化：锁定 overlay 并把当前裁剪框重投影到新比例。

        注意：下拉框的通用连接（make_parameter_widget）已发过一次 changed，
        当时裁剪值还是旧值；这里的第二次 changed 携带重投影后的裁剪值，
        MainWindow 最终写入的 left/top/right/bottom 是投影后的值。
        """
        ratio = (
            self._aspect_param_def.options.value_of(label)
            if self._aspect_param_def is not None and self._aspect_param_def.options is not None
            else None
        )
        self.crop_overlay.set_aspect_ratio(ratio, label=label)
        self._refresh_crop_ui(self.crop_overlay.values())
        self.changed.emit(self.values())

    def _refresh_crop_ui(self, values: dict) -> None:
        """刷新裁剪节点的结果缩略图与数值只读（不触发 changed，拖拽/程序化共用）。"""
        self.crop_readout.setText(
            f"左 {values['left'] * 100:.1f}% · 上 {values['top'] * 100:.1f}% · "
            f"右 {values['right'] * 100:.1f}% · 下 {values['bottom'] * 100:.1f}%"
        )
        pixmap = self.crop_overlay.source_pixmap()
        if pixmap is None or pixmap.isNull():
            self.result_preview.setPixmap(QtGui.QPixmap())
            self.result_preview.setText("—")
            return
        rect = CropOverlayWidget.crop_rect(values, pixmap.size())
        cropped = pixmap.copy(rect)
        self.result_preview.setPixmap(cropped.scaled(
            self.RESULT_PREVIEW_SIZE,
            self.RESULT_PREVIEW_SIZE,
            QtCore.Qt.AspectRatioMode.KeepAspectRatio,
            QtCore.Qt.TransformationMode.SmoothTransformation,
        ))

    # --- 序列剃刀（razor_strip）：拖拽回调 / 两侧帧预览 / 只读 ---

    def set_razor_frames(self, frames: list[str]) -> None:
        """喂入剃刀条帧路径（上游序列产物，未应用本节点切割）；空列表 = 清空。"""
        self._razor_frames = list(frames or [])
        self.razor_strip.set_frames(self._razor_frames)
        self._refresh_razor_ui()

    def razor_cut(self) -> int:
        """当前切割边界（0 基切片下标，供 ui 取切割处帧路径）。"""
        return self.razor_strip.cut()

    def _on_razor_cut_changed(self, _cut: int) -> None:
        """剃刀条拖拽回调：刷新两侧预览并按面板惯例发出 changed（携带 cut）。"""
        self._refresh_razor_ui()
        self.changed.emit(self.values())

    def _refresh_razor_ui(self) -> None:
        """刷新剃刀节点两侧帧预览与切割位置只读（不触发 changed，拖拽/程序化共用）。"""
        cut = self.razor_strip.cut()
        total = self.razor_strip.frame_count()
        if not self._razor_frames or not (1 <= cut <= total - 1):
            self.razor_preview_a.clear_content()
            self.razor_preview_b.clear_content()
            self.razor_readout.setText("切割位置：—")
            return
        a_pixmap = QtGui.QPixmap(self._razor_frames[cut - 1])  # 段A末帧（切割线左侧）
        b_pixmap = QtGui.QPixmap(self._razor_frames[cut])      # 段B首帧（切割线右侧）
        if a_pixmap.isNull() or b_pixmap.isNull():
            self.razor_preview_a.clear_content()
            self.razor_preview_b.clear_content()
            self.razor_readout.setText("切割位置：—")
            return
        self.razor_preview_a.set_content(a_pixmap)
        self.razor_preview_b.set_content(b_pixmap)
        self.razor_readout.setText(
            f"切割位置：第 {cut} 帧后（段A 1..{cut} / 段B {cut + 1}..{total}）"
        )
