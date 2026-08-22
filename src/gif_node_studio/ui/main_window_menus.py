"""MainWindow 菜单/工具栏/节点库/右键菜单构建 mixin。"""

from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets
import qtawesome as qta

from ..core.paths import node_presets_dir
from .actions import ACTIONS, GRAPH_MENU, MENUBAR, NODE_MENU, PRESETS_SUBMENU, SEP, TOOLBAR
from ..nodes.backdrop import BACKDROP_DEFINITION, BACKDROP_HELP
from ..nodes.definitions import NodeCategory
from ..nodes.node_base import StudioNode
from ..nodes.registry import node_definitions, node_help_by_kind
from .widgets import LibraryButton


class MainWindowMenusMixin:
    """菜单/工具栏/节点库/右键菜单构建（MainWindow 的一部分）。"""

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
        """按布局表填充 QMenu：动作键 / 子菜单 / 分隔线 / 动态预设子菜单。"""
        for item in items:
            if item is SEP:
                qmenu.addSeparator()
                continue
            if item is PRESETS_SUBMENU:
                self._build_presets_submenu(qmenu)
                continue
            if isinstance(item, tuple):
                sub_label, sub_items = item
                self._populate_menu(qmenu.addMenu(sub_label), sub_items)
                continue
            action = self._action_for_key(item)
            if action is not None:
                qmenu.addAction(action)

    # --- 「导入预设」动态子菜单（用户需求，见 ADR-0094） ---
    # 菜单栏「文件」下的快捷入口：列出 node_presets 目录中的全部 *.json
    # 项目预设，点击逐个**增量导入**（合并进当前画布，不清空现有节点——
    # 与「导入方案…」相同语义，但路径直接来自预设文件夹，不弹文件框）。
    # 内容在每次打开菜单时刷新（aboutToShow）：预设文件增删后无需重启。

    def _build_presets_submenu(self, parent_qmenu) -> None:
        sub = parent_qmenu.addMenu("导入预设")
        sub.menuAction().setIcon(qta.icon("mdi.folder-multiple-image"))
        sub.aboutToShow.connect(lambda: self._refresh_presets_submenu(sub))
        self._refresh_presets_submenu(sub)

    def _refresh_presets_submenu(self, sub) -> None:
        """重列 node_presets 目录中的预设文件；目录缺失/为空时给出引导项。"""
        sub.clear()
        directory = node_presets_dir()
        presets = sorted(directory.glob("*.json")) if directory.is_dir() else []
        for path in presets:
            action = sub.addAction(path.stem)
            # triggered 会带 checked 参数：用 lambda 吞掉（同节点库按钮模式）。
            action.triggered.connect(lambda _checked=False, p=str(path): self.import_preset_file(p))
        if not presets:
            empty = sub.addAction("（预设文件夹为空：node_presets/）")
            empty.setEnabled(False)
            sub.addSeparator()
        open_action = self._action_for_key("file.preset.open_folder")
        if open_action is not None:
            sub.addAction(open_action)

    # --- 右键菜单命令实现（节点级，func(graph, node)） ---



    def _resolve_handler(self, adef):
        """把 ActionDef.handler 解析为可调用对象（str = MainWindow 方法名）。"""
        if callable(adef.handler):
            return adef.handler
        return getattr(self, adef.handler)

    @staticmethod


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
