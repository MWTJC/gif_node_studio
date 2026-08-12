from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from NodeGraphQt import NodeGraph, BackdropNode
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtWidgets import QMenuBar, QSpacerItem
import qtawesome as qta
from .backend import MediaBackend
from .domain import AnalysisResult, MediaKind, MediaManifest, MultiOutput, SequenceArtifact
from .logging_setup import add_faulthandler_observer, heartbeat, setup_logging
from .media_info import describe_output, display_metadata, format_bytes
from .node_base import NodeDefinition, ParameterPanel, PortType, SliderSpinBox, StudioNode
from .nodes import NODE_CLASSES, NodeCategory, node_class_by_kind, node_definitions, node_help_by_kind
from .settings_manager import (
    SettingsDialog,
    SettingsManager,
    apply_color_scheme,
    apply_grid_mode,
    apply_pipe_style,
)
from .async_worker import AsyncExecutionWorker, TimedResult

# 导出型终端节点（gif 合成 / 格式化 PNG 输出）：导出按钮按节点类上声明的
# EXPORT_KIND 分派（nodes.GifExportNode.EXPORT_KIND == "gif" 等），
# 固定缓存文件/目录名按节点类的 CACHE_FILENAME 取——不再平行维护 kind
# 字符串集合与文件名常量（曾因两处同步遗漏导致导出分派与缓存路径漂移）。

# PNG 序列导出默认文件名前缀（导出时弹保存框的默认文件名）。
PNG_EXPORT_DEFAULT_PREFIX = "sequence_"

# 背景框（NodeGraphQt BackdropNode）：不是 StudioNode，不进 NODE_CLASSES/执行链，
# 仅作为画布分组框存在。创建时若已有选中节点则自动覆盖其范围；双击任意位置可重命名。
BACKDROP_TYPE = f"{BackdropNode.__identifier__}.{BackdropNode.__name__}"
BACKDROP_DEFINITION = NodeDefinition(
    kind="backdrop",
    title="背景框",
    category=NodeCategory.BACKDROP,
)
BACKDROP_HELP = (
    "在画布上放置一个可缩放、可命名的背景框（分组框），用于把若干节点框在一起便于阅读。"
    "创建时若已有节点处于选中状态，背景框尺寸自动覆盖选中节点范围；"
    "双击背景框可重命名标题；右下角拖拽手柄可调整大小，双击该手柄自动贴合内部节点。"
)


