from __future__ import annotations

import math
from abc import ABC, abstractmethod
from copy import deepcopy
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, ClassVar

from NodeGraphQt import BaseNode, NodeBaseWidget
from NodeGraphQt.qgraphics.node_base import NodeItem
from PySide6 import QtCore, QtGui, QtWidgets
import qtawesome as qta

from ..media.backend import MediaBackend, _wand_rgba_bytes, configure_imagemagick, require_wand
from ..media.media_info import format_bytes, gif_playback_info
from ..core.options import ChoiceGroup
from ..ui.settings_manager import ALPHA_BG, ALPHA_BG_CHECKER


class PortType(str, Enum):
    MANIFEST = "manifest"
    SEQUENCE = "sequence"


class NodeCategory(str, Enum):
    INPUT = "输入"
    PREFORMAT = "预格式化"
    FORMAT = "格式化"
    SEQUENCE = "序列处理"
    PROCESS = "一般处理"
    CHANNEL = "通道处理"
    OUTPUT = "输出"
    ANALYSIS = "分析"
    BACKDROP = "背景"


@dataclass(frozen=True)
class PortDefinition:
    name: str
    type: PortType
    show_name: bool = False  # 是否在节点上显示端口名；多输入/输出节点置 True 便于区分端口


@dataclass(frozen=True)
class ParamDefinition:
    """参数定义基类：具体参数类型由子类表达（不再用 kind 字符串区分）。

    子类（IntParam/FloatParam/BoolParam/ChoiceParam/FileParam 族）各自携带
    类型专属字段，面板按 ``isinstance`` 分派控件。公共字段：
    - ``name`` —— 参数键（预设持久化、execute 取参、crop_overlay 接管均按此）；
    - ``label`` —— 面板行标签；
    - ``default`` —— 默认值（类型由具体子类约定，基类保持 Any）；
    - ``enabled_when`` —— 互斥启用规则。
    """

    name: str
    label: str
    default: Any = None
    enabled_when: tuple[str, tuple[str, ...]] | None = None
    # 互斥启用规则 (依赖参数名, 允许取值集合)：当依赖参数的值不在集合内时，
    # 该参数对应的控件在面板中置灰（disabled），避免用户调整无效参数
    # （如黑白模式下颜色数、仿色算法非「图案」时的阈值图/均匀色阶）。


@dataclass(frozen=True)
class IntParam(ParamDefinition):
    """整数数值参数：有范围时默认滑条+数值框；``widget="spin"`` 时仅数值框。"""

    minimum: int | None = None
    maximum: int | None = None
    widget: str = ""  # "" = 默认（有范围时 slider+数值框）；"spin" = 仅数值框（如截取持续时长/帧数）


@dataclass(frozen=True)
class FloatParam(ParamDefinition):
    """浮点数值参数：有范围时默认滑条+数值框；``widget="spin"`` 时仅数值框。"""

    minimum: float | None = None
    maximum: float | None = None
    widget: str = ""  # "" = 默认（有范围时 slider+数值框）；"spin" = 仅数值框（如截取持续时长/帧数）


@dataclass(frozen=True)
class BoolParam(ParamDefinition):
    """布尔参数（面板显示为勾选框）。"""


@dataclass(frozen=True)
class ColorParam(ParamDefinition):
    """颜色参数：面板显示色块按钮，点击弹出 ``QColorDialog`` 选取颜色。

    值以 ``'#rrggbb'`` 十六进制字符串持久化/传参（预设序列化友好），
    由 ``ColorPickerWidget`` 提供控件。
    """


@dataclass(frozen=True)
class ChoiceParam(ParamDefinition):
    """下拉选择参数：``choices`` 手写选项元组，或提供 ``options=ChoiceGroup`` 作为唯一源头。

    提供 ``options`` 时：``choices``/``default`` 一律由选项组派生，无需再手写
    平行列表与默认值；任何标签漂移（默认值不在选项内、``choices`` 与选项组
    标签不一致）构造即报错。
    """

    choices: tuple[str, ...] = ()
    options: ChoiceGroup | None = None
    # choice 参数的选项唯一源头（options.py ChoiceGroup）：提供后
    # choices/default 一律由它派生，无需再手写平行列表与默认值。

    def __post_init__(self) -> None:
        # 提供 options 时：choices/default 由选项组派生；
        # 任何标签漂移（默认值不在选项内、choices 与选项组标签不一致）构造即报错。
        if self.options is not None:
            if not self.choices:
                object.__setattr__(self, "choices", self.options.labels)
            elif self.choices != self.options.labels:
                raise ValueError(
                    f"参数 {self.name}: choices 与 options.labels 不一致（{self.choices} vs {self.options.labels}）"
                )
            if self.default is None:
                object.__setattr__(self, "default", self.options.default)
        # 通用一致性校验（手写 choices 的 choice 参数同样受益）：
        # 默认值必须落在选项内，杜绝「改了一处漏了另一处」的漂移。
        # （enabled_when 的允许取值属于**被依赖参数**的选项，需在 NodeDefinition
        #  层校验——那里才有全部参数的上下文。）
        if self.choices:
            if self.default not in self.choices:
                raise ValueError(f"参数 {self.name}: 默认值 {self.default!r} 不在选项 {self.choices} 内")


@dataclass(frozen=True)
class FileParam(ParamDefinition):
    """文件/路径选择参数基类：对话框行为由子类的 ``dialog``/``filter`` 类常量决定。

    - ``dialog``：``"open"`` 打开文件 | ``"directory"`` 选择目录 | ``"save"`` 保存路径；
    - ``filter``：文件对话框过滤器文本（``"open"``/``"save"`` 使用）。
    """

    dialog: ClassVar[str] = "open"
    filter: ClassVar[str] = "所有文件 (*)"


@dataclass(frozen=True)
class VideoFileParam(FileParam):
    """打开视频文件（mp4/mkv/mov/webm/avi）。"""

    filter: ClassVar[str] = "视频 (*.mp4 *.mkv *.mov *.webm *.avi)"


@dataclass(frozen=True)
class ImageFileParam(FileParam):
    """打开图片文件（png/jpg/jpeg/webp/bmp）。"""

    filter: ClassVar[str] = "图片 (*.png *.jpg *.jpeg *.webp *.bmp)"


@dataclass(frozen=True)
class GifFileParam(FileParam):
    """打开 GIF 文件。"""

    filter: ClassVar[str] = "GIF (*.gif)"


@dataclass(frozen=True)
class DirectoryParam(FileParam):
    """选择目录。"""

    dialog: ClassVar[str] = "directory"


@dataclass(frozen=True)
class SaveGifParam(FileParam):
    """保存 GIF 路径（导出对话框）。"""

    dialog: ClassVar[str] = "save"
    filter: ClassVar[str] = "GIF (*.gif)"


@dataclass(frozen=True)
class PaletteFileParam(FileParam):
    """gifsicle 固定色板文件（GIF 优化节点）：文本色板（每行 ``r g b`` 或
    ``#rrggbb``）或 GIF 文件的全局色表。"""

    filter: ClassVar[str] = "色板文件 (*.txt *.gif);;文本色板 (*.txt);;GIF (*.gif)"


