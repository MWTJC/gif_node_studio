"""MainWindow 节点创建/绑定/选择/参数回调 mixin。"""

from __future__ import annotations

import random

from NodeGraphQt import BackdropNode

from ..nodes.backdrop import BACKDROP_DEFINITION, EditableBackdropNode
from ..nodes.node_base import StudioNode
from ..nodes.registry import node_class_by_kind


class MainWindowNodeMixin:
    """节点创建/绑定/回调（MainWindow 的一部分）。"""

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
