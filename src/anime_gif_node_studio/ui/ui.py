"""主窗口：MainWindow 组合类。

2026-08 代码整理（见关键 ADR-0082）按职责拆分：

- ``session.py`` —— 节点方案存档保存/旧存档兼容清洗（纯函数）；
- ``widgets.py`` —— 节点说明面板/节点库按钮/底部状态栏；
- ``theme.py`` —— 全局主题应用（apply_theme）；
- ``main_window_menus.py`` / ``main_window_node.py`` / ``main_window_view.py`` /
  ``main_window_execution.py`` / ``main_window_preview.py`` /
  ``main_window_session.py`` —— MainWindow 六个职责 mixin。

本文件只保留主类声明与 ``__init__``（实例状态 + mixin 汇总 + 信号接线）。
"""

from __future__ import annotations

from pathlib import Path

from loguru import logger
from NodeGraphQt import NodeGraph
from PySide6 import QtCore, QtWidgets
import qtawesome as qta

from ..core.logging_setup import add_faulthandler_observer, heartbeat, setup_logging
from ..media.backend import MediaBackend
from ..nodes.backdrop import EditableBackdropNode
from ..nodes.node_base import StudioNode
from ..nodes.registry import NODE_CLASSES
from ..runner.async_worker import AsyncExecutionWorker
from .main_window_execution import MainWindowExecutionMixin
from .main_window_menus import MainWindowMenusMixin
from .main_window_node import MainWindowNodeMixin
from .main_window_preview import MainWindowPreviewMixin
from .main_window_session import MainWindowSessionMixin
from .main_window_view import MainWindowViewMixin
from .settings_manager import SettingsManager, apply_grid_mode, apply_pipe_style
from .widgets import HelpWidget, LibraryButton, StatusBar


class MainWindow(
    QtWidgets.QMainWindow,
    MainWindowMenusMixin,
    MainWindowNodeMixin,
    MainWindowViewMixin,
    MainWindowExecutionMixin,
    MainWindowPreviewMixin,
    MainWindowSessionMixin,
):
    # 自动模式全局执行限频：每秒最多 3 次（防止拖动参数时频繁重算）。
    AUTO_MIN_INTERVAL = 1.0 / 3.0

    # faulthandler 检测到疑似卡死（主线程心跳过期）时发出；观察者在
    # faulthandler 定时器线程调用 emit → 自动排队到 GUI 线程执行槽。
    unstable_detected = QtCore.Signal(str)

    def __init__(self, workspace=None, settings: SettingsManager | None = None):
        super().__init__()
        # 设置管理器（QSettings，用户数据目录 settings.ini）：应用启动时恢复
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
        # 日志初始化（进程内幂等）：节点执行日志写入用户数据目录 logs/app.log。
        setup_logging()
        self.setWindowTitle("GIF Node Studio")
        self.setWindowIcon(qta.icon('mdi.animation', color='grey'))
        # 临时缓存目录：默认用户数据目录下 cache/（打包后为 LOCALAPPDATA），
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
