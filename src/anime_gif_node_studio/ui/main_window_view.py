"""MainWindow 视图操作/样式/克隆/撤销重做/事件 mixin。"""

from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from ..nodes.node_base import StudioNode
from .settings_manager import SettingsDialog, apply_grid_mode, apply_pipe_style


class MainWindowViewMixin:
    """视图/样式/撤销重做（MainWindow 的一部分）。"""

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
