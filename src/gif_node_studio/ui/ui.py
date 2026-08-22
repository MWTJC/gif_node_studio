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

import os
import tempfile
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
        # 保存的连线样式/背景网格（颜色主题固定为深色，见 ADR-0100）；测试可
        # 注入临时路径的管理器。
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
        # 方案会话状态：当前保存路径（None = 尚未保存）与干净标记。
        # 干净标记以撤销栈为唯一事实源（ADR-0085）：_clean_undo_pos 记录
        # 保存/读取时的 (count, index)；None = 从未保存（画布有节点即脏）。
        # 是否脏由 _session_dirty 只读属性派生（画布无节点恒为干净），
        # 代码内不再散落赋值。
        self._session_path: Path | None = None
        self._clean_undo_pos: tuple[int, int] | None = None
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
        # 注：不再连接 property_changed 标记方案未保存——一切状态变更
        # （含节点改名/背景框缩放）都经 QUndoStack 入栈，方案 dirty 由
        # 撤销栈 (count, index) 派生（ADR-0085）。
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

    # --- C++ 虚函数覆盖必须在类体直接定义（ADR-0085 修复，勿移回 mixin） ---
    # PySide6/shiboken 的 C3 线性化把 Qt 类（QMainWindow/QWidget/QObject）排在
    # 所有 mixin 之前：定义在 mixin 里的 closeEvent/changeEvent/eventFilter 会被
    # C++ method_descriptor 遮蔽（ADR-0082 拆分后关闭保存提示、空闲暂停、空格键
    # 切换全部静默失效），且 mixin 内的 super() 因 Qt 类不在其后而抛
    # AttributeError。这三个虚函数覆盖只能写在类体里（类体定义先于 MRO 命中，
    # super() 也正常解析到 QWidget 原实现）。

    def closeEvent(self, event):
        """关闭前保存提示（ADR-0064/ADR-0085）+ 缓存清理与撤销栈断开。"""
        # 关闭前保存提示：有未保存更改时询问 保存/不保存/取消
        # （取消或另存为被取消则中止关闭）。
        if self._session_dirty and not self._confirm_unsaved_changes("关闭"):
            event.ignore()
            return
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

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (
            QtCore.QEvent.Type.WindowStateChange,
            QtCore.QEvent.Type.ActivationChange,
            QtCore.QEvent.Type.Hide,
            QtCore.QEvent.Type.Show,
        ):
            self._apply_visibility_pause()

    def event(self, event):
        # 窗口跨屏拖动（显示器放大倍率变化）→ 防抖后按当前 DPR 重建 1:1 预览。
        # QEvent.ScreenChangeInternal 是发送给顶层窗口的 Change 事件，但
        # QWidget::event 对它只更新 winId、不会转发 changeEvent，必须在此拦截。
        if event.type() == QtCore.QEvent.Type.ScreenChangeInternal:
            self._on_screen_dpr_changed()
        return super().event(event)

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

    @property
    def _session_dirty(self) -> bool:
        """方案是否有未保存更改（只读，以撤销栈为唯一事实源派生，ADR-0085）。

        状态机：
        - 画布上没有节点 → clean（无内容可保存，不提示保存）；
        - 画布有节点但从未保存（``_clean_undo_pos is None``）→ dirty；
        - 画布有节点且撤销栈 ``(count, index)`` 与保存/读取时一致 → clean；
        - 其余 → dirty（任一状态变更都会入撤销栈：节点增删/拖拽/连线/参数/
          改名/背景框缩放/克隆，以及撤销、重做移动 index、清空撤销历史）。

        注意：比较的是 ``(count, index)`` 整体——保存后即使撤销回保存时的
        index，count 也已变化（列表里多了新命令），仍算 dirty；只有撤销栈
        完全回到保存时形态才恢复干净。
        """
        if not self.graph.all_nodes():
            return False
        if self._clean_undo_pos is None:
            return True
        try:
            stack = self.graph.undo_stack()
            return (stack.count(), stack.index()) != self._clean_undo_pos
        except RuntimeError:
            # 窗口/撤销栈销毁过程中（C++ 侧对象已删除）保守视为未保存。
            return True
