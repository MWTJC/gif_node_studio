from __future__ import annotations

import json
import os
import random
import shutil
import tempfile
import time
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from loguru import logger

from NodeGraphQt import NodeGraph, BackdropNode
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtWidgets import QMenuBar, QSpacerItem
import qtawesome as qta
from .actions import ACTIONS, GRAPH_MENU, MENUBAR, NODE_MENU, SEP, TOOLBAR
from ..media.backend import MediaBackend
from ..nodes.backdrop import BACKDROP_DEFINITION, BACKDROP_HELP, EditableBackdropNode
from ..core.domain import AnalysisResult, MediaKind, MediaManifest, MultiOutput, SequenceArtifact
from ..core.logging_setup import add_faulthandler_observer, heartbeat, setup_logging
from ..media.media_info import describe_output, display_metadata, format_bytes
from ..nodes.node_base import (
    ChoiceParam,
    NodeDefinition,
    ParameterPanel,
    PortType,
    SliderSpinBox,
    StudioNode,
)
from ..nodes.nodes import NODE_CLASSES, NodeCategory, node_class_by_kind, node_definitions, node_help_by_kind
from .settings_manager import (
    SettingsDialog,
    SettingsManager,
    apply_color_scheme,
    apply_grid_mode,
    apply_pipe_style,
)
from ..runner.async_worker import AsyncExecutionWorker, TimedResult

# 导出型终端节点（gif 合成 / 格式化 PNG 输出）：导出按钮按节点类上声明的
# EXPORT_KIND 分派（nodes.GifExportNode.EXPORT_KIND == "gif" 等），
# 固定缓存文件/目录名按节点类的 CACHE_FILENAME 取——不再平行维护 kind
# 字符串集合与文件名常量（曾因两处同步遗漏导致导出分派与缓存路径漂移）。

# PNG 序列导出默认文件名前缀（导出时弹保存框的默认文件名）。
PNG_EXPORT_DEFAULT_PREFIX = "sequence_"

# 背景框（NodeGraphQt BackdropNode）：不是 StudioNode，不进 NODE_CLASSES/执行链，
# 仅作为画布分组框存在。定义、说明与实现全部收归 backdrop 模块（标题栏双击
# 就地重命名，无弹窗路径）；此处仅导入其定义供节点库按钮与 create_backdrop 使用。


# ---------------------------------------------------------------------------
# 节点方案存档：剥离纯 UI 字段
# ---------------------------------------------------------------------------
# NodeGraphQt 的 save_session 会写入每个节点的 color/border_color/text_color
# ——这些只影响画布外观（节点颜色、文字颜色），与项目
# 功能（节点类型、参数、连线、位置）无关，还会随主题/布局变化产生无意义 diff。
# 保存时统一剥离；加载时 NodeGraphQt._deserialize 对缺失属性使用模型默认值
# （节点尺寸由内容重新计算），因此旧存档（含这些字段）与新存档都可正常读取。
SESSION_UI_ONLY_KEYS = ("color", "border_color", "text_color", )


def save_session_clean(graph, path) -> None:
    """保存节点方案，但剥离与项目功能无关的纯 UI 字段（节点/边框/文本颜色、宽高）。

    - 序列化仍走 ``graph.serialize_session()``（节点参数、连线、位置、图样式完整保留）；
    - 逐节点移除 ``SESSION_UI_ONLY_KEYS`` 后按 NodeGraphQt 相同的 JSON 风格落盘
      （ensure_ascii=True，文件纯 ASCII，任何区域设置下都可被 load_session 读取）。
    """
    data = graph.serialize_session()
    for node_data in data.get("nodes", {}).values():
        for key in SESSION_UI_ONLY_KEYS:
            node_data.pop(key, None)
    with open(path, "w", encoding="utf-8") as file_out:
        json.dump(data, file_out, indent=2, separators=(",", ":"))


# ---------------------------------------------------------------------------
# 旧存档兼容读取：按当前节点定义清洗会话数据（ADR-0080）
# ---------------------------------------------------------------------------
# NodeGraphQt 的 _deserialize 对每个节点 custom 字典里的每个键调用
# model.set_property，未知键直接抛 NodePropertyError——旧存档因节点参数
# 变更（如 ADR-0077 移除 GIF 合成的 optimize_layers/optimize_transparency）必然
# 命中，导致整个方案无法读取且界面上无任何提示。方案 = 反序列化前按
# 节点 type_ 清洗 custom：丢弃当前节点不存在的键、choice 取值回退默认值；
# 缺失的参数键无需处理（NodeGraphQt 对缺失属性保持模型默认值，加载后的
# 模型→面板同步也按当前参数定义重建）。


@dataclass
class SessionLoadReport:
    """旧存档兼容读取的调整报告（供加载/导入后的用户提示）。"""

    dropped_params: list[tuple[str, str, tuple[str, ...]]] = field(default_factory=list)
    # (节点标题, type_, 被丢弃的参数键) —— 节点里已不存在的参数
    unknown_types: list[tuple[str, str]] = field(default_factory=list)
    # (type_, 节点标题) —— 当前未注册的节点类型（NodeGraphQt 静默跳过该节点）
    reset_choices: list[tuple[str, str, str]] = field(default_factory=list)
    # (节点标题, 参数名, 旧值) —— choice 取值已不在当前选项内，回退到默认值

    def has_adjustments(self) -> bool:
        return bool(self.dropped_params or self.unknown_types or self.reset_choices)


# type_ → (该节点类型当前接受的自定义属性名集合, 参数定义或 None)。按
# type_ 记忆化：一个进程内节点注册是静态的，同一类型只需实例化一次。
_NODE_COMPAT_CACHE: dict[str, tuple[frozenset[str], NodeDefinition | None]] = {}


def _node_compat_info(identifier: str, factory) -> tuple[frozenset[str], NodeDefinition | None] | None:
    """返回 ``(allowed_custom_keys, definition)``，未注册类型返回 None。

    allowed 派生自节点实例模型（``model.properties`` ∪
    ``model.custom_properties``），与 NodeGraphQt _deserialize 里
    ``model.set_property`` 的合法键判定完全一致——参数、内嵌面板属性
    （node_parameters）以及未来任何新增自定义属性都会自动包含，不随
    StudioNode 的参数声明方式漂移。
    """
    cached = _NODE_COMPAT_CACHE.get(identifier)
    if cached is not None:
        return cached
    node_class = factory.nodes.get(identifier)
    if node_class is None:
        return None
    node = node_class()  # 无参构造是 NodeGraphQt 契约；面板为 Qt 控件，需已存在 QApplication
    cached = (
        frozenset(node.model.properties) | frozenset(node.model.custom_properties),
        getattr(node, "definition", None),
    )
    _NODE_COMPAT_CACHE[identifier] = cached
    return cached


def sanitize_session_data(data: dict, factory) -> SessionLoadReport:
    """旧存档兼容清洗：过滤当前节点类不支持的参数/取值，返回调整报告。

    在 ``graph.load_session``/``import_session`` 之前对解析出的会话字典逐
    节点处理（存档文件本身不改写）：

    - ``custom`` 中不在当前节点模型属性集合里的键：丢弃并记录（否则
      NodeGraphQt 抛 ``NodePropertyError``，整个方案读不出来）；
    - choice 参数的存档取值已不在当前选项内：回退为该参数默认值并记录
      （QComboBox.setCurrentText 对未知文本静默保持原索引，不回退会导致
      ``node.params`` 与面板控件值分歧）。旧存档 custom 里冗余的
      ``node_parameters`` 内嵌字典同样回退——反序列化期间面板
      ``set_values`` 先于加载后的模型同步执行，未知 aspect 类标签会抛
      ``KeyError``；
    - 存档节点类型未注册：NodeGraphQt 静默跳过该节点及其连线，记录以便
      加载后提示用户。
    """
    report = SessionLoadReport()

    def _coerce_choices(container: dict, definition: NodeDefinition, title: str, reported: set[str]) -> None:
        for param in definition.params:
            if not isinstance(param, ChoiceParam) or not param.choices:
                continue
            value = container.get(param.name)
            if isinstance(value, str) and value not in param.choices:
                container[param.name] = deepcopy(param.default)
                if param.name not in reported:
                    reported.add(param.name)
                    report.reset_choices.append((title, param.name, value))

    for n_id, n_data in data.get("nodes", {}).items():
        if not isinstance(n_data, dict):
            continue
        identifier = n_data.get("type_")
        title = str(n_data.get("name") or identifier or n_id)
        info = _node_compat_info(identifier, factory) if isinstance(identifier, str) else None
        if info is None:
            if identifier is not None:
                report.unknown_types.append((str(identifier), title))
            continue
        allowed, definition = info
        custom = n_data.get("custom")
        if not isinstance(custom, dict):
            continue
        dropped = [key for key in custom if key not in allowed]
        if dropped:
            report.dropped_params.append((title, str(identifier), tuple(dropped)))
            for key in dropped:
                custom.pop(key)
        if definition is not None:
            reported: set[str] = set()
            _coerce_choices(custom, definition, title, reported)
            nested = custom.get("node_parameters")
            if isinstance(nested, dict):
                _coerce_choices(nested, definition, title, reported)
    return report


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

    def show_definition(self, definition, help_text: str) -> None:
        """显示节点库悬停按钮对应的节点类型说明（尚无输出元数据）。"""
        self.title.setText(definition.title)
        self.category.setText(f"类型：{definition.category.value}")
        self.text.setText(help_text)
        self.metadata.setText("")

    def show_default(self) -> None:
        """无悬停按钮、无选中节点时的默认占位文案。"""
        self.title.setText("节点说明")
        self.category.setText("")
        self.text.setText("选择节点以查看用途与操作说明。")
        self.metadata.setText("运行节点后将在此显示输出元数据。")