# ---------------------------------------------------------------------------
# 节点方案存档：剥离纯 UI 字段
# ---------------------------------------------------------------------------
# NodeGraphQt 的 save_session 会写入每个节点的 color/border_color/text_color/
# width/height——这些只影响画布外观（节点颜色、文字颜色、节点尺寸），与项目
# 功能（节点类型、参数、连线、位置）无关，还会随主题/布局变化产生无意义 diff。
# 保存时统一剥离；加载时 NodeGraphQt._deserialize 对缺失属性使用模型默认值
# （节点尺寸由内容重新计算），因此旧存档（含这些字段）与新存档都可正常读取。
SESSION_UI_ONLY_KEYS = ("color", "border_color", "text_color", "width", "height")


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
        self.node_context_command_names = []
        self.graph = NodeGraph()
        # 应用启动时恢复上次保存的连线样式/背景网格（设置界面不可见，
        # 由工具栏切换后自动保存；默认：曲线连线 + 网格线背景）。
        apply_pipe_style(self.graph, self.settings.pipe_style())
        apply_grid_mode(self.graph, self.settings.grid_mode())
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
        self._hovered_button: LibraryButton | None = None
        self._selected_node: StudioNode | None = None
        self._build_node_library()
        self._build_toolbar()
        self._build_context_menus()
        self.graph.node_created.connect(self._on_node_created)
        self.graph.node_selected.connect(self._on_selected)
        self.graph.node_selection_changed.connect(self._on_selection_changed)
        self.graph.node_double_clicked.connect(self._on_node_double_clicked)
        self.graph.nodes_deleted.connect(self._on_nodes_deleted)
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
        self.save_json_action.setShortcut(QtGui.QKeySequence.StandardKey.Save)  # Ctrl+S
        self.read_json_action = toolbar.addAction("读取", self.load_preset)
        self.read_json_action.setIcon(qta.icon('msc.folder-opened'))
        # 撤销/重做（NodeGraphQt 内置 QUndoStack）：常规快捷键 Ctrl+Z / Ctrl+Shift+Z，
        # 可用状态随撤销栈 index 变化更新。
        self.undo_action = toolbar.addAction("撤销", self.undo)
        self.undo_action.setIcon(qta.icon('mdi.undo'))
        self.undo_action.setShortcut(QtGui.QKeySequence.StandardKey.Undo)
        self.redo_action = toolbar.addAction("重做", self.redo)
        self.redo_action.setIcon(qta.icon('mdi.redo'))
        # Windows 常规重做快捷键为 Ctrl+Y（StandardKey.Redo），另附 Ctrl+Shift+Z。
        self.redo_action.setShortcuts([
            QtGui.QKeySequence.StandardKey.Redo,
            QtGui.QKeySequence("Ctrl+Shift+Z"),
        ])
        undo_stack = self.graph.undo_stack()
        undo_stack.indexChanged.connect(self._update_undo_redo_actions)
        self._update_undo_redo_actions()
        self.del_node_action = toolbar.addAction("删除", self.delete_selection)
        self.del_node_action.setIcon(qta.icon('ri.chat-delete-fill'))
        self.clc_cache_action = toolbar.addAction("清缓存", self.clear_cache)
        self.clc_cache_action.setIcon(qta.icon('mdi.delete-empty-outline'))
        toolbar.addSeparator()
        # 设置：打开设置对话框（颜色主题下拉、关于信息、重置设置）。
        self.settings_action = toolbar.addAction("设置", self.open_settings)
        self.settings_action.setIcon(qta.icon('mdi.cog-outline'))
        toolbar.addSeparator()
        # 克隆当前选中节点（copy+paste 并重新绑定，见 clone_selection）。
        self.clone_action = toolbar.addAction("克隆", self.clone_selection)
        self.clone_action.setIcon(qta.icon('mdi.content-copy'))
        toolbar.addSeparator()
        # 视图操作：全选 / 适配选中 / 重置缩放 / 连线样式循环 / 背景网格循环 / 下游布局。
        self.select_all_action = toolbar.addAction("全选", self.select_all_nodes)
        self.select_all_action.setIcon(qta.icon('mdi.select-all'))
        self.fit_to_selection_action = toolbar.addAction("适配选中", self.fit_to_selection)
        self.fit_to_selection_action.setIcon(qta.icon('mdi.arrow-expand-all'))
        self.reset_zoom_action = toolbar.addAction("重置缩放", self.reset_zoom)
        self.reset_zoom_action.setIcon(qta.icon('mdi.magnify'))
        self.pipe_toggle_action = toolbar.addAction("连线样式", self.toggle_pipe_style)
        self.pipe_toggle_action.setIcon(qta.icon('mdi.vector-polyline'))
        self.bg_toggle_action = toolbar.addAction("背景网格", self.toggle_grid_mode)
        self.bg_toggle_action.setIcon(qta.icon('mdi.grid'))
        self.layout_down_action = toolbar.addAction("下游布局", self.layout_graph_down)
        self.layout_down_action.setIcon(qta.icon('mdi.arrow-down-bold'))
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
        # push_undo=False：创建后居中定位不应产生撤销记录，否则第一次撤销只会
        # 把节点移回原位而不是删除刚创建的节点。
        node.set_property(
            "pos",
            [center.x() - bounds.width() / 2, center.y() - bounds.height() / 2],
            push_undo=False,
        )
        # 创建节点后无需点击节点即可在右侧面板查看其说明。
        self._selected_node = node
        self._refresh_help()
        return node

    def create_backdrop(self):
        """创建背景框（NodeGraphQt BackdropNode，分组框，不参与执行链）。

        - 若当前有节点处于选中状态：新背景框尺寸覆盖选中节点的范围（含 40px 边距）；
        - 否则：在画布中央创建默认尺寸背景框。
        尺寸/位置以 push_undo=False 写入，视为“创建”的一部分——第一次撤销即删除
        背景框（与 create_node 对 pos 的处理一致，避免撤销只把框移回原位）。
        """
        if self.worker.busy:
            self.statusBar().showMessage("节点运行中，暂不能创建背景框")
            return
        selected = [n for n in self.graph.selected_nodes() if not isinstance(n, BackdropNode)]
        node = self.graph.create_node(BACKDROP_TYPE, name=BACKDROP_DEFINITION.title)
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
        message = f"已创建背景框（覆盖 {len(selected)} 个选中节点）" if selected else "已创建背景框"
        self.statusBar().showMessage(message)
        return node

    def _on_node_double_clicked(self, node):
        """双击背景框 → 弹框重命名标题；普通节点标题双击仍走 NodeGraphQt 内建的内联编辑。"""
        if not isinstance(node, BackdropNode):
            return
        new_name, ok = QtWidgets.QInputDialog.getText(
            self, "重命名背景框", "名称：", text=node.name()
        )
        if ok:
            self.rename_backdrop(node, new_name)

    def rename_backdrop(self, node: BackdropNode, new_name: str) -> bool:
        """把背景框重命名为 new_name；空名或名称未变更时返回 False。"""
        name = (new_name or "").strip()
        if not name:
            self.statusBar().showMessage("背景框名称不能为空")
            return False
        if name == node.name():
            return False
        # set_name → set_property('name')：name 是标准属性，库不会触发 view 重绘，
        # 手动 update() 让标题栏立即显示新名称（backdrop 的 draw_node() 是空操作）。
        node.set_name(name)
        node.view.update()
        self.statusBar().showMessage(f"背景框已重命名：{name}")
        return True

    def _on_node_created(self, node):
        self._bind_node(node)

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

    # --- 顶栏视图/编辑操作（复用 hotkey_functions 的 graph 级功能函数） ---

    def select_all_nodes(self):
        from .hotkeys.hotkey_functions import select_all_nodes as _fn
        _fn(self.graph)

    def fit_to_selection(self):
        from .hotkeys.hotkey_functions import fit_to_selection as _fn
        _fn(self.graph)

    def reset_zoom(self):
        from .hotkeys.hotkey_functions import reset_zoom as _fn
        _fn(self.graph)

    def layout_graph_down(self):
        from .hotkeys.hotkey_functions import layout_graph_down as _fn
        _fn(self.graph)

    def toggle_pipe_style(self):
        """循环切换连线样式：折线(angle) → 直线(straight) → 曲线(curved)；切换后保存到设置。"""
        from NodeGraphQt.constants import PipeLayoutEnum
        from .hotkeys.hotkey_functions import angle_pipe, curved_pipe, straight_pipe

        values = [PipeLayoutEnum.ANGLE.value, PipeLayoutEnum.STRAIGHT.value, PipeLayoutEnum.CURVED.value]
        labels = {values[0]: "折线", values[1]: "直线", values[2]: "曲线"}
        funcs = [angle_pipe, straight_pipe, curved_pipe]
        current = self.graph.pipe_style()
        index = values.index(current) if current in values else -1
        next_index = (index + 1) % len(values)
        funcs[next_index](self.graph)
        # 设置界面不可见：连线样式由工具栏切换后自动保存（下次启动恢复）。
        self.settings.set_pipe_style(values[next_index])
        self.statusBar().showMessage(f"连线样式：{labels[values[next_index]]}")

    def toggle_grid_mode(self):
        """循环切换背景网格：无 → 圆点 → 网格线；切换后保存到设置。"""
        from NodeGraphQt.constants import ViewerEnum
        from .hotkeys.hotkey_functions import bg_grid_dots, bg_grid_lines, bg_grid_none

        values = [
            ViewerEnum.GRID_DISPLAY_NONE.value,
            ViewerEnum.GRID_DISPLAY_DOTS.value,
            ViewerEnum.GRID_DISPLAY_LINES.value,
        ]
        labels = {values[0]: "无", values[1]: "圆点", values[2]: "网格线"}
        funcs = [bg_grid_none, bg_grid_dots, bg_grid_lines]
        current = self.graph.scene().grid_mode
        index = values.index(current) if current in values else -1
        next_index = (index + 1) % len(values)
        funcs[next_index](self.graph)
        # 设置界面不可见：背景网格由工具栏切换后自动保存（下次启动恢复）。
        self.settings.set_grid_mode(values[next_index])
        self.statusBar().showMessage(f"背景网格：{labels[values[next_index]]}")

    def open_settings(self):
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

    def clone_selection(self):
        """克隆当前选中的节点（copy+paste）：NodeGraphQt 的 paste 走 add_node 创建，
        不触发 node_created，且序列化只写入模型属性（面板/self.params 仍是默认值），
        因此这里手动同步参数并重新绑定面板回调，使克隆节点功能完整。"""
        if self.worker.busy:
            self.statusBar().showMessage("节点运行中，暂不能克隆")
            return
        selected = [node for node in self.graph.selected_nodes() if isinstance(node, StudioNode)]
        if not selected:
            self.statusBar().showMessage("请先选择要克隆的节点")
            return
        self.graph.copy_nodes(selected)
        pasted = list(self.graph.paste_nodes(adjust_graph_style=False) or ())
        clones = [node for node in pasted if isinstance(node, StudioNode)]
        for node in clones:
            # 与 load_preset 相同的参数同步：模型属性 → self.params → 面板。
            node.params = {name: node.get_property(name) for name in node.params}
            node.panel.set_values(node.params)
            self._bind_node(node)
            node.set_status("dirty")
        if clones:
            self._selected_node = clones[-1]
            self._refresh_help()
        self.statusBar().showMessage(f"已克隆 {len(clones)} 个节点")

    # --- 撤销/重做（NodeGraphQt QUndoStack） ---

    def undo(self):
        if self.worker.busy:
            self.statusBar().showMessage("节点运行中，暂不能撤销")
            return
        # 撤销会移除/恢复节点：清空自动运行挂起队列，避免引用已删除的节点。
        self._auto_pending.clear()
        self._auto_timer.stop()
        self.graph.undo_stack().undo()

    def redo(self):
        if self.worker.busy:
            self.statusBar().showMessage("节点运行中，暂不能重做")
            return
        self._auto_pending.clear()
        self._auto_timer.stop()
        self.graph.undo_stack().redo()

    def _update_undo_redo_actions(self, *_args):
        try:
            stack = self.graph.undo_stack()
            self.undo_action.setEnabled(stack.canUndo())
            self.redo_action.setEnabled(stack.canRedo())
        except RuntimeError:
            # 窗口/撤销栈销毁过程中（C++ 侧对象已删除）忽略，避免退出时异常。
            pass

    # --- 空格键 = 切换自动模式 ---

    def eventFilter(self, obj, event):
        """全局空格键绑定：切换「自动」开关。焦点在数值/文本输入组件时放行给输入框
        （避免打断键入）；菜单/下拉等弹出层或模态对话框打开时同样放行。"""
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
          拖动滑条会混入上一轮的帧（见 test_scrub_and_progress）。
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
        （gif 合成 → 复制缓存 GIF；格式化 PNG 输出 → 复制缓存 PNG 序列到用户目录）。"""
        export_kind = getattr(type(node), "EXPORT_KIND", None)
        if export_kind == "gif":
            self.export_gif(node)
        elif export_kind == "png":
            self.export_png(node)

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
        if path:
            save_session_clean(self.graph, path)
            # 已保存 = 用户完成数据保全，隐藏不稳定警告。
            self._unstable_warning.hide()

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