@dataclass(frozen=True)
class NodeDefinition:
    kind: str
    title: str
    category: NodeCategory
    inputs: tuple[PortDefinition, ...] = ()
    outputs: tuple[PortDefinition, ...] = ()
    params: tuple[ParamDefinition, ...] = ()

    def __post_init__(self) -> None:
        # 互斥规则（enabled_when）一致性校验：被依赖参数必须存在，且允许取值
        # 集合 ⊆ 被依赖参数的选项——这里才有全部参数的上下文。任何漂移
        # （如选项组改名后互斥规则没跟着改）在节点声明时立刻报错。
        by_name = {parameter.name: parameter for parameter in self.params}
        for parameter in self.params:
            if parameter.enabled_when is None:
                continue
            watch, allowed = parameter.enabled_when
            watched = by_name.get(watch)
            if watched is None:
                raise ValueError(f"参数 {parameter.name}: enabled_when 依赖的参数 {watch!r} 不存在")
            if isinstance(watched, ChoiceParam) and watched.choices:
                extra = set(allowed) - set(watched.choices)
                if extra:
                    raise ValueError(
                        f"参数 {parameter.name}: enabled_when 引用了依赖参数 {watch!r} "
                        f"的未知选项 {sorted(extra)}（可用：{watched.choices}）"
                    )

    def default_params(self) -> dict[str, Any]:
        return {parameter.name: deepcopy(parameter.default) for parameter in self.params}


class SliderSpinBox(QtWidgets.QWidget):
    valueChanged = QtCore.Signal(float)
    # 滑条拖拽手势：sliderPressed/sliderReleased（以及数值框编辑结束）触发，
    # 供上层把整个拖拽手势折叠为一条撤销记录（见 MainWindow._param_gesture_*）。
    gesture_begin = QtCore.Signal()
    gesture_end = QtCore.Signal()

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
        # 键盘输入期间不逐键发值：只有提交（Enter/焦点离开）才触发 valueChanged，
        # 避免自动模式在用户键入一半时反复重算（自动模式只在该节点没有正在被
        # 键盘编辑的数值输入组件时才运行）。
        self.spin.setKeyboardTracking(False)
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.spin)
        self.slider.valueChanged.connect(self._from_slider)
        self.spin.valueChanged.connect(self._from_spin)
        self.slider.sliderPressed.connect(self.gesture_begin)
        self.slider.sliderReleased.connect(self.gesture_end)
        self.spin.editingFinished.connect(self.gesture_end)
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


