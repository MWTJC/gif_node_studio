"""UI 辅助控件：节点说明面板、节点库按钮、底部状态栏。"""

from __future__ import annotations

from pathlib import Path

from NodeGraphQt import BackdropNode
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtWidgets import QSpacerItem

from loguru import logger

from ..core.help_media import help_media_for
from ..media.media_info import display_metadata

# 节点库拖到画布的 MIME（ADR-0176）：负载 = 节点 kind（UTF-8）。
# 不借用库自带的 nodegraphqt/nodes（原生拖放通道）与 text/uri-list（文件拖入导入）。
NODE_KIND_MIME = "application/x-gif-node-studio.node-kind"


class _HelpImage(QtWidgets.QLabel):
    """节点说明静态配图（PNG）：按面板可用宽度缩放，只缩不放（ADR-0207）。

    以设备像素比换算出物理像素目标宽再取最小（<= 源图宽）：512 宽的配图在
    175% 缩放的屏上按 430 物理像素绘制仍清晰；源图比可用宽度小时按原尺寸显示，
    不放大（放大必发虚）。
    """

    def __init__(self, source: QtGui.QPixmap, parent=None):
        super().__init__(parent)
        self._source = source
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignHCenter | QtCore.Qt.AlignmentFlag.AlignTop)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)

    def resizeEvent(self, event):
        self._rescale()
        super().resizeEvent(event)

    def _rescale(self) -> None:
        if self._source.isNull():
            return
        ratio = self.devicePixelRatioF() or 1.0
        target = int(round(max(self.width(), 0) * ratio))
        if target <= 0:
            return
        if target >= self._source.width():
            pixmap = QtGui.QPixmap(self._source)  # 只缩不放：保留原尺寸与 DPR
        else:
            pixmap = self._source.scaledToWidth(
                target, QtCore.Qt.TransformationMode.SmoothTransformation
            )
            pixmap.setDevicePixelRatio(ratio)
        self.setPixmap(pixmap)


class _HelpMovie(QtWidgets.QLabel):
    """节点说明动图（GIF）：QMovie 播放，按可用宽度缩放（只缩不放，ADR-0207）。"""

    def __init__(self, path: Path, parent=None):
        super().__init__(parent)
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignHCenter | QtCore.Qt.AlignmentFlag.AlignTop)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)
        self._movie = QtGui.QMovie(str(path), parent=self)
        if not self._movie.isValid():
            raise ValueError(f"动图无法播放：{path}")
        self._native = self._movie.currentImage().size()
        if not self._native.isValid() or self._native.isEmpty():
            self._movie.jumpToFrame(0)
            self._native = self._movie.currentImage().size()
        self.setMovie(self._movie)
        self._movie.start()

    def resizeEvent(self, event):
        self._rescale()
        super().resizeEvent(event)

    def _rescale(self) -> None:
        if self._native.isEmpty():
            return
        ratio = self.devicePixelRatioF() or 1.0
        target = int(round(max(self.width(), 0) * ratio))
        if target <= 0:
            return
        target = min(target, self._native.width())  # 只缩不放
        height = max(1, int(round(self._native.height() * target / self._native.width())))
        self._movie.setScaledSize(QtCore.QSize(target, height))
        self.setFixedSize(
            max(1, int(round(target / ratio))), max(1, int(round(height / ratio)))
        )

    def stop(self) -> None:
        self._movie.stop()