class LibraryButton(QtWidgets.QPushButton):
    """节点库按钮：鼠标滑过时通知主窗口显示对应节点类型说明。"""

    hover_entered = QtCore.Signal(object)
    hover_left = QtCore.Signal()

    def __init__(self, definition, help_text: str, parent=None):
        super().__init__(definition.title, parent)
        self.definition = definition
        self.help_text = help_text

    def enterEvent(self, event):
        self.hover_entered.emit(self)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hover_left.emit()
        super().leaveEvent(event)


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


class MainWindow(QtWidgets.QMainWindow):
    # 自动模式全局执行限频：每秒最多 3 次（防止拖动参数时频繁重算）。
    AUTO_MIN_INTERVAL = 1.0 / 3.0

    # faulthandler 检测到疑似卡死（主线程心跳过期）时发出；观察者在
    # faulthandler 定时器线程调用 emit → 自动排队到 GUI 线程执行槽。
    unstable_detected = QtCore.Signal(str)

    def __init__(self, workspace=None, settings: SettingsManager | None = None):
        super().__init__()
        # 设置管理器（QSettings，软件根目录 settings.ini）：应用启动时恢复
        # 保存的颜色主题/连线样式/背景网格；测试可注入临时路径的管理器。
        self.settings = settings if settings is not None else SettingsManager()
        # 底部状态栏使用继承重写的 StatusBar：未指定持续时间时统一
        # 3Hz 闪烁 3 下 → 原消息持续 5 秒（见 StatusBar 类说明）。
        self.setStatusBar(StatusBar(self))
        # 不稳定警告：faulthandler 检测到疑似卡死时常驻状态栏右侧（红色），
        # 运行成功/保存方案后自动隐藏（软件已恢复响应）。
        self._unstable_warning = QtWidgets.QLabel("⚠ 软体不稳定！请注意保存！")
        self._unstable_warning.setStyleSheet("color:#ff6b6b;font-weight:bold;")
        self._unstable_warning.hide()
        self.statusBar().addPermanentWidget(self._unstable_warning)
        self.unstable_detected.connect(self._on_unstable_detected)
        add_faulthandler_observer(self.unstable_detected.emit)
        # GUI 心跳：5 秒一次；faulthandler 转储时据此判断主线程是否已卡死
        # （心跳过期 = 超过 30s 未泵动事件循环 → 通知不稳定）。
        self._heartbeat_timer = QtCore.QTimer(self)
        self._heartbeat_timer.setInterval(5000)
        self._heartbeat_timer.timeout.connect(heartbeat)
        self._heartbeat_timer.start()
        # 日志初始化（进程内幂等）：节点执行日志写入软件根目录 logs/app.log。
        setup_logging()
        self.setWindowTitle("GIF Node Studio")
        self.setWindowIcon(qta.icon('mdi.animation', color='grey'))
        # 临时缓存目录：默认软件根目录下 cache/（打包后为 exe 目录下 cache/），
        # 可在设置中修改（下次启动生效）；workspace 参数（测试注入）优先。
        self.backend = MediaBackend(workspace or self.settings.cache_dir())
        self.backend.clear_workspace()
        self.worker = AsyncExecutionWorker(self); self.active_request = None; self.active_revisions = {}; self.operation_elapsed = {}; self.auto_mode = False
        # 缓存超限淘汰提示：工作线程写入（_execute_step），UI 线程在运行完成时显示并清空。
        self._cache_eviction_note = None
        self._auto_pending: list[StudioNode] = []
        self._auto_last_run = 0.0
        self._auto_timer = QtCore.QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.timeout.connect(self._flush_auto_run)
        # 画布重绘冻结状态（窗口最小化时 setUpdatesEnabled(False)，恢复时解冻）。
        self._view_frozen = False
        self.graph = NodeGraph()
        # 右键菜单命令引用表（单 action 管理器）：_build_graph_context_menu 登记，
        # _build_toolbar 复用同一 QAction（工具栏不再为同一命令创建独立动作）。
        self._ctx_commands: dict[str, object] = {}
        # 方案会话状态：当前保存路径（None = 尚未保存）与未保存更改标记。
        self._session_path: Path | None = None
        self._session_dirty = False
        # 移除 NodeGraphQt 视图自带的撤销/重做菜单项：顶栏撤销/重做为唯一来源，
        # 否则同一窗口内两个 Ctrl+Z 动作在 Qt 快捷键映射中歧义，两者都不触发。
        graph_qmenu = self.graph.get_context_menu("graph").qmenu
        for action in list(graph_qmenu.actions()):
            if action.text() in ("&Undo", "&Redo"):
                graph_qmenu.removeAction(action)
        # 顺带清掉撤销/重做项留下的前导分隔线（viewer 在其后 addSeparator）。
        while graph_qmenu.actions() and graph_qmenu.actions()[0].isSeparator():
            graph_qmenu.removeAction(graph_qmenu.actions()[0])
        # 应用启动时恢复上次保存的连线样式/背景网格（设置界面不可见，
        # 由工具栏切换后自动保存；默认：曲线连线 + 网格线背景）。
        apply_pipe_style(self.graph, self.settings.pipe_style())
        apply_grid_mode(self.graph, self.settings.grid_mode())
        # 上下文菜单（Graph/Nodes/Pipes）由代码构建，不再读取 hotkeys.json。
        self._build_graph_context_menu()

        # 背景框：用支持标题就地重命名的 EditableBackdropNode 替换 NodeGraphQt 的
        # 内建注册（类型字符串不变，见 backdrop 模块 docstring——旧存档反序列化
        # 同样得到就地重命名能力）。内建注册在 NodeGraph.__init__ 时写入工厂，
        # 公共 API 无「按类型替换」能力（重复注册会抛错），故先清空工厂再整体
        # 注册（内建仅注册了 BackdropNode，无其他内置节点，清空无副作用）。
        factory = self.graph.node_factory
        factory.clear_registered_nodes()
        self.graph.register_node(EditableBackdropNode, alias="Backdrop")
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
        self._hovered_button: LibraryButton | None = None
        self._selected_node: StudioNode | None = None
        self._build_node_library()
        self._build_toolbar()
        self._build_context_menus()
        # 主窗口菜单栏（QMenuBar）最后构建：画布菜单命令经 _ctx_commands 复用，
        # 纯工具栏动作经 alias 解析（_action_for_key 对未构建者按需物化，
        # 因此 TOOLBAR 精简后 MENUBAR 引用的动作仍可用）。
        self._build_menu_bar()
        self.graph.node_created.connect(self._on_node_created)
        self.graph.node_selected.connect(self._on_selected)
        self.graph.node_selection_changed.connect(self._on_selection_changed)
        self.graph.nodes_deleted.connect(self._on_nodes_deleted)
        self.graph.port_connected.connect(self._on_port_connected)
        self.graph.port_disconnected.connect(self._on_connection_changed)
        self.graph.property_changed.connect(self._on_property_changed)
        self.worker.succeeded.connect(self._run_succeeded)
        self.worker.failed.connect(self._run_failed)
        self.worker.cancelled.connect(self._run_cancelled)
        self.worker.started.connect(lambda _request_id: self.stop_action.setEnabled(True))
        self.worker.rejected.connect(lambda _id: self.statusBar().showMessage("已有任务运行中"))
        self.worker.step_started.connect(self._step_started)
        self.worker.step_succeeded.connect(self._step_succeeded)
        self.worker.operation_timing.connect(lambda request_id, elapsed: self.operation_elapsed.__setitem__(request_id, elapsed))
        self.worker.progress.connect(self._on_progress)
        self.statusBar().showMessage(f"缓存：{self.backend.workspace}")
        logger.info(f"缓存：{self.backend.workspace}")
        # 空格键 = 切换自动模式（全局事件过滤器；焦点在数值/文本输入框或弹窗打开时放行）。
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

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
                button = LibraryButton(definition, node_help_by_kind(definition.kind))
                button.hover_entered.connect(self._on_library_hover)
                button.hover_left.connect(self._on_library_leave)
                button.clicked.connect(lambda _checked=False, kind=definition.kind: self.create_node(kind))
                group.addWidget(button)
            if category is NodeCategory.BACKDROP:
                # 背景框不是 StudioNode（不在 NODE_CLASSES 注册表/执行链中）：
                # 单独添加按钮，点击走 create_backdrop。
                button = LibraryButton(BACKDROP_DEFINITION, BACKDROP_HELP)
                button.hover_entered.connect(self._on_library_hover)
                button.hover_left.connect(self._on_library_leave)
                button.clicked.connect(lambda _checked=False: self.create_backdrop())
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
        # 进度文本独立于进度条承载：QProgressBar 在不确定模式（range 0,0，
        # 即 fraction=None 的「忙」状态）下 ``text()`` 恒返回空字符串（Qt
        # 行为），format 里的 label 永远不会被绘制——因此把文本移到独立的
        # QLabel，进度条本体只负责百分比（确定模式）或忙动画（不确定模式）。
        self.progress_label = QtWidgets.QLabel()
        self.progress_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.progress_label.setStyleSheet("color:#9aa0aa;")
        self.progress_label.setVisible(False)
        outer = QtWidgets.QWidget()
        outer_layout = QtWidgets.QVBoxLayout(outer)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.addWidget(scroll, 1)
        outer_layout.addWidget(self.progress_label)
        outer_layout.addWidget(self.progress_bar)
        self.node_library_dock.setWidget(outer)
        self.addDockWidget(QtCore.Qt.DockWidgetArea.LeftDockWidgetArea, self.node_library_dock)

    # --- 不稳定警告（faulthandler 心跳检测，GUI 线程执行） ---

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

    def _resolve_handler(self, adef):
        """把 ActionDef.handler 解析为可调用对象（str = MainWindow 方法名）。"""
        if callable(adef.handler):
            return adef.handler
        return getattr(self, adef.handler)

    @staticmethod
    def _set_action_shortcut(action, shortcut) -> None:
        """设置动作快捷键：支持单个（str/QKeySequence）与多个（list）。"""
        if isinstance(shortcut, (list, tuple)):
            action.setShortcuts(shortcut)
        elif shortcut is not None:
            action.setShortcut(shortcut)

    def _apply_action_icon(self, action, adef) -> None:
        """按动作定义设置 qtawesome 图标（图标名/颜色均在 actions.py 一处定义）。"""
        if adef.icon:
            kwargs = {"color": adef.icon_color} if adef.icon_color else {}
            action.setIcon(qta.icon(adef.icon, **kwargs))

    def _build_graph_context_menu(self):
        """画布右键菜单：按 ``actions.GRAPH_MENU`` 布局构建（纯代码，单 action 管理器）。"""
        menu = self.graph.get_context_menu("graph")
        for top_label, items in GRAPH_MENU:
            self._build_menu_items(menu.add_menu(top_label), items)

    def _build_menu_items(self, parent, items) -> None:
        """递归构建画布菜单项：动作键 / 子菜单 / 分隔线。"""
        for item in items:
            if item is SEP:
                parent.add_separator()
                continue
            if isinstance(item, tuple):
                sub_label, sub_items = item
                self._build_menu_items(parent.add_menu(sub_label), sub_items)
                continue
            adef = ACTIONS[item]
            command = parent.add_command(adef.label, self._resolve_handler(adef), shortcut=adef.shortcut)
            self._apply_action_icon(command.qaction, adef)
            self._ctx_commands[adef.key] = command
            if adef.alias:
                # 与 _build_toolbar 复用路径一致：菜单命令的别名也挂到 MainWindow，
                # 别名存在性不依赖 TOOLBAR 成员资格（edit.clone→clone_action 等）。
                setattr(self, adef.alias, command.qaction)

    def _build_context_menus(self):
        """节点右键菜单：按 ``actions.NODE_MENU`` 布局构建（选中集语义）。

        - 命令登记在指定节点类上一次，NodeGraphQt 的 ``NodesMenu.add_command
          (node_class=...)`` 会自动把动作附加到全部子类节点的子菜单
          （``BaseMenu.get_menu`` 按 isinstance 命中）；
        - 删除/克隆作用于**全部选中节点**（右键节点未选中时仅作用于该节点）；
        - 快捷键单点登记：清空连线 Ctrl+D、适配选中 F 由节点菜单持有；
          Ctrl+C（克隆）由画布「克隆」持有——节点级动作的 node_id 仅在
          右键弹菜单时注入，不能作为全局快捷键。
        """
        menu = self.graph.context_nodes_menu()
        for node_class, groups in NODE_MENU:
            for group_index, group in enumerate(groups):
                for key in group:
                    adef = ACTIONS[key]
                    command = menu.add_command(
                        adef.label, self._resolve_handler(adef),
                        node_class=node_class, shortcut=adef.shortcut)
                    self._ctx_commands[adef.key] = command
                    if adef.alias:
                        setattr(self, adef.alias, command.qaction)
                if group_index < len(groups) - 1:
                    sub = menu.qmenu.get_menu(node_class.__name__)
                    if sub is not None:
                        sub.addSeparator()

    def _create_pure_action(self, adef):
        """按 ActionDef 创建纯工具栏动作（非菜单命令）并挂到 alias 属性。

        动作的物化点：被任意布局（TOOLBAR / MENUBAR）引用时按需创建，
        别名存在性不再由 TOOLBAR 成员资格决定——从 TOOLBAR 移除某键而
        菜单栏仍引用时不会 AttributeError。
        """
        action = QtGui.QAction(adef.label, self)
        self._apply_action_icon(action, adef)
        self._set_action_shortcut(action, adef.shortcut)
        handler = self._resolve_handler(adef)
        if adef.checkable:
            action.setCheckable(True)
            action.toggled.connect(handler)
        else:
            action.triggered.connect(handler)
        if adef.alias:
            setattr(self, adef.alias, action)
        return action

    def _build_toolbar(self):
        """顶栏：按 ``actions.TOOLBAR`` 布局构建（单 action 管理器）。

        菜单+工具栏双挂的动作直接复用画布菜单的同一 QAction（含快捷键与图标），
        纯工具栏动作经 _create_pure_action 新建；标签/图标/快捷键/处理函数
        均来自 actions.ACTIONS。
        """
        toolbar = self.addToolBar("方案与运行")
        toolbar.setOrientation(QtCore.Qt.Orientation.Horizontal)
        toolbar.setMovable(False)
        self.addToolBar(QtCore.Qt.ToolBarArea.TopToolBarArea, toolbar)
        for key in TOOLBAR:
            if key is SEP:
                toolbar.addSeparator()
                continue
            adef = ACTIONS[key]
            if key in self._ctx_commands:
                action = self._ctx_commands[key].qaction  # 复用菜单同一 QAction
                if adef.alias:
                    setattr(self, adef.alias, action)
            else:
                action = self._create_pure_action(adef)
            toolbar.addAction(action)
        # 撤销/重做（NodeGraphQt 内置 QUndoStack）：可用状态随撤销栈 index 变化
        # 更新（视图自带撤销/重做菜单项已在 __init__ 移除，避免同键歧义）。
        undo_stack = self.graph.undo_stack()
        undo_stack.indexChanged.connect(self._update_undo_redo_actions)
        # 撤销/重做后把模型属性同步回 node.params 与参数面板（PropertyChangedCmd
        # 只更新模型数据，面板/params 不会自动恢复，见 _on_undo_index_changed）。
        undo_stack.indexChanged.connect(self._on_undo_index_changed)
        self._last_undo_pos = (undo_stack.count(), undo_stack.index())
        self._update_undo_redo_actions()
        # 停止按钮初始禁用（仅运行中可用）。
        self.stop_action.setEnabled(False)

    def _action_for_key(self, key):
        """按动作键解析到实际 QAction（单 action 管理器）：

        画布/节点菜单命令 → ``_ctx_commands[key].qaction``；
        纯工具栏动作 → 构建时经 alias 挂在 MainWindow 上；若尚未构建
        （该动作只被 TOOLBAR 之外的布局引用，如 MENUBAR），按需经
        _create_pure_action 物化。
        """
        if key in self._ctx_commands:
            return self._ctx_commands[key].qaction
        adef = ACTIONS[key]
        if not adef.alias:
            return None
        action = getattr(self, adef.alias, None)
        if action is None:
            action = self._create_pure_action(adef)
        return action

    def _build_menu_bar(self):
        """主窗口菜单栏（QMenuBar）：按 ``actions.MENUBAR`` 布局列出全部
        动作，多级子菜单用嵌套元组表达。

        菜单项复用与右键菜单/工具栏**同一** QAction（见 _action_for_key），
        因此快捷键、图标、勾选状态（如「自动」）与别处自动一致；
        节点级动作依赖右键菜单注入的 node_id，不放入菜单栏。
        """
        bar = self.menuBar()
        for top_label, items in MENUBAR:
            top_menu = bar.addMenu(top_label)
            self._populate_menu(top_menu, items)

    def _populate_menu(self, qmenu, items) -> None:
        """按布局表填充 QMenu：动作键 / 子菜单 / 分隔线。"""
        for item in items:
            if item is SEP:
                qmenu.addSeparator()
                continue
            if isinstance(item, tuple):
                sub_label, sub_items = item
                self._populate_menu(qmenu.addMenu(sub_label), sub_items)
                continue
            action = self._action_for_key(item)
            if action is not None:
                qmenu.addAction(action)

    # --- 右键菜单命令实现（节点级，func(graph, node)） ---

    def _ctx_delete_node(self, graph, node):
        """删除节点：右键节点在选中集中 → 删除全部选中节点（用户需求）；
        右键节点未选中 → 仅删除该节点（不牵连既有选中集）。"""
        if node is not None and node in graph.selected_nodes():
            self.delete_selection()
        elif node is not None:
            self.delete_nodes([node])
        else:
            self.delete_selection()

    def _ctx_duplicate_node(self, graph, node):
        """克隆节点：与删除同款语义——右键节点在选中集中 → 克隆全部选中；
        右键节点未选中 → 仅克隆该节点。"""
        if node is not None and node in graph.selected_nodes():
            self.clone_selection()
        elif node is not None:
            self._clone_nodes([node])
        else:
            self.clone_selection()

    def _ctx_clear_connections(self, graph, node):
        if self.worker.busy:
            self.statusBar().showMessage("节点运行中，暂不能清空连线")
            return
        graph.undo_stack().beginMacro(f"清空 {node.NODE_NAME} 连线")
        try:
            for port in node.input_ports() + node.output_ports():
                port.clear_connections()
        finally:
            graph.undo_stack().endMacro()
        self._mark_dirty(node)

    def _ctx_fit_to_selection(self, graph, node):
        # 右键节点可能未被选中：以该节点为唯一选中对象执行「适配选中」。
        graph.clear_selection()
        node.set_selected(True)
        graph.fit_to_selection()

    def _ctx_rename_backdrop(self, graph, node):
        # 右键菜单「重命名背景框」：触发标题就地编辑（与双击标题栏同机制，无弹窗）。
        node.view.begin_title_edit()

    # --- 画布菜单命令实现（graph 级，func(graph)） ---

    def _ctx_quit(self, graph):
        """文件菜单「退出」：关闭主窗口（走 closeEvent 的未保存提示与清理）。"""
        self.close()

    def _finalize_pasted(self, pasted) -> list:
        """粘贴/克隆后的通用收尾：同步模型属性 → self.params → 面板并绑定回调。

        与 load_preset 相同的参数同步（见 ADR-0024），使粘贴产生的节点功能完整
        （可运行/导出/联动自动模式），参数与源节点一致、状态为脏。
        """
        clones = [node for node in pasted if isinstance(node, StudioNode)]
        for node in clones:
            node.params = {name: node.get_property(name) for name in node.params}
            node.panel.set_values(node.params)
            self._bind_node(node)
            node.set_status("dirty")
        return clones

    def import_preset(self, *_args):
        """导入节点方案：把磁盘方案合并进当前画布（不清空现有节点）。

        预设文件即 NodeGraphQt session JSON（save_session_clean 落盘），
        先经 ``sanitize_session_data`` 做旧存档兼容清洗（丢弃节点里已不
        存在的参数、choice 取值回退默认值），再以 clear_session=False
        反序列化合并；导入的新节点不触发 node_created，需手动绑定面板并
        同步参数（与 load_preset 相同，但只处理新增节点——已绑定的节点
        跳过）。
        """
        if self.worker.busy:
            self.statusBar().showMessage("节点运行中，暂不能导入方案")
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(None, "导入节点预设", "", "节点方案 (*.json)")
        if not path:
            return
        data, report = self._read_session_compat(path)
        if data is None:
            return
        try:
            self.graph.deserialize_session(data, clear_session=False, clear_undo_stack=True)
        except Exception as exc:
            logger.exception("导入方案失败: %s", path)
            QtWidgets.QMessageBox.critical(self, "无法导入方案", f"导入 {path} 失败：{exc}")
            return
        imported = 0
        for node in self.graph.all_nodes():
            if not isinstance(node, StudioNode) or node.id in self.panels:
                continue
            self._bind_node(node)
            node.params = {k: node.get_property(k) for k in node.params}
            node.panel.set_values(node.params)
            node.output_data = None
            node.preview_output = None
            node.output_metadata = {}
            node.dirty = True
            node.set_status("dirty")
            imported += 1
        self._session_dirty = True  # 导入 = 合并进当前方案，属未保存更改
        self._show_load_report(report, f"已导入 {imported} 个节点")

    def clear_session_prompt(self, *_args):
        """清空当前方案：确认后移除全部节点并清理面板/缓存。"""
        if self.worker.busy:
            self.statusBar().showMessage("节点运行中，暂不能清空方案")
            return
        ret = QtWidgets.QMessageBox.question(self, "清空方案", "确定清空当前画布上的全部节点吗？")
        if ret != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        nodes = [node for node in self.graph.all_nodes() if isinstance(node, StudioNode)]
        self._release_previews(nodes)
        for node in nodes:
            self.backend.for_node(node.id).clear_cache()
            self.panels.pop(node.id, None)
        self._auto_pending.clear()
        self._auto_timer.stop()
        self.graph.clear_session()
        self._selected_node = None
        self._refresh_help()
        # 清空后视为全新的未保存文档。
        self._session_path = None
        self._session_dirty = True
        self.statusBar().showMessage("方案已清空")

    def create_node(self, kind):
        viewer = self.graph.viewer()
        center = viewer.mapToScene(viewer.viewport().rect().center())
        node_class = node_class_by_kind(kind)
        node = self.graph.create_node(
            f"{node_class.__identifier__}.{node_class.__name__}",
            # color='#1e1e1e'  # fution暗黑色
        )
        bounds = node.view.boundingRect()
        # 随机位置偏移：新节点默认都落在画布中心，连续新建会完全重叠；
        # 以节点尺寸的比例随机错开（±10%），避免多个节点堆在一起。
        jitter_x = random.uniform(-0.10, 0.10) * bounds.width()
        jitter_y = random.uniform(-0.10, 0.10) * bounds.height()
        # push_undo=False：创建后居中定位不应产生撤销记录，否则第一次撤销只会
        # 把节点移回原位而不是删除刚创建的节点。
        node.set_property(
            "pos",
            [
                center.x() - bounds.width() / 2 + jitter_x,
                center.y() - bounds.height() / 2 + jitter_y,
            ],
            push_undo=False,
        )
        # 创建节点后无需点击节点即可在右侧面板查看其说明。
        self._selected_node = node
        self._refresh_help()
        return node

    def create_backdrop(self):
        """创建背景框（EditableBackdropNode，分组框，不参与执行链）。

        - 若当前有节点处于选中状态：新背景框尺寸覆盖选中节点的范围（含 40px 边距）；
        - 否则：在画布中央创建默认尺寸背景框。
        尺寸/位置以 push_undo=False 写入，视为“创建”的一部分——第一次撤销即删除
        背景框（与 create_node 对 pos 的处理一致，避免撤销只把框移回原位）。

        节点类型字符串由 EditableBackdropNode.type_ 派生（与内建 BackdropNode
        相同的 "nodeGraphQt.nodes.BackdropNode"，见 backdrop 模块 docstring）。
        """
        if self.worker.busy:
            self.statusBar().showMessage("节点运行中，暂不能创建背景框")
            return
        selected = [n for n in self.graph.selected_nodes() if not isinstance(n, BackdropNode)]
        node = self.graph.create_node(EditableBackdropNode.type_, name=BACKDROP_DEFINITION.title)
        if selected:
            # 覆盖选中节点的范围（BackdropNodeItem.calc_backdrop_size：节点外扩 40px）。
            size = node.view.calc_backdrop_size([n.view for n in selected])
        else:
            viewer = self.graph.viewer()
            center = viewer.mapToScene(viewer.viewport().rect().center())
            bounds = node.view.boundingRect()
            size = {
                "pos": [center.x() - bounds.width() / 2, center.y() - bounds.height() / 2],
                "width": bounds.width(),
                "height": bounds.height(),
            }
        node.set_property("width", size["width"], push_undo=False)
        node.set_property("height", size["height"], push_undo=False)
        node.set_property("pos", [float(size["pos"][0]), float(size["pos"][1])], push_undo=False)
        self._session_dirty = True
        message = f"已创建背景框（覆盖 {len(selected)} 个选中节点）" if selected else "已创建背景框"
        self.statusBar().showMessage(message)
        return node

    def _on_node_created(self, node):
        self._bind_node(node)
        self._session_dirty = True

    def _on_property_changed(self, node, name, value):
        """任何节点的 name 属性变更都视为方案变更。

        标题就地编辑（普通节点与背景框的 NodeTextItem）经
        ``viewer.node_name_changed → graph._on_node_name_changed → set_name``
        提交，不经过应用的 rename 方法，需要在这里标记未保存（重命名入口
        只有就地编辑这一种，弹框路径已删除）。
        """
        if name == "name":
            self._session_dirty = True

    def _bind_node(self, node):
        """Attach application callbacks to both new and deserialized nodes."""
        if not isinstance(node, StudioNode) or node.id in self.panels:
            return
        self.panels[node.id] = node.panel
        node.panel.changed.connect(lambda values, n=node: self._params_changed(n, values))
        node.panel.gesture_begin.connect(lambda n=node: self._param_gesture_begin(n))
        node.panel.gesture_end.connect(lambda n=node: self._param_gesture_end(n))
        node.panel.run_requested.connect(lambda n=node: self._on_node_run_clicked(n))
        node.panel.export_requested.connect(lambda n=node: self.export_node(n))
        # 注入透明背景色（1:1 查看节点「透明背景」勾选后使用；其余节点无该参数则无效果）。
        node.panel.set_preview_bg_color(self._alpha_bg_color())

    def _on_selected(self, node):
        self._selected_node = node if isinstance(node, StudioNode) else None
        self._refresh_help()
        # node.panel.show_preview(self.preview_path_for_node(node))  # 拟废弃，点击节点时，无需刷新prev

    # --- 节点说明面板：悬停节点库按钮 > 当前选中节点 > 默认文案 ---

    def _on_library_hover(self, button):
        self._hovered_button = button
        self.help.show_definition(button.definition, button.help_text)

    def _on_library_leave(self):
        self._hovered_button = None
        self._refresh_help()

    def _refresh_help(self):
        """刷新右侧说明面板：优先显示鼠标滑过的节点库按钮说明；
        没有滑过按钮时显示当前选中节点的说明；两者皆无则显示默认文案。"""
        if self._hovered_button is not None:
            self.help.show_definition(self._hovered_button.definition, self._hovered_button.help_text)
        elif self._selected_node is not None:
            self.help.show_node(self._selected_node)
        else:
            self.help.show_default()

    def _on_selection_changed(self, _sel_nodes, _unsel_nodes):
        # node_selected 只在单击节点时触发；清空选择（点击空白画布/删除节点）时
        # 靠 selection_changed 把选中跟踪归零，说明面板回退到默认文案。
        selected = [node for node in self.graph.selected_nodes() if isinstance(node, StudioNode)]
        self._selected_node = selected[-1] if selected else None
        self._refresh_help()

    def _on_nodes_deleted(self, node_ids):
        """节点被移除（删除/撤销创建）后清理选中跟踪，避免说明面板引用已移除的节点。"""
        if self._selected_node is not None and self._selected_node.id in node_ids:
            self._selected_node = None
            self._refresh_help()
        self._session_dirty = True

    def _params_changed(self, node, values):
        gesture = getattr(self, "_param_gesture", None)
        if gesture is not None and gesture["node"] is node:
            gesture["dirty"] = True
            # 延迟开宏：首次真实变化才 begin_undo，确保宏内第一个 PropertyChangedCmd
            # 的 old_val 是手势前的值；空手势（按下未拖动）根本不产生撤销记录。
            if gesture["stack"] is None:
                graph = node.graph
                if graph is not None:
                    graph.begin_undo(f"调整 {node.NODE_NAME} 参数")
                    gesture["stack"] = graph
        node.params = values
        # 只写发生变化的键：减少撤销命令数量（滑条/裁剪拖拽逐 tick 只更新被拖的边）。
        for name, value in values.items():
            if node.get_property(name) == value:
                continue
            node.set_property(name, value)
        self._session_dirty = True
        self._mark_dirty(node)
        if self.auto_mode: self._request_auto_run(node)

    # --- 参数手势撤销折叠：滑条/可视化裁剪的整个拖拽 = 一条撤销记录 ---
    # （连续控件拖拽逐 tick 触发 changed，若每 tick 都压撤销会刷屏撤销栈；
    #  宏在首次变化时才开启（见 _params_changed），空手势不会有任何撤销记录。）

    def _param_gesture_begin(self, node):
        if getattr(self, "_param_gesture", None) is not None:
            return  # 理论上同一时刻只有一个手势，防御性跳过
        self._param_gesture = {"node": node, "dirty": False, "stack": None}

    def _param_gesture_end(self, node):
        gesture = getattr(self, "_param_gesture", None)
        if gesture is None or gesture["node"] is not node:
            return
        self._param_gesture = None
        stack = gesture["stack"]
        if stack is not None:
            stack.end_undo()
            # 栈顶宏入栈时 index 已就位（宏内首个 push 即 count+1/index+1），
            # endMacro 后 index 不再变化，indexChanged 路径（_on_undo_index_changed）
            # 因 pos==prev 会跳过同步——这里显式对齐一次模型→参数→面板，
            # 覆盖手势最后 tick 与面板控件不一致的残留场景。
            self._sync_params_from_model()

    # --- 顶栏/菜单共用操作（复用 hotkey_functions 的 graph 级功能函数） ---
    # 方法统一接受 ``*_args``：画布右键菜单的 GraphAction.executed 会发出
    # graph 参数（见 _build_graph_context_menu），无参调用（工具栏 triggered）
    # 也兼容。

    def select_all_nodes(self, *_args):
        from .hotkeys.hotkey_functions import select_all_nodes as _fn
        _fn(self.graph)

    def fit_to_selection(self, *_args):
        from .hotkeys.hotkey_functions import fit_to_selection as _fn
        _fn(self.graph)

    def reset_zoom(self, *_args):
        from .hotkeys.hotkey_functions import reset_zoom as _fn
        _fn(self.graph)

    def layout_graph_down(self, *_args):
        from .hotkeys.hotkey_functions import layout_graph_down as _fn
        _fn(self.graph)

    def _set_pipe_style_value(self, value: int) -> None:
        """应用连线样式并持久化（工具栏循环切换与画布菜单直接选择共用）。"""
        from NodeGraphQt.constants import PipeLayoutEnum
        from .hotkeys.hotkey_functions import angle_pipe, curved_pipe, straight_pipe

        labels = {PipeLayoutEnum.ANGLE.value: "折线", PipeLayoutEnum.STRAIGHT.value: "直线", PipeLayoutEnum.CURVED.value: "曲线"}
        funcs = {PipeLayoutEnum.ANGLE.value: angle_pipe, PipeLayoutEnum.STRAIGHT.value: straight_pipe, PipeLayoutEnum.CURVED.value: curved_pipe}
        funcs[value](self.graph)
        self.settings.set_pipe_style(value)
        self.statusBar().showMessage(f"连线样式：{labels[value]}")

    def _pipe_curved(self, *_args):
        from NodeGraphQt.constants import PipeLayoutEnum
        self._set_pipe_style_value(PipeLayoutEnum.CURVED.value)

    def _pipe_straight(self, *_args):
        from NodeGraphQt.constants import PipeLayoutEnum
        self._set_pipe_style_value(PipeLayoutEnum.STRAIGHT.value)

    def _pipe_angle(self, *_args):
        from NodeGraphQt.constants import PipeLayoutEnum
        self._set_pipe_style_value(PipeLayoutEnum.ANGLE.value)

    def toggle_pipe_style(self, *_args):
        """循环切换连线样式：折线(angle) → 直线(straight) → 曲线(curved)。"""
        from NodeGraphQt.constants import PipeLayoutEnum

        values = [PipeLayoutEnum.ANGLE.value, PipeLayoutEnum.STRAIGHT.value, PipeLayoutEnum.CURVED.value]
        current = self.graph.pipe_style()
        index = values.index(current) if current in values else -1
        self._set_pipe_style_value(values[(index + 1) % len(values)])

    def _set_grid_mode_value(self, value: int) -> None:
        """应用背景网格并持久化（工具栏循环切换与画布菜单直接选择共用）。"""
        from NodeGraphQt.constants import ViewerEnum
        from .hotkeys.hotkey_functions import bg_grid_dots, bg_grid_lines, bg_grid_none

        labels = {ViewerEnum.GRID_DISPLAY_NONE.value: "无", ViewerEnum.GRID_DISPLAY_DOTS.value: "圆点", ViewerEnum.GRID_DISPLAY_LINES.value: "网格线"}
        funcs = {ViewerEnum.GRID_DISPLAY_NONE.value: bg_grid_none, ViewerEnum.GRID_DISPLAY_DOTS.value: bg_grid_dots, ViewerEnum.GRID_DISPLAY_LINES.value: bg_grid_lines}
        funcs[value](self.graph)
        self.settings.set_grid_mode(value)
        self.statusBar().showMessage(f"背景网格：{labels[value]}")

    def _grid_none(self, *_args):
        from NodeGraphQt.constants import ViewerEnum
        self._set_grid_mode_value(ViewerEnum.GRID_DISPLAY_NONE.value)

    def _grid_lines(self, *_args):
        from NodeGraphQt.constants import ViewerEnum
        self._set_grid_mode_value(ViewerEnum.GRID_DISPLAY_LINES.value)

    def _grid_dots(self, *_args):
        from NodeGraphQt.constants import ViewerEnum
        self._set_grid_mode_value(ViewerEnum.GRID_DISPLAY_DOTS.value)

    def toggle_grid_mode(self, *_args):
        """循环切换背景网格：无 → 圆点 → 网格线。"""
        from NodeGraphQt.constants import ViewerEnum

        values = [
            ViewerEnum.GRID_DISPLAY_NONE.value,
            ViewerEnum.GRID_DISPLAY_DOTS.value,
            ViewerEnum.GRID_DISPLAY_LINES.value,
        ]
        current = self.graph.scene().grid_mode
        index = values.index(current) if current in values else -1
        self._set_grid_mode_value(values[(index + 1) % len(values)])

    def clear_selection(self, *_args):
        """取消全选（画布菜单「取消全选」；graph 参数兼容）。"""
        self.graph.clear_selection()

    def open_settings(self, *_args):
        """打开设置对话框（固定尺寸；QTabWidget 切换「设置」/「关于」）。"""
        dialog = SettingsDialog(
            self.settings,
            parent=self,
            # 缓存实时用量显示实际在用的缓存（backend.root_workspace = 缓存目录）。
            cache_usage_cb=lambda: self.backend.total_cache_size(),
        )
        # 「重置设置」后重新应用连线/网格样式（主题已由对话框即时应用）。
        dialog.reset_requested.connect(self._apply_view_settings)
        # 透明背景色变更 → 应用到所有 1:1 查看节点面板（刷新预览框背景）。
        dialog.alpha_bg_changed.connect(self._apply_alpha_bg_color)
        dialog.exec()

    def _alpha_bg_color(self) -> str:
        """当前设置的透明背景显示选项（存储值；1:1 查看节点预览框底纹）。

        绿幕/品红的存储值即 CSS 色值（settings_manager.ALPHA_BG_GREEN /
        ALPHA_BG_MAGENTA），直接透传；「棋盘格」（ALPHA_BG_CHECKER）为
        特殊值，由面板按棋盘格绘制（见 CheckerPreviewLabel）。
        """
        return self.settings.alpha_bg()

    def _apply_alpha_bg_color(self, _value: str | None = None) -> None:
        """把当前设置的透明背景色应用到所有节点的预览框（1:1 查看节点勾选后使用）。"""
        color = self._alpha_bg_color()
        for node in self.graph.all_nodes():
            if isinstance(node, StudioNode):
                node.panel.set_preview_bg_color(color)

    def _apply_view_settings(self):
        """把设置中的连线样式/背景网格应用到画布（启动与重置设置时调用）。"""
        apply_pipe_style(self.graph, self.settings.pipe_style())
        apply_grid_mode(self.graph, self.settings.grid_mode())

    def clone_selection(self, *_args):
        """克隆当前选中的节点（Ctrl+C/顶栏/右键菜单共用）：copy+paste 并同步参数
        绑定面板——NodeGraphQt 的 paste 走 add_node 创建，不触发 node_created，
        且序列化只写入模型属性（面板/self.params 仍是默认值），因此这里手动同步
        参数并重新绑定面板回调，使克隆节点功能完整。"""
        if self.worker.busy:
            self.statusBar().showMessage("节点运行中，暂不能克隆")
            return
        selected = [node for node in self.graph.selected_nodes() if isinstance(node, StudioNode)]
        if not selected:
            self.statusBar().showMessage("请先选择要克隆的节点")
            return
        self._clone_nodes(selected)

    def _clone_nodes(self, nodes) -> list:
        """克隆指定节点：copy+paste 并同步参数/绑定面板（clone_selection 与
        节点右键「克隆」共用）。"""
        if self.worker.busy:
            self.statusBar().showMessage("节点运行中，暂不能克隆")
            return []
        self.graph.copy_nodes(nodes)
        pasted = list(self.graph.paste_nodes(adjust_graph_style=False) or ())
        clones = self._finalize_pasted(pasted)
        if clones:
            self._selected_node = clones[-1]
            self._refresh_help()
        self._session_dirty = True
        self.statusBar().showMessage(f"已克隆 {len(clones)} 个节点")
        return clones

    # --- 撤销/重做（NodeGraphQt QUndoStack） ---

    def undo(self, *_args):
        if self.worker.busy:
            self.statusBar().showMessage("节点运行中，暂不能撤销")
            return
        # 撤销会移除/恢复节点：清空自动运行挂起队列，避免引用已删除的节点。
        self._auto_pending.clear()
        self._auto_timer.stop()
        self.graph.undo_stack().undo()
        self._session_dirty = True

    def redo(self, *_args):
        if self.worker.busy:
            self.statusBar().showMessage("节点运行中，暂不能重做")
            return
        self._auto_pending.clear()
        self._auto_timer.stop()
        self.graph.undo_stack().redo()
        self._session_dirty = True

    def _update_undo_redo_actions(self, *_args):
        try:
            stack = self.graph.undo_stack()
            self.undo_action.setEnabled(stack.canUndo())
            self.redo_action.setEnabled(stack.canRedo())
        except RuntimeError:
            # 窗口/撤销栈销毁过程中（C++ 侧对象已删除）忽略，避免退出时异常。
            pass

    def _on_undo_index_changed(self, *_args):
        """撤销/重做后把模型属性回读同步到 node.params 与参数面板。

        NodeGraphQt 的 PropertyChangedCmd 撤销/重做只更新模型数据（view.widgets
        仅覆盖 NodeGraphQt 原生属性控件，本项目参数面板是自定义 ParameterPanel，
        不在其中），node.params 与面板控件都不会恢复——表现为「撤销参数无效果」。
        这里监听撤销栈 index 变化并按 (count, index) 区分路径：

        - count 不变、index 变化：undo / redo / QUndoView 点击（setIndex）/
          endMacro —— 需要全量对齐模型→params→面板；
        - count 增加：普通 push（set_property），参数已在 _params_changed 同步，
          跳过（避免滑条拖拽逐 tick 全量刷新）；
        - count 归零：清空撤销栈，跳过。
        """
        try:
            stack = self.graph.undo_stack()
        except RuntimeError:
            # 窗口/撤销栈销毁过程中（C++ 侧对象已删除）忽略，避免退出时异常。
            return
        pos = (stack.count(), stack.index())
        prev = getattr(self, "_last_undo_pos", None)
        self._last_undo_pos = pos
        if prev is None or pos == prev or pos[0] != prev[0]:
            return
        self._sync_params_from_model()

    def _sync_params_from_model(self) -> None:
        """把各 StudioNode 模型属性回读为 params，刷新参数面板并标记下游脏。

        仅在实际变化的节点上更新（撤销/重做通常只影响一个节点）。面板
        set_values 触发的 changed→_params_changed 因值与模型一致不会向撤销栈
        压入新命令（set_property 值相同直接返回），同步过程不会污染撤销历史。
        """
        for node in self.graph.all_nodes():
            if not isinstance(node, StudioNode):
                continue
            params = {name: node.get_property(name) for name in node.params}
            # 模型值、node.params、面板控件三者一致才跳过：撤销/重做只改模型，
            # node.params 可能已由 _params_changed 同步而面板控件仍滞后（如手势
            # 结束的宏内路径），必须三处对齐。
            if params == node.params and params == node.panel.values():
                continue
            node.params = params
            node.panel.set_values(params)
            self._mark_dirty(node)
            if self.auto_mode:
                self._request_auto_run(node)
        self._session_dirty = True

    # --- 窗口可见性/激活变化 → 暂停预览动画与画布重绘（空闲 CPU 优化） ---

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (
            QtCore.QEvent.Type.WindowStateChange,
            QtCore.QEvent.Type.ActivationChange,
            QtCore.QEvent.Type.Hide,
            QtCore.QEvent.Type.Show,
        ):
            self._apply_visibility_pause()

    def _apply_visibility_pause(self) -> None:
        """根据窗口可见性/激活状态决定是否暂停预览播放与画布重绘。

        - 最小化/隐藏：暂停全部 GIF 预览播放，并冻结画布重绘（窗口不可见，
          冻结无视觉副作用，恢复时统一重绘）；
        - 可见但失焦（被其他窗口遮挡/后台运行）：仅暂停预览播放，不冻结画布
          （窗口仍可见，避免遮挡解除时出现陈旧画面）。

        预览播放是空闲 CPU 的主要来源（QMovie / 自定义 GIF 播放器的帧定时器
        持续解码 + 重绘，最小化/后台也不停），非前台暂停可显著降低空转占用。
        """
        try:
            minimized = bool(self.windowState() & QtCore.Qt.WindowState.WindowMinimized)
            visible = self.isVisible() and not minimized
            if not visible:
                paused, freeze = True, True
            else:
                paused, freeze = (not self.isActiveWindow()), False
            self._set_playback_paused(paused, freeze_view=freeze)
        except RuntimeError:
            # 窗口销毁过程中（C++ 侧对象已删除）忽略。
            pass

    def _set_playback_paused(self, paused: bool, *, freeze_view: bool = False) -> None:
        """暂停/恢复所有节点的预览动画播放；freeze_view 时同时冻结/解冻画布重绘。"""
        for node in self.graph.all_nodes():
            if not isinstance(node, StudioNode):
                continue
            try:
                node.panel.set_preview_playing(not paused)
            except RuntimeError:
                continue
        if freeze_view != self._view_frozen:
            viewer = self.graph.viewer()
            viewer.setUpdatesEnabled(not freeze_view)
            if not freeze_view:
                # 解冻后补一次重绘，确保冻结期间累积的脏区域一次性刷出。
                viewer.viewport().update()
            self._view_frozen = freeze_view

    # --- 空格键 = 切换自动模式 ---

    def eventFilter(self, obj, event):
        """全局空格键绑定：切换「自动」开关。焦点在数值/文本输入组件时放行给输入框
        （避免打断键入）；菜单/下拉等弹出层或模态对话框打开时同样放行。"""
        if event.type() == QtCore.QEvent.Type.ShortcutOverride:
            # 全局快捷键（右键菜单动作：Ctrl+C/X/V、Ctrl+A、D/F/L/H 等）在
            # 文本/数值输入组件聚焦时被拦截：接受 override 让按键落到输入框，
            # 而不是触发节点编辑操作（与空格键放行逻辑同一原则）。
            if QtWidgets.QApplication.activeModalWidget() is not None:
                return super().eventFilter(obj, event)
            if QtWidgets.QApplication.activePopupWidget() is not None:
                return super().eventFilter(obj, event)
            focus = QtWidgets.QApplication.focusWidget()
            if isinstance(
                focus,
                (QtWidgets.QAbstractSpinBox, QtWidgets.QLineEdit, QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit),
            ):
                event.accept()
                return True
        if event.type() == QtCore.QEvent.Type.KeyPress and event.key() == QtCore.Qt.Key.Key_Space:
            if QtWidgets.QApplication.activeModalWidget() is not None:
                return super().eventFilter(obj, event)
            if QtWidgets.QApplication.activePopupWidget() is not None:
                return super().eventFilter(obj, event)
            focus = QtWidgets.QApplication.focusWidget()
            if not isinstance(
                focus,
                (QtWidgets.QAbstractSpinBox, QtWidgets.QLineEdit, QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit),
            ):
                self.auto_action.toggle()
                return True
        return super().eventFilter(obj, event)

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

    def preview_export_path(self, node):
        # 固定缓存文件/目录名由节点类声明（CACHE_FILENAME），唯一源头在节点。
        return self.backend.for_node(node.id).workspace / type(node).CACHE_FILENAME

    def preview_path_for_node(self, node):
        if node.KIND == "crop":
            # 可视化裁剪：面板 overlay 显示「未应用本节点裁剪」的源图
            # （上游清单预览，不依赖本节点是否已运行），红框即本节点裁剪
            # 范围；裁剪结果由面板的结果缩略图按当前参数实时裁剪源图生成。
            source = self._crop_overlay_source(node)
            if source is not None:
                return source
        output = node.preview_output or node.output_data
        if isinstance(output, AnalysisResult):
            path = Path(output.path)
            return path if path.exists() else None
        if isinstance(output, MultiOutput):
            # 多输出节点（RGBA 通道分离）：预览取首个可显示通道（红通道）。
            for value in output.ports.values():
                if isinstance(value, SequenceArtifact) and value.frames:
                    return Path(value.frames[0])
            return None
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

    def _crop_overlay_source(self, node):
        """裁剪节点可视化 overlay 的源图：上游输出清单携带的预览（未应用本节点裁剪）。

        链式裁剪时上游也是裁剪节点，其输出清单的 preview 已是「被上游裁过」的图，
        与数据级链式预览语义一致（本节点的红框画在上游结果上）。
        """
        for input_port in node.input_ports():
            for output_port in input_port.connected_ports():
                upstream = output_port.node()
                data = upstream.preview_output or upstream.output_data
                if isinstance(data, MediaManifest) and data.preview:
                    return Path(data.preview)
        return None

    def export_gif(self, node):
        """导出缓存 GIF：弹保存框（默认 output.gif），把缓存里计算好的 preview.gif 复制到目标。"""
        if getattr(type(node), "EXPORT_KIND", None) != "gif":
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

    def export_node(self, node):
        """导出按钮统一出口：按节点类声明的 EXPORT_KIND 分发
        （gif 合成 → 复制缓存 GIF；格式化 PNG 输出 → 复制缓存 PNG 序列到用户目录；
        ico 合成 → 复制缓存 ICO）。"""
        export_kind = getattr(type(node), "EXPORT_KIND", None)
        if export_kind == "gif":
            self.export_gif(node)
        elif export_kind == "png":
            self.export_png(node)
        elif export_kind == "ico":
            self.export_ico(node)

    def export_ico(self, node):
        """导出缓存 ICO：弹保存框（默认 output.ico），把缓存里计算好的 preview.ico 复制到目标。"""
        if getattr(type(node), "EXPORT_KIND", None) != "ico":
            return
        if self.worker.busy:
            self.statusBar().showMessage("已有任务运行中")
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(None, "导出 ICO", "output.ico", "图标 (*.ico)")
        if not path:
            return
        preview = self.preview_export_path(node)
        if node.dirty or not preview.exists():
            QtWidgets.QMessageBox.information(self, "尚未生成缓存", "请先运行节点生成缓存 ICO，再点击导出。")
            return
        shutil.copy2(preview, path)
        self.statusBar().showMessage(f"已导出：{path}")

    def export_png(self, node):
        """导出缓存 PNG 序列：弹保存框（默认文件名 sequence_，即导出文件前缀），
        把缓存里计算好的 preview_frames/ 帧复制到用户选择的目录，命名为
        ``<前缀>0001.png``、``<前缀>0002.png``…（与 gif 合成节点同款交互）。"""
        if getattr(type(node), "EXPORT_KIND", None) != "png":
            return
        if self.worker.busy:
            self.statusBar().showMessage("已有任务运行中")
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            None, "导出 PNG 序列", f"{PNG_EXPORT_DEFAULT_PREFIX}.png", "PNG (*.png)"
        )
        if not path:
            return
        target = Path(path)
        prefix = target.name
        if prefix.lower().endswith(".png"):
            prefix = prefix[:-4]
        cache_dir = self.backend.for_node(node.id).workspace / type(node).CACHE_FILENAME
        frames = sorted(cache_dir.glob("*.png")) if cache_dir.is_dir() else []
        if node.dirty or not frames:
            QtWidgets.QMessageBox.information(self, "尚未生成缓存", "请先运行节点生成 PNG 序列缓存，再点击导出。")
            return
        out_dir = target.parent
        out_dir.mkdir(parents=True, exist_ok=True)
        written = []
        for index, source in enumerate(frames):
            dest = out_dir / f"{prefix}{index + 1:04d}.png"
            shutil.copy2(source, dest)
            written.append(dest)
        self.statusBar().showMessage(f"已导出 {len(written)} 个 PNG：{out_dir}")

    def delete_selection(self, *_args):
        if self.worker.busy: self.statusBar().showMessage("节点运行中，暂不能删除"); return
        pipes = list(self.graph.selected_pipes())
        for pipe in pipes:
            try: pipe.input_port.disconnect_from(pipe.output_port)
            except AttributeError:
                try: pipe.port_from.disconnect_from(pipe.port_to)
                except AttributeError: pass
        nodes = self.graph.selected_nodes()
        if nodes:
            self.delete_nodes(nodes)
            self._session_dirty = True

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

    # --- 方案保存/读取：通常保存（有路径静默覆盖）+ 另存为 ---

    def save_preset(self, *_args) -> bool:
        """保存方案：已有会话路径则静默覆盖保存，否则走另存为（弹保存框）。

        Returns:
            bool: 是否真正写入（另存为被取消时返回 False，供关闭提示判断）。
        """
        if self._session_path is not None:
            self._write_session(self._session_path)
            return True
        return self.save_preset_as()

    def save_preset_as(self, *_args) -> bool:
        """另存为：总是弹出保存框；返回是否真正写入。"""
        if self.worker.busy:
            self.statusBar().showMessage("节点运行中，暂不能保存")
            return False
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            None, "保存节点预设", str(self._session_path or ""), "节点方案 (*.json)"
        )
        if not path:
            return False
        self._write_session(Path(path))
        return True

    def _write_session(self, path: Path) -> None:
        """落盘当前方案并更新会话状态（路径 + 干净标记）。"""
        save_session_clean(self.graph, path)
        self._session_path = Path(path)
        self._session_dirty = False
        # 已保存 = 用户完成数据保全，隐藏不稳定警告。
        self._unstable_warning.hide()
        self.statusBar().showMessage(f"已保存：{path}")

    def load_preset(self, *_args):
        if self.worker.busy: self.statusBar().showMessage("节点运行中，暂不能读取预设"); return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(None, "读取节点预设", "", "节点方案 (*.json)")
        if not path: return
        data, report = self._read_session_compat(path)
        if data is None:
            return
        old_nodes = [node for node in self.graph.all_nodes() if isinstance(node, StudioNode)]
        self._release_previews(old_nodes)
        for node in old_nodes:
            self.backend.for_node(node.id).clear_cache()
            self.panels.pop(node.id, None)
        try:
            self.graph.deserialize_session(data, clear_session=True, clear_undo_stack=True)
        except Exception as exc:
            # 清洗已拦截「节点参数变更」类失败（NodePropertyError）；这里兜底
            # 其它意外（损坏 JSON 结构等）。load_session 的 clear_session 已在
            # 反序列化前执行，画布可能已被清空——提示用户不要覆盖原文件。
            logger.exception("读取方案失败: %s", path)
            QtWidgets.QMessageBox.critical(
                self,
                "无法读取方案",
                f"读取 {path} 失败：{exc}\n\n画布可能已被清空，请勿保存覆盖原文件。",
            )
            return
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
        self._session_path = Path(path)
        self._session_dirty = False
        self._show_load_report(report, f"已读取：{path}")

    def _read_session_compat(self, path: str) -> tuple[dict | None, SessionLoadReport | None]:
        """读取方案 JSON 并按当前节点定义做旧存档兼容清洗。

        返回 ``(清洗后的数据, 调整报告)``；文件读取失败返回 ``(None, None)``
        （已弹出错误框）。清洗只改内存中的数据，不改写磁盘上的存档文件。
        """
        try:
            with open(path, "r", encoding="utf-8") as file_in:
                data = json.load(file_in)
        except (OSError, ValueError) as exc:
            QtWidgets.QMessageBox.critical(self, "无法读取方案", f"无法读取文件：{exc}")
            return None, None
        report = sanitize_session_data(data, self.graph.node_factory)
        return data, report

    def _show_load_report(self, report: SessionLoadReport, ok_message: str) -> None:
        """旧存档兼容读取后向用户提示被丢弃/回退/跳过的内容。

        无调整时仅显示成功状态栏消息；有调整时状态栏提示 + 弹窗明细
        （丢弃参数 = 存档数据与当前节点定义不符，用户应知道发生了什么）。
        """
        if not report.has_adjustments():
            self.statusBar().showMessage(ok_message)
            return
        lines: list[str] = []
        if report.unknown_types:
            titles = "、".join(title for _type_, title in report.unknown_types[:5])
            more = "…" if len(report.unknown_types) > 5 else ""
            lines.append(
                f"跳过 {len(report.unknown_types)} 个当前不存在的节点类型：{titles}{more}（相关连线一并忽略）"
            )
        if report.dropped_params:
            for title, type_, keys in report.dropped_params[:8]:
                lines.append(f"「{title}」({type_})：丢弃过时参数 {', '.join(keys)}")
            if len(report.dropped_params) > 8:
                lines.append(f"…另有 {len(report.dropped_params) - 8} 个节点丢弃了过时参数")
        if report.reset_choices:
            for title, param, old in report.reset_choices[:8]:
                lines.append(f"「{title}」参数「{param}」取值 {old!r} 已不存在，恢复为默认值")
            if len(report.reset_choices) > 8:
                lines.append(f"…另有 {len(report.reset_choices) - 8} 个参数恢复默认值")
        self.statusBar().showMessage("方案已读取，部分旧参数不兼容（详见提示）")
        QtWidgets.QMessageBox.warning(self, "旧存档兼容", "\n".join(lines))

    def clear_cache(self, *_args):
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
        # 关闭前保存提示：有未保存更改时询问 保存/不保存/取消。
        if self._session_dirty:
            ret = QtWidgets.QMessageBox.question(
                self,
                "未保存的更改",
                "当前方案有未保存的更改，要保存后再关闭吗？",
                QtWidgets.QMessageBox.StandardButton.Save
                | QtWidgets.QMessageBox.StandardButton.Discard
                | QtWidgets.QMessageBox.StandardButton.Cancel,
                QtWidgets.QMessageBox.StandardButton.Save,
            )
            if ret == QtWidgets.QMessageBox.StandardButton.Save:
                if not self.save_preset():
                    event.ignore()  # 另存为被取消：中止关闭
                    return
            elif ret == QtWidgets.QMessageBox.StandardButton.Cancel:
                event.ignore()
                return
            # Discard：继续关闭，不保存。
        session_path = self._session_path
        # 若方案文件恰好落在缓存工作目录内，清理前先暂挪到系统临时目录、
        # 清理后还原——避免 clear_workspace 把用户刚保存的方案当缓存删掉。
        relocated: Path | None = None
        try:
            if session_path is not None and session_path.exists():
                resolved = session_path.resolve()
                if resolved.parent == self.backend.workspace.resolve():
                    fd, tmp_name = tempfile.mkstemp(prefix="agif_preset_", suffix=".json")
                    os.close(fd)
                    relocated = Path(tmp_name)
                    relocated.write_bytes(resolved.read_bytes())
        except OSError:
            relocated = None
        try:
            self.worker.shutdown()
            self._release_previews(self.graph.all_nodes())
            self.backend.clear_workspace()
        finally:
            if relocated is not None and session_path is not None:
                try:
                    session_path.parent.mkdir(parents=True, exist_ok=True)
                    session_path.write_bytes(relocated.read_bytes())
                except OSError:
                    pass
                finally:
                    try:
                        relocated.unlink(missing_ok=True)
                    except OSError:
                        pass
        # 断开撤销栈的 indexChanged，避免销毁顺序不定时槽访问已删除的 QAction。
        try:
            self.graph.undo_stack().indexChanged.disconnect(self._update_undo_redo_actions)
        except (RuntimeError, TypeError):
            pass
        super().closeEvent(event)


def apply_theme(app, settings: SettingsManager | None = None):
    """应用全局主题：Fusion 样式 + 设置中保存的颜色方案（默认深色）。

    主题由设置管理器提供（浅色/深色/跟随系统）；未传入设置管理器时
    按软件根目录 settings.ini 读取（不存在时用默认「深色」）。
    """
    app.setStyle("Fusion")
    settings = settings if settings is not None else SettingsManager()
    apply_color_scheme(app, settings.theme())