class StudioComboBox(QtWidgets.QComboBox):
    """节点面板内嵌下拉框：修复弹出列表脱离节点飞向上方的问题。

    根因是两条件叠加（Qt 6.11 + NodeGraphQt 0.6.44）：
    1. 应用强制 Fusion 样式 → ``SH_ComboBox_Popup = True`` → Qt 走 popup 分支，
       把弹出列表定位成「当前选中项对齐下拉框」（popupTop ≈ 下拉框顶 − 当前
       索引×行高，qcombobox.cpp showPopup）；
    2. ``QGraphicsProxyWidget::setWidget`` 给内嵌控件设置
       ``Qt::WA_DontShowOnScreen``（qgraphicsproxywidget.cpp:638）→
       ``boundToScreen = false`` → Qt 跳过弹出列表的屏幕钳制
       （qcombobox.cpp:2924, 3032-3037）。

    于是选中第 N 项时列表以 (N−1)×行高 悬在控件上方、永不被拉回屏幕；
    缩小视图只移动控件位置、列表仍 1:1 绘制，视觉上完全脱离节点。
    NodeGraphQt 示例节点看似正常，是因为它用 Windows 原生样式
    （``SH_ComboBox_Popup = False``）走常规下拉分支，与项数无关。

    修复：不引入样式对象（QProxyStyle 接管基样式所有权、应用有样式表时
    setStyle 还会再包一层 QStyleSheetStyle，易在退出时双重释放），直接在
    ``showPopup`` 后把弹出列表整体移动到下拉框**下沿**（常规下拉位置），
    再钳制回屏幕可用区域。列表高度/渲染保持 popup 分支原样（全部项可见）。
    """

    def showPopup(self) -> None:
        super().showPopup()
        container = self.view().window() if self.view() is not None else None
        if container is None or not container.isVisible():
            return
        anchor = self.mapToGlobal(QtCore.QPoint(self.width() // 2, self.height() // 2))
        screen = QtGui.QGuiApplication.screenAt(anchor)
        if screen is None:
            screen = QtGui.QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        g = container.geometry()
        # 常规下拉：列表贴住下拉框下沿打开（而非「当前项对齐下拉框」）。
        g.moveTopLeft(self.mapToGlobal(QtCore.QPoint(0, self.height())))
        # 屏幕钳制兜底：超高截高、顶/底/左/右越界拉回；截高后滚动到当前项。
        truncated = g.height() > avail.height()
        if truncated:
            g.setHeight(avail.height())
        if g.top() < avail.top():
            g.moveTop(avail.top())
        if g.bottom() > avail.bottom():
            g.moveBottom(avail.bottom())
        if g.left() < avail.left():
            g.moveLeft(avail.left())
        if g.right() > avail.right():
            g.moveRight(avail.right())
        container.setGeometry(g)
        if truncated:
            self.view().scrollTo(self.currentIndex())


class CropOverlayWidget(QtWidgets.QWidget):
    """可视化裁剪控件：在源图上绘制四条红色裁剪线，支持鼠标拖动调整裁剪范围。

    - 坐标约定：内部状态为归一化值（0~1），与 ``CropSpec`` 一致；
    - 显示：图像按等比适配到控件内（可放大也可缩小，居中），与其它节点
      「只缩小」的预览约定不同——裁剪交互需要尽量大的可拖拽区域；
    - 交互：拖动四条边/四个角调整裁剪区；在框内拖动整体平移；框外压暗即
      「被裁掉的部分」，结果由上层缩略图实时展示；
    - 纵横比锁定：``set_aspect_ratio()`` 传入宽/高比值（None = 自由）后，
      拖边/拖角/平移均维持该比例（角跟随鼠标主方向、边按比例推导、
      越界时按比例收缩并整体平移回界内），切换比例时当前框保持中心与面积
      重投影到新比例；
    - 信号：拖拽期间实时发 ``values_changed``（归一化字典）；手势开始/结束
      发 ``gesture_begin`` / ``gesture_end``，供上层把整个手势折叠为一条
      撤销记录（见 ``MainWindow._param_gesture_*``）。
    """

    values_changed = QtCore.Signal(dict)
    gesture_begin = QtCore.Signal()
    gesture_end = QtCore.Signal()

    SIZE = 200  # 与 ParameterPanel.PREVIEW_SIZE 保持一致（裁剪节点专用交互区）
    EDGE_TOLERANCE = 6.0   # 命中边线的像素容差
    MIN_EDGE_PX = 2.0      # 裁剪区最小边长（屏幕像素），防止拖成空区
    HANDLE_SIZE = 7.0      # 四角手柄边长

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setMouseTracking(True)
        self.setCursor(QtCore.Qt.CursorShape.CrossCursor)
        self._pixmap: QtGui.QPixmap | None = None
        self._values: dict[str, float] = {"left": 0.0, "top": 0.0, "right": 1.0, "bottom": 1.0}
        self._active: str | None = None          # 当前拖拽目标（边/角/move）
        self._press_norm: tuple[float, float] | None = None
        self._press_values: dict[str, float] | None = None
        self._aspect_ratio: float | None = None  # 锁定纵横比（宽/高）；None = 自由
        self._aspect_label: str | None = None    # 纵横比显示文本（如 "16:9"），None 时按数值生成

    # ------------------------------------------------------------------
    # 坐标映射（纯函数，便于无 Qt 事件测试）
    # ------------------------------------------------------------------

    @staticmethod
    def fitted_rect(widget_size: QtCore.QSize, image_size: QtCore.QSize) -> QtCore.QRectF:
        """图像等比适配到控件内的绘制区域（KeepAspectRatio、居中）。"""
        if widget_size.isEmpty() or image_size.isEmpty():
            return QtCore.QRectF()
        scale = min(
            widget_size.width() / image_size.width(),
            widget_size.height() / image_size.height(),
        )
        width = image_size.width() * scale
        height = image_size.height() * scale
        x = (widget_size.width() - width) / 2.0
        y = (widget_size.height() - height) / 2.0
        return QtCore.QRectF(x, y, width, height)

    @staticmethod
    def widget_to_normalized(pos: QtCore.QPointF, fitted: QtCore.QRectF) -> tuple[float, float]:
        """控件坐标 → 归一化图像坐标（越界钳制到 0~1）。"""
        if fitted.isEmpty():
            return 0.0, 0.0
        nx = (pos.x() - fitted.x()) / fitted.width()
        ny = (pos.y() - fitted.y()) / fitted.height()
        return max(0.0, min(1.0, nx)), max(0.0, min(1.0, ny))

    @staticmethod
    def normalized_to_widget(nx: float, ny: float, fitted: QtCore.QRectF) -> QtCore.QPointF:
        if fitted.isEmpty():
            return QtCore.QPointF()
        return QtCore.QPointF(fitted.x() + nx * fitted.width(), fitted.y() + ny * fitted.height())

    @staticmethod
    def crop_rect(values: dict, image_size: QtCore.QSize) -> QtCore.QRect:
        """归一化裁剪值 → 像素矩形（钳制到图像范围，至少 1px）。"""
        width = max(1, image_size.width())
        height = max(1, image_size.height())
        left = max(0.0, min(1.0, float(values.get("left", 0.0))))
        top = max(0.0, min(1.0, float(values.get("top", 0.0))))
        right = max(0.0, min(1.0, float(values.get("right", 1.0))))
        bottom = max(0.0, min(1.0, float(values.get("bottom", 1.0))))
        if right <= left:
            right = min(1.0, left + 1.0 / width)
        if bottom <= top:
            bottom = min(1.0, top + 1.0 / height)
        return QtCore.QRect(
            round(left * width),
            round(top * height),
            max(1, round((right - left) * width)),
            max(1, round((bottom - top) * height)),
        )

    # ------------------------------------------------------------------
    # 状态读写
    # ------------------------------------------------------------------

    def set_image(self, path: str | Path | None) -> None:
        """设置源图（None 清空）。保存全分辨率位图，供结果缩略图实时裁剪。"""
        if not path:
            self._pixmap = None
        else:
            pixmap = QtGui.QPixmap(str(path))
            self._pixmap = pixmap if not pixmap.isNull() else None
        # 换图后归一化空间的目标宽高比换算变化（r_norm = aspect × h/w）：
        # 纵横比锁定时把当前框重投影，保证像素空间的裁剪比例不随源图尺寸漂移。
        if self._aspect_ratio is not None and self._pixmap is not None:
            self._values = self._project_to_aspect(self._values)
        self.update()

    # ------------------------------------------------------------------
    # 纵横比锁定
    # ------------------------------------------------------------------

    def set_aspect_ratio(self, ratio: float | None, label: str | None = None) -> None:
        """设置裁剪框纵横比锁定（``ratio`` = 宽/高 比值，None 解除锁定）。

        - 传入 ``label`` 作为裁剪框内角标的显示文本（如 "16:9"）；
        - 锁定时把当前裁剪框按「保持中心与面积」重投影到目标比例，
          未锁定（自由）时保持原框不动。
        """
        ratio = None if ratio is None else float(ratio)
        if ratio == self._aspect_ratio and label == self._aspect_label:
            return
        self._aspect_ratio = ratio
        self._aspect_label = label
        if ratio is not None:
            self._values = self._project_to_aspect(self._values)
        self.update()

    def aspect_ratio(self) -> float | None:
        """当前锁定纵横比（None = 自由）。"""
        return self._aspect_ratio

    def _aspect_norm(self) -> float | None:
        """归一化空间的目标宽高比（把像素比例换算到 0~1 坐标）。

        像素宽高比 = (w_norm·img_w) / (h_norm·img_h) = (w_norm/h_norm)·(img_w/img_h)，
        令其等于锁定比例 → w_norm/h_norm = ratio·img_h/img_w。
        """
        if self._aspect_ratio is None:
            return None
        size = self._image_size()
        if size.isEmpty() or size.width() <= 0:
            return None
        return self._aspect_ratio * size.height() / size.width()

    def _project_to_aspect(self, values: dict) -> dict:
        """把裁剪框重投影到当前锁定纵横比（保持中心与面积；钳制边界与最小跨度）。

        无锁定（自由）时退化为普通钳制（``_clamped_values``）。
        """
        r = self._aspect_norm()
        if r is None:
            return self._clamped_values(values)
        min_w, min_h = self._min_span()
        area = max(
            (values["right"] - values["left"]) * (values["bottom"] - values["top"]),
            min_w * min_h,
        )
        # 目标尺寸：w·h = area 且 w = r·h；同时满足两个方向的最小跨度与 0~1 边界。
        w = math.sqrt(area * r)
        h = w / r
        max_w = min(1.0, r)  # w ≤ 1 且 h = w/r ≤ 1
        if w > max_w:
            w = max_w
            h = w / r
        if w < min_w or h < min_h:
            w = max(min_w, min_h * r)
            h = w / r
        cx = (values["left"] + values["right"]) / 2.0
        cy = (values["top"] + values["bottom"]) / 2.0
        min_cx, max_cx = w / 2.0, 1.0 - w / 2.0
        min_cy, max_cy = h / 2.0, 1.0 - h / 2.0
        if min_cx > max_cx:  # 防御：理论不可达（w 接近 1 时）
            min_cx = max_cx = 0.5
        if min_cy > max_cy:
            min_cy = max_cy = 0.5
        cx = max(min_cx, min(max_cx, cx))
        cy = max(min_cy, min(max_cy, cy))
        return {
            "left": cx - w / 2.0,
            "top": cy - h / 2.0,
            "right": cx + w / 2.0,
            "bottom": cy + h / 2.0,
        }

    @staticmethod
    def _aspect_step(
        values: dict, active: str, nx: float, ny: float, r: float, min_w: float, min_h: float,
        press_norm: tuple[float, float] | None = None,
    ) -> dict:
        """纵横比锁定下的一次拖拽步进（纯函数，便于无 Qt 事件测试）。

        - move：平移（尺寸不变，比例自然保持），位移 = 鼠标相对按下点的偏移；
        - 边：对边锚定，尺寸按比例推导；越界时按比例收缩并整体平移回界内；
        - 角：以对角为锚点，框始终包住鼠标（w = max(|dx|, |dy|·r)），
          越界时整体平移回界内（尺寸不变，比例保持）。
        """
        if active == "move":
            span_w = values["right"] - values["left"]
            span_h = values["bottom"] - values["top"]
            press_x, press_y = press_norm if press_norm is not None else (values["left"], values["top"])
            dx = nx - press_x
            dy = ny - press_y
            left = max(0.0, min(1.0 - span_w, values["left"] + dx))
            top = max(0.0, min(1.0 - span_h, values["top"] + dy))
            return {"left": left, "top": top, "right": left + span_w, "bottom": top + span_h}

        if active in ("left", "right"):
            h = values["bottom"] - values["top"]
            w = h * r
            max_w = min(1.0, r)  # 收缩上限：w ≤ 1 且 h = w/r ≤ 1
            if active == "left":
                w = min(w, max_w, values["right"])  # left ≥ 0
                left = values["right"] - w
                right = values["right"]
            else:
                w = min(w, max_w, 1.0 - values["left"])
                left = values["left"]
                right = left + w
            h = w / r  # 宽度受限时高度同步收缩（比例保持）
            cy = (values["top"] + values["bottom"]) / 2.0
            top = cy - h / 2.0
            bottom = cy + h / 2.0
            if top < 0.0:
                bottom -= top
                top = 0.0
            if bottom > 1.0:
                top -= bottom - 1.0
                bottom = 1.0
            return {"left": left, "top": top, "right": right, "bottom": bottom}

        if active in ("top", "bottom"):
            w = values["right"] - values["left"]
            h = w / r
            max_h = min(1.0, 1.0 / r)  # 收缩上限：h ≤ 1 且 w = h·r ≤ 1
            if active == "top":
                h = min(h, max_h, values["bottom"])  # top ≥ 0
                top = values["bottom"] - h
                bottom = values["bottom"]
            else:
                h = min(h, max_h, 1.0 - values["top"])
                top = values["top"]
                bottom = top + h
            w = h * r  # 高度受限时宽度同步收缩（比例保持）
            cx = (values["left"] + values["right"]) / 2.0
            left = cx - w / 2.0
            right = cx + w / 2.0
            if left < 0.0:
                right -= left
                left = 0.0
            if right > 1.0:
                left -= right - 1.0
                right = 1.0
            return {"left": left, "top": top, "right": right, "bottom": bottom}

        # 角：锚定对角，框包住鼠标（保持比例）
        anchor_x = values["right"] if active in ("tl", "bl") else values["left"]
        anchor_y = values["bottom"] if active in ("tl", "tr") else values["top"]
        dx = nx - anchor_x
        dy = ny - anchor_y
        max_w = min(1.0, r)
        w = min(max(abs(dx), abs(dy) * r), max_w)
        h = w / r
        if active in ("tl", "tr"):
            top = anchor_y - h
            bottom = anchor_y
        else:
            top = anchor_y
            bottom = anchor_y + h
        if active in ("tl", "bl"):
            left = anchor_x - w
            right = anchor_x
        else:
            left = anchor_x
            right = anchor_x + w
        # 越界时整体平移回界内（尺寸与比例不变；被 clamp 的边精确置 0/1，
        # 避免浮点误差残留微负值）
        if left < 0.0:
            shift = -left
            left = 0.0
            right += shift
        elif right > 1.0:
            shift = right - 1.0
            left -= shift
            right = 1.0
        if top < 0.0:
            shift = -top
            top = 0.0
            bottom += shift
        elif bottom > 1.0:
            shift = bottom - 1.0
            top -= shift
            bottom = 1.0
        # 最终数值清洗：平移修正可能让对侧边残留微负/微越界（浮点误差），
        # 统一钳制到精确边界（误差 ~1e-16，不改变比例）。
        return {
            "left": max(0.0, left),
            "top": max(0.0, top),
            "right": min(1.0, right),
            "bottom": min(1.0, bottom),
        }

    def source_pixmap(self) -> QtGui.QPixmap | None:
        return self._pixmap

    def has_image(self) -> bool:
        return self._pixmap is not None

    def values(self) -> dict[str, float]:
        return dict(self._values)

    def set_values(self, values: dict) -> None:
        """程序化设置归一化裁剪值（不触发 values_changed/手势信号）。"""
        clamped = self._clamped_values(values)
        if clamped != self._values:
            self._values = clamped
            self.update()

    # ------------------------------------------------------------------
    # 内部：钳制与拖拽
    # ------------------------------------------------------------------

    def _image_size(self) -> QtCore.QSize:
        if self._pixmap is not None:
            return self._pixmap.size()
        return QtCore.QSize(1, 1)

    def _min_span(self) -> tuple[float, float]:
        """归一化最小跨度（对应屏幕上约 2px，防拖成空区）。"""
        fitted = self.fitted_rect(self.size(), self._image_size())
        min_w = self.MIN_EDGE_PX / fitted.width() if fitted.width() > 0 else 0.5
        min_h = self.MIN_EDGE_PX / fitted.height() if fitted.height() > 0 else 0.5
        return min(0.49, min_w), min(0.49, min_h)

    def _clamped_values(self, values: dict) -> dict[str, float]:
        """把任意输入钳制为合法裁剪（0~1、左<右、上<下）。"""
        min_w, min_h = self._min_span()
        left = max(0.0, min(1.0, float(values.get("left", self._values["left"]))))
        top = max(0.0, min(1.0, float(values.get("top", self._values["top"]))))
        right = max(0.0, min(1.0, float(values.get("right", self._values["right"]))))
        bottom = max(0.0, min(1.0, float(values.get("bottom", self._values["bottom"]))))
        right = max(right, left + min_w)
        bottom = max(bottom, top + min_h)
        left = min(left, right - min_w)
        top = min(top, bottom - min_h)
        return {"left": left, "top": top, "right": right, "bottom": bottom}

    def _hit_test(self, pos: QtCore.QPointF) -> str | None:
        """按按下位置返回拖拽目标：'left'/'top'/'right'/'bottom'、角 'tl'/'tr'/'bl'/'br'、
        'move'（框内平移）；未命中返回 None。"""
        if not self.has_image():
            return None
        fitted = self.fitted_rect(self.size(), self._image_size())
        if fitted.isEmpty():
            return None
        left_pt = self.normalized_to_widget(self._values["left"], self._values["top"], fitted)
        right_pt = self.normalized_to_widget(self._values["right"], self._values["bottom"], fitted)
        left, top = left_pt.x(), left_pt.y()
        right, bottom = right_pt.x(), right_pt.y()
        tol = self.EDGE_TOLERANCE
        near_left = abs(pos.x() - left) <= tol
        near_right = abs(pos.x() - right) <= tol
        near_top = abs(pos.y() - top) <= tol
        near_bottom = abs(pos.y() - bottom) <= tol
        inside = left <= pos.x() <= right and top <= pos.y() <= bottom
        if (near_left or near_right) and (near_top or near_bottom):
            horizontal = "l" if near_left else "r"
            vertical = "t" if near_top else "b"
            return vertical + horizontal  # "tl"/"tr"/"bl"/"br"
        if near_left:
            return "left"
        if near_right:
            return "right"
        if near_top:
            return "top"
        if near_bottom:
            return "bottom"
        if inside:
            return "move"
        return None

    @staticmethod
    def _free_step(
        values: dict, active: str, nx: float, ny: float, min_w: float, min_h: float,
        press_norm: tuple[float, float] | None = None,
    ) -> dict:
        """自由（无纵横比锁定）拖拽步进（纯函数）：与旧行为一致。

        不修改入参：``values`` 通常是手势首帧 ``_press_values``，若原地修改
        会污染首帧状态，导致后续步进把偏移重复叠加（红框不跟随鼠标）。
        """
        values = dict(values)
        if active == "move":
            span_w = values["right"] - values["left"]
            span_h = values["bottom"] - values["top"]
            press_x, press_y = press_norm if press_norm is not None else (values["left"], values["top"])
            dx = nx - press_x
            dy = ny - press_y
            left = max(0.0, min(1.0 - span_w, values["left"] + dx))
            top = max(0.0, min(1.0 - span_h, values["top"] + dy))
            values["left"], values["top"] = left, top
            values["right"], values["bottom"] = left + span_w, top + span_h
        elif active in ("left", "right"):
            if active == "left":
                values["left"] = max(0.0, min(nx, values["right"] - min_w))
            else:
                values["right"] = max(values["left"] + min_w, min(1.0, nx))
        elif active in ("top", "bottom"):
            if active == "top":
                values["top"] = max(0.0, min(ny, values["bottom"] - min_h))
            else:
                values["bottom"] = max(values["top"] + min_h, min(1.0, ny))
        elif active in ("tl", "tr", "bl", "br"):
            if active in ("tl", "bl"):
                values["left"] = max(0.0, min(nx, values["right"] - min_w))
            else:
                values["right"] = max(values["left"] + min_w, min(1.0, nx))
            if active in ("tl", "tr"):
                values["top"] = max(0.0, min(ny, values["bottom"] - min_h))
            else:
                values["bottom"] = max(values["top"] + min_h, min(1.0, ny))
        else:
            return values
        return values

    def _apply_gesture(self, pos: QtCore.QPointF) -> None:
        """按当前拖拽目标更新归一化值；变化时发 values_changed。"""
        fitted = self.fitted_rect(self.size(), self._image_size())
        if fitted.isEmpty() or self._press_values is None or self._press_norm is None:
            return
        nx, ny = self.widget_to_normalized(pos, fitted)
        min_w, min_h = self._min_span()
        r = self._aspect_norm()
        if r is None:
            values = self._free_step(self._press_values, self._active, nx, ny, min_w, min_h, self._press_norm)
        else:
            # 纵横比锁定：先把手势首帧投影到锁定比例（程序化设置的旧值可能
            # 不符合比例），再按比例约束步进，保证拖拽期间比例恒成立。
            start = self._project_to_aspect(self._press_values)
            values = self._aspect_step(start, self._active, nx, ny, r, min_w, min_h, self._press_norm)
        if values != self._values:
            self._values = values
            self.update()
            self.values_changed.emit(dict(values))

    # ------------------------------------------------------------------
    # 鼠标与绘制
    # ------------------------------------------------------------------

    def mousePressEvent(self, event) -> None:
        if event.button() != QtCore.Qt.MouseButton.LeftButton:
            return
        active = self._hit_test(event.position())
        if active is None:
            self._active = None
            return
        self._active = active
        self._press_values = dict(self._values)
        fitted = self.fitted_rect(self.size(), self._image_size())
        self._press_norm = self.widget_to_normalized(event.position(), fitted)
        self.gesture_begin.emit()
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._active is not None and self._press_values is not None:
            self._apply_gesture(event.position())
            event.accept()
            return
        # 悬停：按命中目标切换光标形状
        active = self._hit_test(event.position())
        if active == "move":
            self.setCursor(QtCore.Qt.CursorShape.SizeAllCursor)
        elif active in ("left", "right"):
            self.setCursor(QtCore.Qt.CursorShape.SizeHorCursor)
        elif active in ("top", "bottom"):
            self.setCursor(QtCore.Qt.CursorShape.SizeVerCursor)
        elif active in ("tl", "br"):
            self.setCursor(QtCore.Qt.CursorShape.SizeFDiagCursor)
        elif active in ("tr", "bl"):
            self.setCursor(QtCore.Qt.CursorShape.SizeBDiagCursor)
        else:
            self.setCursor(QtCore.Qt.CursorShape.CrossCursor)

    def mouseReleaseEvent(self, event) -> None:
        if self._active is None:
            return
        self._active = None
        self._press_values = None
        self._press_norm = None
        self.gesture_end.emit()
        event.accept()

    def paintEvent(self, _event) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QtGui.QColor("#14161a"))
        fitted = self.fitted_rect(self.size(), self._image_size())
        if not self.has_image() or fitted.isEmpty():
            painter.setPen(QtGui.QColor("#8a9099"))
            painter.drawText(self.rect(), QtCore.Qt.AlignmentFlag.AlignCenter, "无预览")
            return
        painter.drawPixmap(fitted, self._pixmap, QtCore.QRectF(self._pixmap.rect()))
        left_pt = self.normalized_to_widget(self._values["left"], self._values["top"], fitted)
        right_pt = self.normalized_to_widget(self._values["right"], self._values["bottom"], fitted)
        left, top = left_pt.x(), left_pt.y()
        right, bottom = right_pt.x(), right_pt.y()
        crop_rect = QtCore.QRectF(left, top, right - left, bottom - top)
        # 框外压暗（即「被裁掉的部分」）
        outer = QtGui.QPainterPath()
        outer.addRect(fitted)
        inner = QtGui.QPainterPath()
        inner.addRect(crop_rect)
        painter.fillPath(outer.subtracted(inner), QtGui.QColor(0, 0, 0, 130))
        # 三分构图辅助线（区域足够大时才画）
        if crop_rect.width() >= 40 and crop_rect.height() >= 40:
            guide = QtGui.QPen(
                QtGui.QColor(255, 255, 255, 70),
                1,
                QtCore.Qt.PenStyle.DotLine,
            )
            painter.setPen(guide)
            for fraction in (1.0 / 3.0, 2.0 / 3.0):
                x = left + crop_rect.width() * fraction
                y = top + crop_rect.height() * fraction
                painter.drawLine(QtCore.QPointF(x, top), QtCore.QPointF(x, bottom))
                painter.drawLine(QtCore.QPointF(left, y), QtCore.QPointF(right, y))
        # 红色裁剪边线
        red = QtGui.QPen(QtGui.QColor("#ff4d4d"), 2)
        painter.setPen(red)
        painter.drawRect(crop_rect)
        # 四角手柄
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(QtGui.QColor("#ff4d4d"))
        half = self.HANDLE_SIZE / 2.0
        for cx, cy in ((left, top), (right, top), (left, bottom), (right, bottom)):
            painter.drawRect(QtCore.QRectF(cx - half, cy - half, self.HANDLE_SIZE, self.HANDLE_SIZE))
        # 纵横比锁定角标（裁剪框内左上角小字，提示当前锁定比例）
        if self._aspect_ratio is not None:
            label = self._aspect_label or f"{self._aspect_ratio:.3g}"
            painter.setPen(QtGui.QColor("#ff8a8a"))
            font = painter.font()
            font.setPointSizeF(max(6.0, font.pointSizeF() - 1.0))
            painter.setFont(font)
            painter.drawText(
                QtCore.QRectF(left + 4.0, top + 4.0, crop_rect.width() - 8.0, 16.0),
                QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignTop,
                label,
            )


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
        parameter = self.parameter
        if parameter.dialog == "directory":
            value = QtWidgets.QFileDialog.getExistingDirectory(None, parameter.label, self.edit.text())
        elif parameter.dialog == "save":
            value, _ = QtWidgets.QFileDialog.getSaveFileName(None, parameter.label, self.edit.text(), parameter.filter)
        else:
            value, _ = QtWidgets.QFileDialog.getOpenFileName(
                None, parameter.label, self.edit.text(), parameter.filter
            )
        if value:
            self.edit.setText(value)
            self.changed.emit(value)


class ColorPickerWidget(QtWidgets.QWidget):
    """颜色选择控件：色块按钮 + 十六进制文本，点击弹出 ``QColorDialog``。

    供「超级键」等需要用户选取颜色的节点使用。值以 ``'#rrggbb'`` 字符串
    持久化/传参；实现 ``value()``/``setValue()`` 与 ``changed`` 信号，使
    面板通用 ``values()``/``set_values()`` 分支直接可用。
    """

    changed = QtCore.Signal(str)

    def __init__(self, parameter: ParamDefinition, parent=None):
        super().__init__(parent)
        self.parameter = parameter
        self._color = QtGui.QColor(str(parameter.default))
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.swatch = QtWidgets.QPushButton()
        self.swatch.setFixedSize(56, 24)
        self.swatch.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.swatch.setToolTip("点击选择颜色")
        self.swatch.clicked.connect(self._pick)
        self.hex_label = QtWidgets.QLabel()
        self.hex_label.setStyleSheet("color:#b8bdc7;")
        layout.addWidget(self.swatch)
        layout.addWidget(self.hex_label, 1)
        self._apply_color()

    def _apply_color(self) -> None:
        name = self._color.name()
        self.swatch.setStyleSheet(
            f"QPushButton {{ background:{name}; border:1px solid #555; border-radius:2px; }}"
        )
        self.hex_label.setText(name)

    def _pick(self) -> None:
        color = QtWidgets.QColorDialog.getColor(
            self._color, None, "选择颜色",
            # QtWidgets.QColorDialog.ColorDialogOption.ShowAlphaChannel  # colordialog的透明控件就一个spinbox，简陋，交由透明通道合并节点进行透明度叠加
        )
        if color.isValid():
            self.setValue(color.name())
            self.changed.emit(self.value())

    def value(self) -> str:
        return self._color.name()

    def setValue(self, value) -> None:
        color = QtGui.QColor(str(value))
        if color.isValid() and color.name() != self._color.name():
            self._color = color
            self._apply_color()


class GifPreviewPlayer(QtCore.QObject):
    """Wand 解码的 GIF 逐帧播放器（透明区域与序列预览一致）。

    Qt 的 QMovie 会忽略 GIF 的透明色索引——把透明像素按调色板对应颜色
    **不透明**渲染（实测 transparent.gif：第 2 帧透明区域显示黑色、第 3–4 帧
    显示白色——各帧局部颜色表把索引 0 定义成不同颜色），因此带透明的 GIF
    预览改走本播放器：Wand coalesce 后逐帧直取 RGBA 字节（与格式化解包
    ``_format_animated_image`` 同源），QTimer 按帧延迟驱动换帧。

    仅用于小尺寸 GIF（估算 RGBA 内存 ≤ ``GIF_PREVIEW_MEMORY_BUDGET`` 且帧数
    有限）；大 GIF 仍走 QMovie 流式播放，避免预览卡顿与内存暴涨。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._next)
        self._wand = None
        self._durations: list[int] = []
        self._loop = 1          # 0 = 无限，正数 = 循环次数（调用方已归一化）
        self._count = 0
        self._index = 0
        self._repeats = 0
        self._on_frame = None

    def start(self, path: str, durations: list[int], loop: int, on_frame) -> bool:
        """打开 GIF 并 coalesce；成功后立即回调 ``on_frame(raw_rgba, w, h)`` 显示首帧并启动定时器。

        Wand/ImageMagick 不可用或解码失败时返回 ``False``（调用方回退 QMovie）。
        """
        try:
            require_wand(configure_imagemagick(), "GIF 预览")
            from wand.image import Image as WandImage

            self._wand = WandImage(filename=path)
            self._wand.coalesce()
        except Exception:
            self.stop()
            return False
        self._count = len(self._wand.sequence)
        self._durations = list(durations or [])
        self._loop = loop
        self._index = 0
        self._repeats = 0
        self._on_frame = on_frame
        self._show(0)
        self._schedule()
        return True

    def _show(self, index: int) -> None:
        try:
            raw, width, height = _wand_rgba_bytes(self._wand.sequence[index])
            if self._on_frame is not None:
                self._on_frame(raw, width, height)
        except Exception:
            self._timer.stop()  # 解码失败不再尝试换帧

    def _delay_ms(self) -> int:
        if not self._durations:
            return 100
        return max(10, self._durations[min(self._index, len(self._durations) - 1)])

    def _schedule(self) -> None:
        self._timer.start(self._delay_ms())

    def _next(self) -> None:
        self._index += 1
        if self._index >= self._count:
            self._repeats += 1
            if self._loop and self._repeats >= self._loop:
                self._timer.stop()
                return
            self._index = 0
        self._show(self._index)
        self._schedule()

    def pause(self) -> None:
        """暂停播放：停止帧定时器（当前帧保持显示）。

        窗口最小化/非前台时由面板调用，消除空闲时的换帧解码与重绘开销。
        """
        self._timer.stop()

    def resume(self) -> None:
        """恢复播放：按当前帧延迟重新启动帧定时器。"""
        if self._wand is not None:
            self._schedule()

    def stop(self) -> None:
        self._timer.stop()
        if self._wand is not None:
            try:
                self._wand.close()
            except Exception:
                pass
            self._wand = None


class CheckerPreviewLabel(QtWidgets.QLabel):
    """预览框：可绘制 PS 式棋盘格底纹（透明区域透出棋盘格）。

    棋盘格以**固定像素格子**平铺（``drawTiledPixmap``），图样尺寸只由
    ``CHECKER_CELL_PX`` 决定，**不受预览框尺寸/长宽比影响**（200×200 与
    1:1 大画布下格子大小一致）。开启时 paintEvent 先铺棋盘，再交回
    QLabel 绘制内容（图片/动画），透明像素直接透出棋盘格。
    """

    CHECKER_CELL_PX = 8   # 单格边长（像素）；图样固定像素尺寸
    CHECKER_COLORS = ("#232323", "#181818")  # 暗黑棋盘格
    # CHECKER_COLORS = ("#FFFFFF", "#C8C8C8")  # PS 默认白/浅灰

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._checker_enabled = True
        self._checker_tile: QtGui.QPixmap | None = None

    # ------------------------------------------------------------------
    # 棋盘格开关与瓦片
    # ------------------------------------------------------------------

    def set_checker_enabled(self, enabled: bool) -> None:
        """开启/关闭棋盘格底纹（只触发重绘，不触碰样式表/内容）。"""
        enabled = bool(enabled)
        if enabled != self._checker_enabled:
            self._checker_enabled = enabled
            self.update()

    def checker_enabled(self) -> bool:
        return self._checker_enabled

    def _tile(self) -> QtGui.QPixmap:
        """棋盘格瓦片（2×2 格，惰性生成一次）。"""
        if self._checker_tile is None:
            cell = self.CHECKER_CELL_PX
            tile = QtGui.QPixmap(cell * 2, cell * 2)
            tile.fill(QtGui.QColor(self.CHECKER_COLORS[0]))
            painter = QtGui.QPainter(tile)
            painter.fillRect(0, 0, cell, cell, QtGui.QColor(self.CHECKER_COLORS[1]))
            painter.fillRect(cell, cell, cell, cell, QtGui.QColor(self.CHECKER_COLORS[1]))
            painter.end()
            self._checker_tile = tile
        return self._checker_tile

    def paintEvent(self, event) -> None:
        if self._checker_enabled:
            painter = QtGui.QPainter(self)
            painter.drawTiledPixmap(self.rect(), self._tile())
            painter.end()
        super().paintEvent(event)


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

    def __init__(self, definition: NodeDefinition, parent=None, *, export_enabled: bool = False, scrub_frames: bool = False, export_path_param: str | None = None, preview_1to1: bool = False, crop_overlay: bool = False, preview_bg_param: str | None = None):
        super().__init__(parent)
        self.definition = definition
        self.widgets: dict[str, QtWidgets.QWidget] = {}
        self._scrub_frames = scrub_frames
        self._preview_1to1 = preview_1to1
        self._crop_overlay = crop_overlay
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
            widget = self.make_parameter_widget(parameter)
            self.widgets[parameter.name] = widget
            form.addRow(parameter.label, widget)
        if crop_overlay:
            # 可视化裁剪面板：源图 + 红色裁剪线（可拖拽）+ 结果缩略图 + 数值只读。
            self.crop_overlay = CropOverlayWidget()
            self.crop_overlay.values_changed.connect(self._on_crop_overlay_changed)
            self.crop_overlay.gesture_begin.connect(self.gesture_begin)
            self.crop_overlay.gesture_end.connect(self.gesture_end)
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
            self.preview.setFixedSize(self.PREVIEW_SIZE, self.PREVIEW_SIZE)
            # self.preview.setStyleSheet("background:#969696;padding:5px;border-radius:3px;")
            self.preview.setStyleSheet("background:#14161a;border:1px solid #444")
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
        if self._crop_overlay:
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
          （固定格子像素尺寸，不受预览框尺寸/长宽比影响）。
        """
        if not self._preview_bg_param or self._crop_overlay:
            return
        enabled = bool(self.values().get(self._preview_bg_param))
        if enabled and self._preview_bg_color == ALPHA_BG_CHECKER:
            # 棋盘格由 paintEvent 绘制：样式表只保留边框，不设背景色
            # （否则不透明背景会盖住棋盘格）。
            self.preview.set_checker_enabled(True)
            self.preview.setStyleSheet("border:1px solid #444")
        else:
            self.preview.set_checker_enabled(False)
            if enabled:
                self.preview.setStyleSheet(
                    f"background:{self._preview_bg_color};border:1px solid #444"
                )
            else:
                self.preview.setStyleSheet("background:#14161a;border:1px solid #444")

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
                movie.jumpToFrame(0)
                if self._preview_1to1:
                    # 1:1 查看 GIF：完全不缩放，预览框 = 动画原始画布尺寸
                    # （QMovie 不调 setScaledSize 即按原始尺寸播放）。
                    size = movie.currentPixmap().size()
                    if size.isEmpty():
                        size = QtCore.QSize(self.PREVIEW_SIZE, self.PREVIEW_SIZE)
                    self.preview.setFixedSize(size)
                    self.preview.setMovie(movie)
                    self._movie = movie
                    movie.start()
                    self.adjustSize()
                    self.geometry_changed.emit()
                else:
                    movie.setScaledSize(self._fit_preview_size(movie.currentPixmap().size()))
                    self.preview.setMovie(movie)
                    self._movie = movie
                    movie.start()
                return
        pixmap = QtGui.QPixmap(str(path))
        if pixmap.isNull():
            return
        if self._preview_1to1:
            # 1:1 分辨率查看：完全不缩放、不裁剪，预览框 = 图片原始像素尺寸。
            # 尺寸未变化时跳过 setFixedSize/adjustSize/geometry_changed
            # （同一结果反复 show_preview 不应触发节点重排，见 _on_gif_frame）。
            size = pixmap.size()
            if self.preview.size() != size:
                self.preview.setFixedSize(size)
                self.adjustSize()
                self.geometry_changed.emit()
            self.preview.setPixmap(pixmap)
        else:
            self.preview.setPixmap(pixmap.scaled(
                self._fit_preview_size(pixmap.size()),
                QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                QtCore.Qt.TransformationMode.SmoothTransformation,
            ))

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

    def _on_gif_frame(self, raw: bytes, width: int, height: int) -> None:
        """自定义播放器每帧回调：把 RGBA 字节显示到预览框（透明区域保留 alpha）。"""
        image = QtGui.QImage(raw, width, height, width * 4, QtGui.QImage.Format.Format_RGBA8888)
        if image.isNull():
            return
        image = image.copy()  # 与原始 bytes 缓冲解耦
        pixmap = QtGui.QPixmap.fromImage(image)
        if self._preview_1to1:
            # 1:1：预览框 = 帧原始像素尺寸，不缩放不裁剪。
            # 仅当尺寸变化时才 setFixedSize/adjustSize/geometry_changed——
            # GIF 帧尺寸恒定，逐帧触发会把每帧变成一次完整的节点重排
            # （sync_geometry → draw_node → align_widgets），空转数分钟后
            # 有几率在 Qt/shiboken 侧触发原生访问违例（0xC0000005）。
            size = QtCore.QSize(width, height)
            if self.preview.size() != size:
                self.preview.setFixedSize(size)
                self.adjustSize()
                self.geometry_changed.emit()
            self.preview.setPixmap(pixmap)
        else:
            self.preview.setPixmap(pixmap.scaled(
                self._fit_preview_size(QtCore.QSize(width, height)),
                QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                QtCore.Qt.TransformationMode.SmoothTransformation,
            ))

    def release_preview(self) -> None:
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
            self.preview.setMovie(None)
            movie.setFileName("")
            movie.deleteLater()
            self._movie = None
        if self._preview_1to1:
            # 1:1 查看：释放时恢复默认框尺寸，避免残留过大的预览框。
            self.preview.setFixedSize(self.PREVIEW_SIZE, self.PREVIEW_SIZE)
        self.preview.setPixmap(QtGui.QPixmap())
        self.preview.clear()
        self.preview.setText("无预览")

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

    def _fit_preview_size(self, source_size: QtCore.QSize) -> QtCore.QSize:
        """预览内容适配固定预览框：大于框则按纵横比缩小，否则原尺寸显示。"""
        if source_size.isEmpty():
            return source_size
        if (
            source_size.width() <= self.PREVIEW_SIZE
            and source_size.height() <= self.PREVIEW_SIZE
        ):
            return source_size
        return source_size.scaled(
            self.PREVIEW_SIZE,
            self.PREVIEW_SIZE,
            QtCore.Qt.AspectRatioMode.KeepAspectRatio,
        )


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


class StudioNodeItem(NodeItem):
    """NodeGraphQt 图形项：修正两处 0.6.44 默认布局问题。

    - 节点宽度由内容（端口/内嵌 widget）决定：标题只有在比整体内容更宽时
      才撑大节点，而不是把标题宽度无条件累加进总宽（否则标题每多一个字，
      节点就等宽变宽一点，尽管标题两侧还有大量空白）；
    - 内嵌 widget 水平方向恒居中，即使节点只有输入或只有输出
      （NodeGraphQt 默认把 widget 贴到无端口的一侧，造成视觉偏移）；
    - 内嵌组件的尺寸/对齐计算不受视野缩放（proxy 模式）隐藏的影响：
      NodeGraphQt 缩小视图时会隐藏内嵌组件，但那只是显示层降级，组件的
      真实几何（boundingRect）依然存在；若尺寸计算按 isVisible() 跳过它们，
      运行节点/参数变更/预览刷新在缩小时触发 draw_node() 会把节点板缩成
      「标题+端口」的极小尺寸（160×60），放大视图后组件重新显示、节点板
      却无法恢复（本 bug 根因）。

    通过 ``StudioNode.__init__`` 的 ``qgraphics_item=`` 注入，属于
    NodeGraphQt 官方的继承扩展点，不需要 monkeypatch。
    """

    def _widget_laid_out(self, widget) -> bool:
        """内嵌组件是否参与布局（尺寸计算/对齐）。

        非 proxy 模式维持原语义（显式隐藏的组件不参与布局）；
        proxy 模式下组件是被视野缩放隐藏的，仍必须按真实内容参与布局。
        """
        return self._proxy_mode or widget.isVisible()

    def _port_text_laid_out(self, port, text) -> bool:
        """端口标签是否参与宽度计算。

        非 proxy 模式维持原语义（不可见的标签不计）；
        proxy 模式下标签是被视野缩放隐藏的（draw_node 里还会按
        ``display_name`` 重新显示），宽度计算须按完整内容计。
        """
        return text.isVisible() or (self._proxy_mode and port.display_name)

    def _calc_size_horizontal(self):
        # width, height from node name text.
        text_w = self._text_item.boundingRect().width()
        text_h = self._text_item.boundingRect().height()

        # width, height from node ports.
        port_width = 0.0
        p_input_text_width = 0.0
        p_output_text_width = 0.0
        p_input_height = 0.0
        p_output_height = 0.0
        for port, text in self._input_items.items():
            if not port.isVisible():
                continue
            if not port_width:
                port_width = port.boundingRect().width()
            t_width = text.boundingRect().width()
            if self._port_text_laid_out(port, text) and t_width > p_input_text_width:
                p_input_text_width = text.boundingRect().width()
            p_input_height += port.boundingRect().height()
        for port, text in self._output_items.items():
            if not port.isVisible():
                continue
            if not port_width:
                port_width = port.boundingRect().width()
            t_width = text.boundingRect().width()
            if self._port_text_laid_out(port, text) and t_width > p_output_text_width:
                p_output_text_width = text.boundingRect().width()
            p_output_height += port.boundingRect().height()

        port_text_width = p_input_text_width + p_output_text_width

        # width, height from node embedded widgets.
        widget_width = 0.0
        widget_height = 0.0
        for widget in self._widgets.values():
            if not self._widget_laid_out(widget):
                continue
            w_width = widget.boundingRect().width()
            w_height = widget.boundingRect().height()
            if w_width > widget_width:
                widget_width = w_width
            widget_height += w_height

        side_padding = 0.0
        if all([widget_width, p_input_text_width, p_output_text_width]):
            port_text_width = max([p_input_text_width, p_output_text_width])
            port_text_width *= 2
        elif widget_width:
            side_padding = 10

        # 修复点：标题只在与“端口标签 + widget”整体比较时更宽才撑大节点。
        # 原实现是 port_width + max(标题, 端口标签) + padding + widget_width，
        # 标题宽度被无条件累加，导致节点宽随标题长度 1:1 增长。
        content_width = port_text_width + widget_width
        width = port_width + max([text_w, content_width]) + side_padding
        height = max([text_h, p_input_height, p_output_height, widget_height])
        if widget_height:
            height += 4.0
        height *= 1.05
        return width, height

    def _align_widgets_horizontal(self, v_offset):
        if not self._widgets:
            return
        rect = self.boundingRect()
        y = rect.y() + v_offset
        for widget in self._widgets.values():
            if not self._widget_laid_out(widget):
                continue
            widget_rect = widget.boundingRect()
            # 修复点：恒居中。原实现是 仅输出→贴左、仅输入→贴右、
            # 两侧都有→居中，导致单侧端口节点的 widget 明显偏移。
            x = rect.center().x() - (widget_rect.width() / 2)
            widget.widget().setTitleAlign("center")
            widget.setPos(x, y)
            y += widget_rect.height()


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
        super().__init__(qgraphics_item=StudioNodeItem)
        self.definition = definition
        self.help = help
        # NodeGraphQt registers and titles nodes from the class-level NODE_NAME;
        # shadow it with the concrete title so newly created nodes are named
        # after their declaration instead of the base default.
        self.NODE_NAME = definition.title
        for port in self.definition.inputs:
            self.add_input(port.name, display_name=port.show_name, color=self.PORT_COLORS[port.type])
        for port in self.definition.outputs:
            self.add_output(port.name, display_name=port.show_name, color=self.PORT_COLORS[port.type])
        self.params = self.definition.default_params()
        for name, value in self.params.items():
            self.create_property(name, value)
        self.panel = self.create_panel()
        self.embedded = EmbeddedPanelWidget(self.panel)
        self.add_custom_widget(self.embedded)
        self.embedded.setParentItem(self.view)
        self._sync_pending = False
        self.panel.geometry_changed.connect(self._schedule_sync_geometry)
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

    def _schedule_sync_geometry(self) -> None:
        """合并几何变更：同一事件循环批次内多次 geometry_changed 只触发一次
        sync_geometry。

        GIF 播放逐帧 emit geometry_changed（尺寸恒定但信号每帧都发），若每帧
        都 singleShot 一次，事件循环处理不过来时会堆积大量待执行的重排回调；
        合并后同一批次的多次变更只重排一次，消除布局风暴。
        """
        if self._sync_pending:
            return
        self._sync_pending = True
        QtCore.QTimer.singleShot(0, self._flush_sync_geometry)

    def _flush_sync_geometry(self) -> None:
        self._sync_pending = False
        self.embedded.sync_geometry()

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