class HelpWidget(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        layout = QtWidgets.QVBoxLayout(self)
        self.title = QtWidgets.QLabel("节点说明")
        self.title.setStyleSheet("font-size:18px;font-weight:bold")
        # 内容区（节点说明 + 输出元数据）放进滚动区：加配图后内容会超过停靠面板
        # 高度，纵向滚动条按需出现（不长期占横向空间，面板宽度保持 280，ADR-0207）。
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QtWidgets.QWidget()
        content_layout = QtWidgets.QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        # 用 QGroupBox 对右侧面板的输出文本内容进行分割：节点说明一组、输出元数据一组，标题即分组名，便于按区块阅读。
        self.info_box = QtWidgets.QGroupBox("节点说明")
        info_layout = QtWidgets.QVBoxLayout(self.info_box)
        self.category = QtWidgets.QLabel()
        self.text = QtWidgets.QLabel("选择节点以查看用途与操作说明。")
        self.text.setWordWrap(True)
        self.text.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
        # 配图列：按节点 kind 自动拾取 data/help/<kind>.png|.gif（或 _2.png…），无图则空
        self.images_layout = QtWidgets.QVBoxLayout()
        info_layout.addWidget(self.category)
        info_layout.addWidget(self.text)
        info_layout.addLayout(self.images_layout)
        self.metadata_box = QtWidgets.QGroupBox("输出元数据")
        metadata_layout = QtWidgets.QVBoxLayout(self.metadata_box)
        self.metadata = QtWidgets.QLabel("运行节点后将在此显示输出元数据。")
        self.metadata.setWordWrap(True)
        self.metadata.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        metadata_layout.addWidget(self.metadata)
        content_layout.addWidget(self.info_box)
        content_layout.addWidget(self.metadata_box)
        content_layout.addItem(QSpacerItem(20, 20, QtWidgets.QSizePolicy.Policy.Minimum, QtWidgets.QSizePolicy.Policy.Expanding))
        self.scroll.setWidget(content)
        layout.addWidget(self.title)
        layout.addWidget(self.scroll, 1)
        self._media_widgets: list[QtWidgets.QWidget] = []
        self._media_paths: list[Path] = []
        self._media_kind: str | None = None

    # --- 配图（ADR-0207） ---

    def _clear_media(self) -> None:
        """移除当前配图（GIF 先停 QMovie，避免旧动画继续占用定时器）。"""
        for widget in self._media_widgets:
            stop = getattr(widget, "stop", None)
            if callable(stop):
                stop()
            # 不能用 setParent(None)：已显示过的子控件失去父级会立刻变成顶层窗口，
            # 在删前那一段被画到屏幕左上角，滚动节点库连续换说明时表现为「小窗口闪烁」。
            # 先隐藏再交由 deleteLater 删除即可（布局里已 removeWidget，对象随后销毁）。
            self.images_layout.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        self._media_widgets = []
        self._media_paths = []
        self._media_kind = None

    def _set_media(self, kind: str) -> None:
        """按节点 kind 换配图；无配图 → 清空（面板照旧只显示文字）。

        同一 kind 重复刷新（反复点同一节点、悬停同一库按钮）直接返回：不拆不建
        配图控件，否则控件销毁/重建会让面板在反复点击时闪一下（ADR-0210）。
        """
        if kind and kind == self._media_kind:
            return
        self._clear_media()
        self._media_kind = kind
        for path in help_media_for(kind):
            widget: QtWidgets.QWidget | None = None
            try:
                if path.suffix.lower() == ".gif":
                    widget = _HelpMovie(path)
                else:
                    pixmap = QtGui.QPixmap(str(path))
                    if pixmap.isNull():
                        logger.warning("节点说明配图无法读取，已跳过：{}", path)
                        continue
                    widget = _HelpImage(pixmap)
            except Exception as exc:  # 配图坏了不影响面板文字
                logger.warning("节点说明配图加载失败（{}）：{}", exc, path)
                continue
            self.images_layout.addWidget(widget)
            self._media_widgets.append(widget)
            self._media_paths.append(path)

    def current_media_paths(self) -> list[Path]:
        """当前显示的配图文件路径（测试/自检用）。"""
        return list(self._media_paths)

    def show_node(self, node):
        if isinstance(node, BackdropNode):
            return
        self.title.setText(node.definition.title)
        self.category.setText(f"类型：{node.definition.category.value}")
        self.text.setText(node.help)
        self.metadata.setText(self._metadata_text(node))
        self._set_media(getattr(node.definition, "kind", ""))

    @staticmethod
    def _metadata_text(node) -> str:
        """输出元数据文本：有结果 → 结果；空态 → 基础字段骨架（ADR-0142）。

        空态骨架来自节点自身的 ``METADATA_SPEC``（族基类默认 / 具体节点覆写）；
        未声明字段的节点回落通用占位文案。骨架只列基础字段，动态探测项在运行
        后追加（``spec.extras`` 用一行提示表达）。
        """
        if node.output_metadata:
            return display_metadata(node.output_metadata)
        spec = getattr(node, "METADATA_SPEC", None)
        skeleton = spec.skeleton_text() if spec is not None else ""
        return skeleton or "运行节点后将在此显示输出元数据。"

    def show_definition(self, definition, help_text: str) -> None:
        """显示节点库悬停按钮对应的节点类型说明（尚无输出元数据）。"""
        self.title.setText(definition.title)
        self.category.setText(f"类型：{definition.category.value}")
        self.text.setText(help_text)
        self.metadata.setText("")
        self._set_media(getattr(definition, "kind", ""))

    def show_default(self) -> None:
        """无悬停按钮、无选中节点时的默认占位文案。"""
        self.title.setText("节点说明")
        self.category.setText("")
        self.text.setText("选择节点以查看用途与操作说明。")
        self.metadata.setText("运行节点后将在此显示输出元数据。")
        self._clear_media()


class LibraryButton(QtWidgets.QPushButton):
    """节点库按钮：列表式「左图标 + 右标题」整行按钮。

    QPushButton 全宽单列排布（每分类一组 QVBoxLayout）。曾改为方形
    「上图下字」QToolButton 网格（2 列），实际使用效率不高，按 git 历史
    （5c1faaf）改回列表式：分类图标（18px 缩略）+ 标题，一行一个节点，
    信息密度与扫读效率更高。

    图标来源 = 节点的单一定义（``definition.icon``，qtawesome 叠加图标，
    与节点标题栏同源，ADR-0111）。悬停仍通知主窗口显示对应节点类型说明。
    """

    hover_entered = QtCore.Signal(object)
    hover_left = QtCore.Signal()

    # 节点列表图标缩略尺寸（与标题栏图标同源）。
    ICON_SIZE = 36

    def __init__(self, definition, help_text: str, parent=None):
        super().__init__(definition.title, parent)
        self.definition = definition
        self.help_text = help_text
        # 分类图标：与节点标题栏同源（definition.icon，ADR-0111），18px 缩略。
        icon = definition.icon
        if not icon.isNull():
            self.setIcon(icon)
            self.setIconSize(QtCore.QSize(self.ICON_SIZE, self.ICON_SIZE))
        # 列表式整行按钮：标题左对齐（默认 Fusion 按钮居中的是整块内容）。
        # 两态用同一套 border / padding 几何（只换颜色），否则 hover/键盘高亮切换时
        # 按钮高度变化 2px，鼠标滑过列表时整列竖直抖动。
        self._base_style = (
            "QPushButton { text-align: left; border: 1px solid transparent; border-radius: 4px; }"
        )
        self._active_style = (
            "QPushButton { text-align: left; background-color: #3d5a80; "
            "border: 1px solid #7aa2d6; border-radius: 4px; }"
        )
        self.setStyleSheet(self._base_style)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._press_pos: QtCore.QPoint | None = None
        self._dragging = False

    def set_search_active(self, active: bool) -> None:
        """键盘检索当前项高亮（ADR-0180）：焦点留在检索框里，按钮拿不到 :focus，
        由主窗口按当前项切换本按钮样式（与鼠标 hover 共用同一个当前项指针）。"""
        self.setStyleSheet(self._active_style if active else self._base_style)

    def enterEvent(self, event):
        self.hover_entered.emit(self)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hover_left.emit()
        super().leaveEvent(event)

    # --- 拖到画布添加（ADR-0176）：按下越过阈值才起拖，起拖后不再触发 clicked ---

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
            self._dragging = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (
            self._press_pos is not None
            and not self._dragging
            and event.buttons() & QtCore.Qt.MouseButton.LeftButton
            and (event.position().toPoint() - self._press_pos).manhattanLength()
            >= QtWidgets.QApplication.startDragDistance()
        ):
            self._dragging = True
            self._press_pos = None
            try:
                self._start_drag()
            finally:
                # 拖放结束（含取消）后这次按下不算点击：清按下态，随后到达的
                # 鼠标释放事件在 mouseReleaseEvent 里被吞掉。
                self.setDown(False)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._dragging:
            self._dragging = False
            self._press_pos = None
            self.setDown(False)
            event.accept()
            return
        self._press_pos = None
        super().mouseReleaseEvent(event)

    def _start_drag(self):
        mime = QtCore.QMimeData()
        mime.setData(NODE_KIND_MIME, QtCore.QByteArray(self.definition.kind.encode("utf-8")))
        drag = QtGui.QDrag(self)
        drag.setMimeData(mime)
        pixmap = self.icon().pixmap(QtCore.QSize(self.ICON_SIZE, self.ICON_SIZE))
        if not pixmap.isNull():
            drag.setPixmap(pixmap)
            drag.setHotSpot(QtCore.QPoint(pixmap.width() // 2, pixmap.height() // 2))
        self._exec_drag(drag)

    def _exec_drag(self, drag):
        """起拖出口（单独方法便于测试用桩替换：offscreen 不能跑平台拖放循环）。"""
        drag.exec(QtCore.Qt.DropAction.CopyAction)


class LibraryFilterEdit(QtWidgets.QLineEdit):
    """节点库过滤输入框：键盘检索入口（ADR-0180）。

    - 文本变化由外部接管过滤（``textChanged``）；
    - Esc：有文字 → 清空（ADR-0172 既有行为）；无文字 → 发 ``escape_requested``
      （主窗口把焦点还给画布）；
    - ↑ / ↓：发 ``navigate_requested``（±1），由主窗口在可见按钮间移动当前项；
    - Enter / Return：发 ``submit_requested(bool)``（添加当前项节点；Shift+Enter 发 False = 只添加不自动连线，ADR-0186）；
    - Tab：本地吃掉（不重聚焦、不换焦点）。

    Tab 键的拦截按 Qt 官方机制走 ``ShortcutOverride``（QEvent::ShortcutOverride：
    快捷键即将触发时会发给聚焦控件，控件 ``accept()`` 即表示自己处理该键，
    随后收到普通 KeyPress；QLineEdit 的默认实现只对 ``< Qt::Key_Escape`` 的
    可打印键 accept，Tab/回车/方向键不在其内，所以这里显式补 Tab）。
    """

    navigate_requested = QtCore.Signal(int)
    submit_requested = QtCore.Signal(bool)
    escape_requested = QtCore.Signal()

    def event(self, event):
        if (
            event.type() == QtCore.QEvent.Type.ShortcutOverride
            and event.key() == QtCore.Qt.Key.Key_Tab
        ):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        key = event.key()
        if key == QtCore.Qt.Key.Key_Down:
            self.navigate_requested.emit(1)
            event.accept()
            return
        if key == QtCore.Qt.Key.Key_Up:
            self.navigate_requested.emit(-1)
            event.accept()
            return
        if key in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter):
            auto_connect = not bool(event.modifiers() & QtCore.Qt.KeyboardModifier.ShiftModifier)
            self.submit_requested.emit(auto_connect)
            event.accept()
            return
        if key == QtCore.Qt.Key.Key_Tab:
            # 焦点已在检索框内：不重复聚焦、不让 QLineEdit 当制表符处理。
            event.accept()
            return
        if key == QtCore.Qt.Key.Key_Escape:
            if self.text():
                self.clear()
            else:
                self.escape_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class LibraryCategorySection(QtWidgets.QWidget):
    """节点库分类折叠容器：可点组头（箭头）+ 按钮内容区。

    Qt 原生 QGroupBox 不支持折叠，故由「组头 QToolButton + 内容 QWidget」两段组成。
    ``content`` 是对外契约的按钮容器（``MainWindow.node_category_groups[category]``）：
    它的 layout 只放 LibraryButton，既有「每分类一按钮组」的遍历契约不变。

    ``set_expanded`` 是程序设置（不发 toggled）；用户点组头才发 ``toggled``，
    由主窗口据此更新会话内折叠状态（不持久化，过滤期间强制展开不污染状态，ADR-0191）。
    """

    toggled = QtCore.Signal(bool)  # True = 展开（仅用户点击组头时发出）

    _HEADER_QSS = (
        "QToolButton { font-weight: bold; text-align: left; "
        "padding: 4px 2px; border: none; }"
    )

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.header = QtWidgets.QToolButton(self)
        self.header.setText(title)
        self.header.setCheckable(True)
        self.header.setChecked(True)
        self.header.setAutoRaise(True)
        self.header.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.header.setArrowType(QtCore.Qt.ArrowType.DownArrow)
        self.header.setStyleSheet(self._HEADER_QSS)
        self.header.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.header.clicked.connect(self._on_header_clicked)

        self.content = QtWidgets.QWidget(self)
        self._content_layout = QtWidgets.QVBoxLayout(self.content)
        self._content_layout.setContentsMargins(0, 0, 0, 0)
        self._content_layout.setSpacing(2)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.header)
        layout.addWidget(self.content)

    def body_layout(self) -> QtWidgets.QVBoxLayout:
        """按钮容器布局：调用方把 LibraryButton 加到这里。"""
        return self._content_layout

    def title(self) -> str:
        return self.header.text()

    def is_expanded(self) -> bool:
        return self.header.isChecked()

    def set_expanded(self, expanded: bool) -> None:
        """程序设置折叠状态（不发 toggled、不改会话内折叠状态）。"""
        expanded = bool(expanded)
        self.header.setChecked(expanded)
        self.header.setArrowType(
            QtCore.Qt.ArrowType.DownArrow if expanded else QtCore.Qt.ArrowType.RightArrow
        )
        self.content.setVisible(expanded)

    def _on_header_clicked(self, checked: bool) -> None:
        self.set_expanded(checked)
        self.toggled.emit(checked)


class StatusBar(QtWidgets.QStatusBar):
    """底部状态栏（继承重写）。

    调用方未指定持续时间（``timeout=0``）时，统一按 3Hz 闪烁 3 下（约 1 秒），
    随后把**原消息**持续显示 5 秒后自动恢复（清除）；调用方指定了持续时间则
    直接按原语义显示。所有未指定持续时间的调用行为一致（统一）。
    """

    FLASH_HZ = 3            # 闪烁频率（Hz）：3Hz = 每周期约 333ms
    FLASH_COUNT = 3         # 闪烁次数
    HOLD_MS = 5000          # 闪烁结束后原消息持续显示时长

    def __init__(self, parent=None):
        super().__init__(parent)
        self._flash_message = ""
        self._flash_ticks = 0
        self._flash_timer = QtCore.QTimer(self)
        # 一个闪烁周期 = 亮/灭两拍，3Hz 下每拍约 167ms。
        self._flash_timer.setInterval(round(1000 / (2 * self.FLASH_HZ)))
        self._flash_timer.timeout.connect(self._on_flash_tick)

    def showMessage(self, message, timeout=0):
        # 调用方指定了持续时间：按 QStatusBar 原语义显示（含自动清除），并中止闪烁。
        if timeout:
            self._flash_timer.stop()
            super().showMessage(message, timeout)
            return
        # 未指定持续时间：先亮起消息，再开始 3Hz 闪烁。
        self._flash_timer.stop()
        self._flash_message = message or ""
        self._flash_ticks = 0
        super().showMessage(self._flash_message)
        self._flash_timer.start()

    def _on_flash_tick(self):
        self._flash_ticks += 1
        if self._flash_ticks % 2 == 1:
            super().showMessage(self._flash_message)   # 亮
        else:
            super().clearMessage()                     # 灭
        if self._flash_ticks >= 2 * self.FLASH_COUNT:
            self._flash_timer.stop()
            # 闪烁结束后保持显示原消息（用户需求：不再显示「持续处理」）。
            super().showMessage(self._flash_message, self.HOLD_MS)
