"""节点参数面板：按参数定义 isinstance 分派控件，含运行/导出按钮与预览区。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6 import QtCore, QtGui, QtWidgets
import qtawesome as qta

from ..media.media_info import format_bytes, gif_playback_info
from ..ui.fps_meter import note_frame
from ..ui.settings_manager import ALPHA_BG, ALPHA_BG_CHECKER
from .definitions import (
    BoolParam,
    ChoiceParam,
    ColorParam,
    FileParam,
    FloatParam,
    IntParam,
    NodeDefinition,
    ParamDefinition,
    TakeoverParam,
)
from .preview_widgets import ApngPreviewPlayer, CheckerPreviewLabel, GifPreviewPlayer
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
    # 自定义 GIF 播放器（GifPreviewPlayer）的适用范围：带透明索引的小尺寸 GIF。
    # 估算 RGBA 内存 = 帧数 × 宽 × 高 × 4，超过预算或帧数过多时回退 QMovie
    # 流式播放（big.gif 1185 帧 956×488 估算 ≈2.2GB，coalesce ≈8.7s，不可接受）。
    # ADR-0147 复核：**不要为了"提速"调高**——Wand 每帧要 C 级导出全 RGBA
    # （320×240 0.83ms、956×488 8.5ms），而 QMovie 直接给 QPixmap（0.30ms）；
    # 调高只会让更大素材从快路径落到慢路径，仅换来透明度正确的覆盖面对齐。
    GIF_PREVIEW_MEMORY_BUDGET = 64 * 1024 * 1024
    GIF_PREVIEW_MAX_FRAMES = 512
    RUN_BUTTON_ICON = "fa6s.play"          # 节点「运行」键图标（空闲：播放）
    STOP_BUTTON_ICON = "fa6s.stop" # 节点「运行」键图标（运行中：可中断）

    def __init__(self, definition: NodeDefinition, parent=None):
        """面板完全由节点声明驱动（ADR-0109），不再接收构造标志：

        - ``definition.panel``（``PanelSpec``）—— 显示/装饰特征（scrub 滑条、
          1:1 预览、透明背景选项、导出按钮）；
        - ``definition.params`` 里的 ``TakeoverParam`` —— 接管型组件（序列剃刀
          /可视化裁剪等复合控件）统一构造：跳过 ``owned`` 参数常规行、保留
          ``linked`` 参数常规行并联动、按 ``data_source`` 声明外部数据需求。
        """
        super().__init__(parent)
        self.definition = definition
        self.widgets: dict[str, QtWidgets.QWidget] = {}
        # 设置管理器：MainWindow._bind_node 注入（面板构造期尚不存在）；
        # 文件选择行（FilePathWidget）经 panel.settings 读/写「上次导入目录」记忆。
        self.settings = None
        # 预览出帧上限（ADR-0146）：MainWindow 按设置注入（None = 不限）；
        # 上一次喂入的预览路径保留下来，供上限变更时就地重建播放。
        self._fps_limit: int | None = None
        self._preview_path: str | None = None
        # QMovie 路径在限帧命中时只显示首帧（见 _should_freeze_movie）。
        self._movie_static_capped = False
        spec = definition.panel
        self._scrub_frames = spec.scrub_frames
        self._preview_1to1 = spec.preview_1to1
        # 透明背景显示选项（如 1:1 查看节点的「透明背景」勾选框）：参数名
        # 对应的 bool 控件变化时只刷新预览框背景色，不触发运行。
        self._preview_bg_param = spec.preview_bg_param
        export_enabled = spec.export_enabled
        # 纯数值节点（PanelSpec.no_preview）：不生成 200×200 预览框（ADR-0168）。
        self._no_preview = bool(spec.no_preview)
        # 接管型组件：params 里的 TakeoverParam 声明（节点声明即唯一源头）。
        self._takeovers: list[TakeoverParam] = [
            p for p in definition.params if isinstance(p, TakeoverParam)
        ]
        self._takeover_owned = {name for p in self._takeovers for name in p.owned}
        self._takeover_widgets: dict[str, QtWidgets.QWidget] = {}
        # owned 参数里「同时保留常规数值输入行」的子集（editable_owned，ADR-0200）：
        # 参数名 → 所属接管声明。只收数值型声明（IntParam/FloatParam），其它类型
        # 忽略（常规行生成器只支持数值/选项等控件，接管值仍由控件读写）。
        declared_params = {p.name: p for p in definition.params}
        self._mirror_owner: dict[str, TakeoverParam] = {}
        for takeover in self._takeovers:
            if not takeover.editable_owned:
                continue
            for name in takeover.owned:
                if isinstance(declared_params.get(name), (IntParam, FloatParam)):
                    self._mirror_owner[name] = takeover
        # 默认绿幕色与设置管理器同源（settings_manager.ALPHA_BG 选项组的默认值）；
        # 绑定节点时由 MainWindow 按当前设置注入（绿幕/品红）。
        self._preview_bg_color = ALPHA_BG.default
        self._frames: list[str] = []
        form = QtWidgets.QFormLayout(self)
        form.setContentsMargins(8, 8, 8, 8)
        for parameter in definition.params:
            if isinstance(parameter, TakeoverParam):
                continue  # 接管声明：不生成行
            if parameter.name in self._takeover_owned and parameter.name not in self._mirror_owner:
                continue  # 被接管：不生成常规行（值由接管控件统一读写）
            widget = self.make_parameter_widget(parameter)
            self.widgets[parameter.name] = widget
            form.addRow(parameter.label, widget)
        if scrub_frames := spec.scrub_frames:
            self.frame_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
            self.frame_slider.setEnabled(False)
            self.frame_slider.valueChanged.connect(self._on_scrub)
            self.frame_label = QtWidgets.QLabel("—")
            scrub_row = QtWidgets.QHBoxLayout()
            scrub_row.addWidget(self.frame_slider, 1)
            scrub_row.addWidget(self.frame_label)
            form.addRow(scrub_row)
        if self._takeovers:
            # 接管面板：复合控件占据预览区位置（有接管控件则不生成常规预览标签）。
            for param in self._takeovers:
                widget = param.make_widget(self)
                self.widgets[param.name] = widget
                self._takeover_widgets[param.name] = widget
                widget.changed.connect(lambda p=param: self._on_takeover_widget_changed(p))
                if hasattr(widget, "gesture_begin"):
                    widget.gesture_begin.connect(self.gesture_begin)
                    widget.gesture_end.connect(self.gesture_end)
                if hasattr(widget, "geometry_changed"):
                    widget.geometry_changed.connect(self.geometry_changed.emit)
                form.addRow(widget)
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
            if self._no_preview:
                # 纯数值节点：预览框隐藏且不占行（控件对象仍保留，既有预览路径
                # 引用它时不会 AttributeError，只是不显示）。
                self.preview.setVisible(False)
            else:
                form.addRow(self.preview)
        self.node_info = QtWidgets.QLabel("上次运行耗时：—\n缓存大小：0 B")
        self.node_info.setWordWrap(True)
        self.node_info.setStyleSheet("color:#b8bdc7;background:#202329;padding:5px;border-radius:3px")
        self.run_button = QtWidgets.QToolButton()
        # self.run_button.setIconSize(QtCore.QSize(16, 16))
        self.set_run_button_state(False)
        self.export_button = QtWidgets.QPushButton("导出…", self)
        self.export_button.setVisible(export_enabled)
        # 状态不再用文字按钮：改由节点右上角角标表达（status_badge.py）。
        actions = QtWidgets.QHBoxLayout()
        actions.addWidget(self.run_button)
        form.addRow(self.export_button)
        form.addRow(actions)
        form.addRow(self.node_info)
        self.run_button.clicked.connect(self.run_requested)
        self.export_button.clicked.connect(self.export_requested)
        # 端口驱动参数的覆盖集与标题备份（set_port_overrides / _refresh_enablement 用）。
        self._port_overrides: set[str] = set()
        self._base_tooltips: dict[str, str] = {}
        self._wire_enablement()
        self.set_status("dirty")

    def contextMenuEvent(self, event) -> None:
        """右键菜单事件转派给光标下最深的子控件。

        QGraphicsProxyWidget 把 contextMenuEvent 直接发给内嵌根控件（本面板），
        不会按位置分派给子控件——子控件（如曲线画布：右键删点；文本框：自带编辑
        菜单）永远收不到，右键会一路冒泡到画布弹出节点/画布菜单（ADR-0183）。
        这里按位置找到最深子控件直接调用其 ``contextMenuEvent``：子控件 accept
        就到此为止（同时吞掉事件，避免再冒泡到画布）；没有子控件时走默认（仍会
        冒泡到画布，保持原行为）。
        """
        local = event.pos()
        child = self.childAt(local)
        if child is not None and child is not self:
            target = child
            while True:
                inner = target.childAt(target.mapFrom(self, local))
                if inner is None or inner is target:
                    break
                target = inner
            forwarded = QtGui.QContextMenuEvent(
                QtGui.QContextMenuEvent.Reason(event.reason()),
                target.mapFrom(self, local),
                event.globalPos(),
            )
            target.contextMenuEvent(forwarded)
            event.accept()
            return
        super().contextMenuEvent(event)

    def _emit_changed(self) -> None:
        """接管控件统一变更回调：按面板惯例携带完整参数字典发出。"""
        self.changed.emit(self.values())

    # --- owned 数值镜像行（editable_owned，ADR-0200）：与接管控件双向同步 ---

    def _on_widget_changed(self, name: str) -> None:
        """常规参数控件变化：若该参数是接管控件的数值镜像行，先写回接管控件再发 changed。"""
        owner = self._mirror_owner.get(name)
        if owner is not None:
            takeover_widget = self._takeover_widgets.get(owner.name)
            mirror = self.widgets.get(name)
            if takeover_widget is not None and mirror is not None:
                takeover_widget.set_values({name: self._widget_value(mirror)})
                # 接管控件可能钳制/重投影（如裁剪框最小跨度、纵横比锁定）→ 数值框跟随实际值。
                self._sync_mirror_widgets(owner)
        self.changed.emit(self.values())

    def _on_takeover_widget_changed(self, param: TakeoverParam) -> None:
        """接管控件变化（拖拽/联动）：先刷新 owned 数值镜像行，再发 changed。"""
        self._sync_mirror_widgets(param)
        self.changed.emit(self.values())

    def _sync_mirror_widgets(self, param: TakeoverParam) -> None:
        """把接管控件的 owned 值写进同名数值镜像行（阻塞信号，避免反向触发 changed）。"""
        if not param.editable_owned:
            return
        widget = self._takeover_widgets.get(param.name)
        if widget is None:
            return
        values = widget.values()
        for name in param.owned:
            mirror = self.widgets.get(name)
            if mirror is None or name not in values:
                continue
            value = float(values[name])
            blocker = QtCore.QSignalBlocker(mirror)
            try:
                if isinstance(mirror, QtWidgets.QSpinBox):
                    mirror.setValue(int(round(value)))
                else:
                    mirror.setValue(value)
            finally:
                del blocker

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
        """按当前参数值刷新各控件的启用状态（互斥时不可调整）。

        叠加「端口驱动参数」：已被输入端口连线覆盖的参数行一并置灰（ADR-0170），
        并在悬停提示说明原因；断开连线后恢复 enabled_when 的判定结果与原标题。
        """
        values = self.values()
        managed = set(self._enable_rules) | set(self._port_overrides) | set(self._base_tooltips)
        for name in managed:
            widget = self.widgets.get(name)
            if widget is None:
                continue
            enabled = True
            rule = self._enable_rules.get(name)
            if rule is not None:
                watch, allowed = rule
                enabled = values.get(watch) in allowed
            overridden = name in self._port_overrides
            if overridden:
                enabled = False
            widget.setEnabled(enabled)
            if overridden:
                if name not in self._base_tooltips:
                    self._base_tooltips[name] = widget.toolTip()
                widget.setToolTip("已由输入端口连线驱动，断开连线后恢复本参数值")
            elif name in self._base_tooltips:
                widget.setToolTip(self._base_tooltips.pop(name))

    def set_port_overrides(self, params: set[str] | None) -> None:
        """同步「被输入端口连线覆盖」的参数集合（MainWindow 在连线/读档/撤销后调用）。

        被覆盖的参数行置灰（值仍保留在模型里，断开连线即恢复并可编辑）。
        """
        overridden: set[str] = set(params or ())
        if overridden == self._port_overrides:
            return
        self._port_overrides = overridden
        self._refresh_enablement()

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
            widget = FilePathWidget(parameter, panel=self)
            widget.edit.setText(str(parameter.default))
            widget.changed.connect(lambda _value: self._on_widget_changed(parameter.name))
            return widget
        if isinstance(parameter, ColorParam):
            widget = ColorPickerWidget(parameter)
            widget.changed.connect(lambda _value: self._on_widget_changed(parameter.name))
            return widget
        if isinstance(parameter, ChoiceParam):
            widget = StudioComboBox()
            widget.addItems(parameter.choices)
            widget.setCurrentText(str(parameter.default))
            widget.currentTextChanged.connect(lambda _value: self._on_widget_changed(parameter.name))
            return widget
        if isinstance(parameter, BoolParam):
            widget = QtWidgets.QCheckBox()
            widget.setChecked(bool(parameter.default))
            if parameter.name == self._preview_bg_param:
                # 透明背景显示选项：只刷新预览框背景色，不触发 changed/运行。
                widget.toggled.connect(lambda _value: self._refresh_preview_bg())
            else:
                widget.toggled.connect(lambda _value: self._on_widget_changed(parameter.name))
            return widget
        # 数值参数（IntParam / FloatParam）
        is_int = isinstance(parameter, IntParam)
        if parameter.widget == "spin":
            # 仅数值框（无滑条）：用于截取节点的“持续秒数/帧数”等数值输入。
            widget = QtWidgets.QSpinBox() if is_int else QtWidgets.QDoubleSpinBox()
            if not is_int:
                widget.setDecimals(max(0, min(6, int(getattr(parameter, "decimals", 1)))))
            if parameter.minimum is not None:
                widget.setMinimum(parameter.minimum)
            if parameter.maximum is not None:
                widget.setMaximum(parameter.maximum)
            widget.setKeyboardTracking(False)  # 键盘编辑仅在提交时发值（见 SliderSpinBox 注释）
            widget.setValue(parameter.default)
            widget.valueChanged.connect(lambda _value: self._on_widget_changed(parameter.name))
            return widget
        if parameter.minimum is not None and parameter.maximum is not None:
            widget = SliderSpinBox(
                float(parameter.minimum), float(parameter.maximum), float(parameter.default), is_int
            )
            widget.valueChanged.connect(lambda _value: self._on_widget_changed(parameter.name))
            # 滑条拖拽手势 → 面板手势 → MainWindow 撤销宏折叠（整个拖拽 = 一条撤销）。
            widget.gesture_begin.connect(self.gesture_begin)
            widget.gesture_end.connect(self.gesture_end)
            return widget
        widget = QtWidgets.QSpinBox() if is_int else QtWidgets.QDoubleSpinBox()
        widget.setKeyboardTracking(False)  # 键盘编辑仅在提交时发值（见 SliderSpinBox 注释）
        widget.setValue(parameter.default)
        widget.valueChanged.connect(lambda _value: self._on_widget_changed(parameter.name))
        return widget

    @staticmethod
    def _widget_value(widget) -> Any:
        """读常规参数控件当前值（FilePathWidget/ComboBox/CheckBox/数值控件统一口径）。"""
        if isinstance(widget, FilePathWidget):
            return widget.edit.text()
        if isinstance(widget, QtWidgets.QComboBox):
            return widget.currentText()
        if isinstance(widget, QtWidgets.QCheckBox):
            return widget.isChecked()
        return widget.value()

    def values(self) -> dict[str, Any]:
        result = {}
        for parameter in self.definition.params:
            if isinstance(parameter, TakeoverParam):
                continue  # 接管声明本身无值
            if parameter.name in self._takeover_owned:
                continue  # 值由接管控件统一读（下方统一收；数值镜像行不参与）
            widget = self.widgets.get(parameter.name)
            if widget is None:
                continue  # 安全兜底（不应发生）
            result[parameter.name] = self._widget_value(widget)
        for param in self._takeovers:
            result.update(self._takeover_widgets[param.name].values())
        return result

    def set_values(self, values: dict[str, Any]) -> None:
        # 常规写（跳过接管声明与 owned 参数）：linked 参数（如纵横比）在这里
        # 正常写入——setCurrentText 触发接管控件内的联动（投影依赖锁定状态），
        # 先于 owned 裁剪值写入，符合「存档即所见」。
        takeover_decl = {p.name for p in self._takeovers if p.default is None}
        for name, value in values.items():
            if name in takeover_decl:
                continue  # 无值接管声明（不生成控件行，无写入目标）
            if name in self._takeover_owned:
                continue  # 由接管控件统一写（下方）
            widget = self.widgets.get(name)
            if isinstance(widget, FilePathWidget):
                widget.edit.setText(str(value))
            elif isinstance(widget, QtWidgets.QComboBox):
                widget.setCurrentText(str(value))
            elif isinstance(widget, QtWidgets.QCheckBox):
                widget.setChecked(bool(value))
            elif widget is not None:
                widget.setValue(value)
        # 接管写（owned 参数子集）；随后刷新可编辑 owned 的数值镜像行。
        for param in self._takeovers:
            widget = self._takeover_widgets[param.name]
            subset = {k: v for k, v in values.items() if k in param.owned}
            if subset:
                widget.set_values(subset)
            self._sync_mirror_widgets(param)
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
        if not self._preview_bg_param or self._takeovers:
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
        # 状态文字/角标由节点侧处理（StudioNode.set_status → 角标）；
        # 面板只负责运行键外观：运行中变红停止图标（可中断），空闲恢复播放。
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
        if self._no_preview:
            # 无预览节点（纯数值节点 / 「输出到路径」，ADR-0168 / ADR-0192）：
            # 不加载、不持有任何预览资源（预览框本身已隐藏不占行）。
            return
        if path is None and any(
            takeover.data_source in ("sequence_frames", "overlay_frames")
            for takeover in self._takeovers
        ):
            # 胶片条类接管（序列剃刀）：内容由 ``feed_sequence_frames`` 显式
            # 管理——``preview_path_for_node`` 在调用本方法前已把上游全帧喂入，
            # 「预览路径」概念不适用（恒返回 None）。此处若照常 release_preview
            # 会把刚喂入的切割处两侧帧预览清空：运行完成后预览框空白，与
            # 一般节点「运行后显示结果」的行为不符。真正的清空由
            # ``release_preview``（节点删除/移除）与 ``set_frames([])``
            # （上游无帧）承担。
            return
        self._preview_path = str(path) if path else None
        self.release_preview()
        if not path:
            return
        if self._takeovers:
            # 接管控件：``data_source="first_frame"`` 的控件喂入源图（如可视化
            # 裁剪显示「未应用本节点裁剪」的上游源图，结果缩略图按当前参数
            # 实时裁剪）；``sequence_frames`` 由 ``feed_sequence_frames`` 显式
            # 管理（上游全帧，经 ui 能力探测喂入）。
            for param in self._takeovers:
                if param.data_source == "first_frame":
                    self._takeover_widgets[param.name].set_image(path)
            return
        lower = str(path).lower()
        if lower.endswith(".apng"):
            # APNG 产物：Qt 只解首帧（不支持 acTL 动画）→ Pillow 播放器（ADR-0144
            # 「路线 a」）；超预算/解码失败时回退下面的静态首帧分支。
            player = ApngPreviewPlayer(
                self,
                max_frames=self.GIF_PREVIEW_MAX_FRAMES,
                memory_budget=self.GIF_PREVIEW_MEMORY_BUDGET,
            )
            player.set_fps_limit(self._fps_limit)
            if player.start(str(path), self._on_gif_frame):
                self._apng_player = player
                return
            player.deleteLater()
        if lower.endswith((".gif", ".webp")):
            # 带透明的 GIF 走自定义播放器（透明区域与序列预览一致）；其余 GIF 与
            # 动画 WebP（Qt 6 内置 qwebp 插件实测可播、含 alpha，ADR-0144）走 QMovie。
            info = gif_playback_info(str(path)) if lower.endswith(".gif") else None
            if self._should_use_custom_gif_player(info) and self._start_custom_gif_player(str(path), info):
                return
            movie = QtGui.QMovie(str(path))
            if movie and movie.isValid():
                # QMovie 不 setMovie（QLabel 按帧物理尺寸绘制，高 DPI 无法
                # 1:1、逻辑尺寸 < 帧尺寸时裁剪）：frameChanged → currentPixmap
                # → set_content，由预览标签统一做 DPR 感知绘制/定框。
                self._movie = movie
                movie.frameChanged.connect(self._on_movie_frame)
                # 限帧命中且本路径无法丢帧（jumpToFrame 只能 +1，见 ADR-0146
                # 实测）→ 只显示首帧：首帧的播放时长与原生一致，代价归零。
                self._movie_static_capped = self._should_freeze_movie(info, movie)
                movie.jumpToFrame(0)
                self._on_movie_frame(0)
                if not self._movie_static_capped:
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
        player.set_fps_limit(self._fps_limit)
        loop = info["loop"] if info["loop"] is not None else 1  # 未声明循环 → 播放一次
        if not player.start(path, info["durations_ms"], loop, self._on_gif_frame):
            player.deleteLater()
            return False
        self._gif_player = player
        return True

    def _movie_native_fps(self, info: dict | None, movie) -> float | None:
        """估算 QMovie 路径素材的原生帧速（fps）；无法判定返回 None。

        - GIF：块解析已给出逐帧延迟（``info["durations_ms"]``，不解码像素）；
        - 动画 WebP 等无块解析的格式：单步采样前 8 帧的 ``nextFrameDelay()``
          求均值（QMovie 该值即当前帧显示时长），采样后跳回首帧。
        """
        durations = [d for d in ((info or {}).get("durations_ms") or []) if d and d > 0]
        if durations:
            return 1000.0 / (sum(durations) / len(durations))
        if not self._fps_limit:
            return None
        delays: list[int] = []
        current = max(0, movie.currentFrameNumber())
        for _ in range(min(8, max(0, movie.frameCount() - 1))):
            if not movie.jumpToFrame(current + 1):
                break
            current += 1
            delay = movie.nextFrameDelay()
            if delay and delay > 0:
                delays.append(int(delay))
        movie.jumpToFrame(0)
        if not delays:
            return None
        return 1000.0 / (sum(delays) / len(delays))

    def _should_freeze_movie(self, info: dict | None, movie) -> bool:
        """QMovie 路径的限帧判定：命中上限时只能「只显示首帧」。

        QMovie 的 ``jumpToFrame`` 只能 +1（实测跳 2 帧以上返回 False），而
        GIF/WebP 解码是顺序的——跳帧省不了解码，实测 CPU 反而略升（决策
        ADR-0146）。因此本路径在**上限低于原生帧速**时退化为静态首帧：时间尺度
        取「首帧展示时长 = 原生帧延迟」，代价归零。上限 ≥ 原生帧速（含 5%
        容差，帧延迟本身有量化误差）时按原生播放。
        """
        if not self._fps_limit:
            return False
        native = self._movie_native_fps(info, movie)
        return native is not None and native > self._fps_limit * 1.05

    def set_preview_fps_limit(self, fps: int | None) -> None:
        """注入预览出帧上限（fps；None = 不限），正在播放的预览就地切驱动源（ADR-0146/ADR-0147）。

        两个播放器可原地换驱动（统一帧钟 ↔ 自身定时器），无需重建——重建会重新
        coalesce，大预览代价明显。只有 QMovie 路径要重新判定「是否退化为首帧」，
        那种情况按保存的预览路径重建一次（设置对话框是模态的，此时播放本就暂停，
        重建无感）。
        """
        fps = int(fps) if fps else None
        if fps == self._fps_limit:
            return
        self._fps_limit = fps
        for name in ("_gif_player", "_apng_player"):
            player = getattr(self, name, None)
            if player is not None:
                try:
                    player.set_fps_limit(fps)
                except RuntimeError:
                    continue
        if getattr(self, "_movie", None) is not None and self._preview_path and not self._takeovers:
            self.show_preview(self._preview_path)

    def _on_movie_frame(self, _frame: int) -> None:
        """QMovie 回退路径每帧回调：currentPixmap → set_content（标签统一定框/绘制）。"""
        movie = getattr(self, "_movie", None)
        if movie is None:
            return
        pixmap = movie.currentPixmap()
        if pixmap is not None and not pixmap.isNull():
            note_frame()
            self.preview.set_content(pixmap)

    def _on_gif_frame(self, raw: bytes, width: int, height: int) -> None:
        """自定义播放器每帧回调：把 RGBA 字节显示到预览框（透明区域保留 alpha）。"""
        image = QtGui.QImage(raw, width, height, width * 4, QtGui.QImage.Format.Format_RGBA8888)
        if image.isNull():
            return
        note_frame()
        image = image.copy()  # 与原始 bytes 缓冲解耦
        pixmap = QtGui.QPixmap.fromImage(image)
        # 1:1/适配统一由标签处理：set_content 在帧尺寸不变时不重排节点
        # （GIF 帧尺寸恒定，逐帧 setFixedSize 会把每帧变成一次完整的节点
        # 重排——sync_geometry → draw_node → align_widgets，空转数分钟后
        # 有几率在 Qt/shiboken 侧触发原生访问违例 0xC0000005）。
        self.preview.set_content(pixmap)

    def release_preview(self) -> None:
        if self._takeovers:
            # 接管控件内容由 set_frames/set_image 显式管理——统一 release_content
            # 清空预览类内容（剃刀不清胶片条帧、裁剪清源图，语义由控件内部承担）。
            for widget in self._takeover_widgets.values():
                if hasattr(widget, "release_content"):
                    widget.release_content()
            return
        player = getattr(self, "_gif_player", None)
        if player is not None:
            player.stop()
            player.deleteLater()
            self._gif_player = None
        apng = getattr(self, "_apng_player", None)
        if apng is not None:
            apng.stop()
            apng.deleteLater()
            self._apng_player = None
        movie = getattr(self, "_movie", None)
        if movie is not None:
            movie.stop()
            movie.setFileName("")
            movie.deleteLater()
            self._movie = None
        self._movie_static_capped = False
        # 清空内容并复位 1:1 框尺寸（标签内静默复位，不触发重排）。
        self.preview.clear_content()

    def refresh_preview_dpr(self, dpr: float) -> None:
        """窗口跨屏/系统缩放变化后重建 1:1 预览：按显式 DPR 重算框尺寸并重绘。

        仅 1:1 面板需要（框 = 素材物理像素 ÷ 当前 DPR，跟随所在屏幕缩放）；
        固定 200×200 缩略图框不依赖 DPR，跳过。显式传窗口句柄的实时 DPR
        （嵌入代理的标签 devicePixelRatioF 跨屏后实测不更新）。接管面板中
        声明 ``refresh_dpr`` 的复合控件（如可视化裁剪画布）同样重建。
        """
        if not self._preview_1to1:
            return
        if self._takeovers:
            for widget in self._takeover_widgets.values():
                if hasattr(widget, "refresh_dpr"):
                    widget.refresh_dpr(dpr)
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
        apng = getattr(self, "_apng_player", None)
        if apng is not None:
            if playing:
                apng.resume()
            else:
                apng.pause()
        movie = getattr(self, "_movie", None)
        if movie is not None and not self._movie_static_capped:
            # 首帧保底（ADR-0146）的静态电影不参与播放/暂停：它从未 start()。
            movie.setPaused(not playing)

    # --- 接管组件（TakeoverParam）：外部数据源能力探测与喂入 ---

    def takeover_data_sources(self) -> frozenset[str]:
        """接管组件声明的外部数据源需求（ui 层据此喂数据，替代 KIND 特判）。

        取值：``"sequence_frames"``（上游序列全帧）/ ``"first_frame"``（上游
        首帧/清单预览）/ ``"overlay_frames"``（两个输入各取首帧，ADR-0198），
        或空集（无需外部数据）。
        """
        return frozenset(p.data_source for p in self._takeovers if p.data_source)

    def feed_sequence_frames(self, frames: list[str]) -> None:
        """喂入上游序列全帧给声明 ``data_source="sequence_frames"`` 的接管控件。

        空列表 = 清空（控件内清空胶片条显示并复位切割边界）。
        """
        for param in self._takeovers:
            if param.data_source == "sequence_frames":
                self._takeover_widgets[param.name].set_frames(list(frames or []))

    def feed_overlay_frames(self, base, overlay) -> None:
        """喂入两个输入的首帧给声明 ``data_source="overlay_frames"`` 的接管控件。

        ``base`` = 基础序列首帧（画布基准），``overlay`` = 叠加物首帧；None 清空对应图。
        """
        for param in self._takeovers:
            if param.data_source == "overlay_frames":
                self._takeover_widgets[param.name].set_images(base, overlay)
