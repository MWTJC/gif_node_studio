"""画布视图子类：在建线之前拦截非法端口连接（ADR-0161）；接收节点库拖放（ADR-0176）。

NodeGraphQt 官方扩展点：``NodeGraph(undo_stack=..., viewer=...)``。
拖拽路径有两道钩子：

- 悬停（``sceneMouseMoveEvent``）每帧调 ``_validate_accept_connection``：返回
  False 时指针色变紫（库内置 ``[150, 60, 255]``），此处不发提示（会刷屏）；
- 松手（``apply_live_connection``）在本类提前判定：拒绝时恢复被摘下的旧线
  （如有）并收起 live pipe，不走父类的 ``connection_changed`` 分支 → 不建新线、
  不断旧线、不入撤销栈；同时发出 ``connection_rejected(原因)`` 供状态栏提示。

规则本身来自 ``connection_rules.connection_type_mismatch``（与存档清洗、
执行计划校验共用同一事实源）。

节点库拖放（ADR-0176）：库的 ``dragEnterEvent``/``dragMoveEvent`` 只认
``nodegraphqt/nodes``、``text/plain``、``text/uri-list``，自定义 MIME 会被忽略，
故在此覆盖三件——只认 ``widgets.NODE_KIND_MIME``（负载 = 节点 kind），其它格式
回落 ``super()`` 保留库原行为；``dropEvent`` 把落点换算为场景坐标后发
``node_dropped(kind, scene_pos)``，本类不建节点（与应用层 ``connection_rejected``
同款：视图只报事件，创建漏斗在 ``MainWindow``）。

外部文件拖放（ADR-0205）：资源管理器拖来的本地文件（``text/uri-list``）落在
输入节点（视频/图片序列/GIF/ICO 输入）标题栏等画布可见区域时接受并发出
``files_dropped(paths, scene_pos)``（应用层按节点类型识别/校验路径）；落在其它
节点或空白画布回落 ``super()``（库的节点/文本拖放通道）。节点面板（独立
顶层窗口）内的落点由 MainWindow 全局事件过滤器处理（面板层），不在本类。

方案 JSON 拖放（ADR-0208）：本地文件里是单个 ``*.json`` 时**不再**回落 ``super()``
——库的 ``import_session`` 旁路不经存档兼容清洗与 ``_bind_node`` 面板绑定（丢进来
节点能画出来但面板没绑、方案名/撤销栈基线都不对）。改为在看板任务发
``solution_dropped(path)``，由 MainWindow 走与「读取方案」同一条 ``load_preset_file``。
一次多个 JSON 或 JSON 混其它文件 → 发 ``solution_drop_rejected(原因)``。
"""

from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets
from NodeGraphQt.constants import PortTypeEnum
from NodeGraphQt.qgraphics.port import PortItem
from NodeGraphQt.widgets.viewer import NodeViewer

from ..nodes.registry import definition_by_type_identifier
from ..core.file_drop import is_file_drop_target, resolve_solution_drop
from .connection_rules import connection_type_mismatch
from .widgets import NODE_KIND_MIME


def _rejection_message(from_port, to_port) -> str | None:
    """按「输出 → 输入」方向取两侧节点定义判定类型；同侧端口对返回 None（交给库处理）。"""
    if from_port.port_type == PortTypeEnum.OUT.value and to_port.port_type == PortTypeEnum.IN.value:
        out_port, in_port = from_port, to_port
    elif to_port.port_type == PortTypeEnum.OUT.value and from_port.port_type == PortTypeEnum.IN.value:
        out_port, in_port = to_port, from_port
    else:
        return None
    source_node = out_port.node
    target_node = in_port.node
    return connection_type_mismatch(
        definition_by_type_identifier(source_node.type_),
        source_node.name,
        out_port.name,
        definition_by_type_identifier(target_node.type_),
        target_node.name,
        in_port.name,
    )


class StudioViewer(NodeViewer):
    """在库的建线前校验点叠加端口语义类型检查的画布视图；接收节点库拖放（ADR-0176）。"""

    connection_rejected = QtCore.Signal(str)
    node_dropped = QtCore.Signal(str, QtCore.QPointF)
    files_dropped = QtCore.Signal(list, QtCore.QPointF)
    # 方案 JSON 拖到画布（ADR-0208）：交给 MainWindow 的「读取方案」流程，
    # 不走库的 import_session（那条路不经存档清洗与面板绑定）。
    solution_dropped = QtCore.Signal(str)
    solution_drop_rejected = QtCore.Signal(str)

    @staticmethod
    def _dragged_kind(mime) -> str:
        """从拖放数据取节点库按钮携带的 kind；不是本应用格式返回空串。"""
        if mime is None or not mime.hasFormat(NODE_KIND_MIME):
            return ""
        return bytes(mime.data(NODE_KIND_MIME)).decode("utf-8", "ignore").strip()

    @staticmethod
    def _local_file_paths(mime) -> list[str]:
        """拖放数据里的本地文件路径（资源管理器拖入）；无则空列表。"""
        if mime is None or not mime.hasUrls():
            return []
        paths = []
        for url in mime.urls():
            if url.isLocalFile():
                path = url.toLocalFile()
                if path:
                    paths.append(path)
        return paths

    def _file_drop_target_at(self, scene_pos) -> bool:
        """场景坐标处是否有接受文件拖放的输入节点（按注册表定义判定）。"""
        for item in self.scene().items(QtCore.QPointF(scene_pos)):
            type_identifier = getattr(item, "type_", None)
            if not type_identifier:
                continue
            try:
                definition = definition_by_type_identifier(type_identifier)
            except Exception:
                continue
            if definition is None:
                continue
            return is_file_drop_target(definition.kind)
        return False

    # --- 内嵌组件右键菜单优先（ADR-0184） ---

    @staticmethod
    def _belongs_to_studio_panel(widget) -> bool:
        """widget 是否属于某个节点的内嵌面板（祖先链带 studio_node_id 属性）。"""
        current = widget
        while current is not None:
            if current.property("studio_node_id"):
                return True
            current = current.parentWidget()
        return False

    @classmethod
    def _embedded_context_target(cls, global_pos, widget=None):
        """光标下属于节点内嵌面板的最深子控件；不在内嵌面板上返回 None。

        右键落在内嵌组件上时不弹 NodeGraphQt 的节点/画布菜单（库的
        ``contextMenuEvent`` 在 view 级无条件弹菜单，不看子控件是否已处理），
        改为把 QContextMenuEvent 转派给光标下的子控件：曲线画布 accept（删点不弹
        菜单）、文本框弹自带编辑菜单。
        """
        if widget is None:
            widget = QtWidgets.QApplication.widgetAt(global_pos)
        if widget is None or not cls._belongs_to_studio_panel(widget):
            return None
        local = widget.mapFromGlobal(global_pos)
        target = widget
        while True:
            inner = target.childAt(local)
            if inner is None or inner is target:
                break
            local = inner.mapFromParent(local)
            target = inner
        return target

    def contextMenuEvent(self, event):
        target = self._embedded_context_target(event.globalPos())
        if target is not None:
            forwarded = QtGui.QContextMenuEvent(
                QtGui.QContextMenuEvent.Reason(event.reason()),
                target.mapFromGlobal(event.globalPos()),
                event.globalPos(),
            )
            target.contextMenuEvent(forwarded)
            event.accept()
            return
        super().contextMenuEvent(event)

    def _solution_drop(self, mime) -> tuple[str | None, str | None]:
        """拖入的本地文件是否为方案 JSON → (路径, 拒绝原因)；非 JSON 返回 (None, None)。"""
        return resolve_solution_drop(self._local_file_paths(mime))

    def dragEnterEvent(self, event):
        if self._dragged_kind(event.mimeData()):
            event.acceptProposedAction()
            return
        if self._solution_drop(event.mimeData())[0]:
            event.acceptProposedAction()
            return
        if self._local_file_paths(event.mimeData()):
            scene_pos = self.mapToScene(event.position().toPoint())
            if self._file_drop_target_at(scene_pos):
                event.acceptProposedAction()
                return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if self._dragged_kind(event.mimeData()):
            event.acceptProposedAction()
            return
        if self._solution_drop(event.mimeData())[0]:
            event.acceptProposedAction()
            return
        if self._local_file_paths(event.mimeData()):
            scene_pos = self.mapToScene(event.position().toPoint())
            if self._file_drop_target_at(scene_pos):
                event.acceptProposedAction()
                return
        super().dragMoveEvent(event)

    def dropEvent(self, event):
        kind = self._dragged_kind(event.mimeData())
        if kind:
            scene_pos = self.mapToScene(event.position().toPoint())
            event.setDropAction(QtCore.Qt.DropAction.CopyAction)
            event.accept()
            self.node_dropped.emit(kind, QtCore.QPointF(scene_pos))
            return
        solution_path, reason = self._solution_drop(event.mimeData())
        if reason:
            event.setDropAction(QtCore.Qt.DropAction.CopyAction)
            event.accept()
            self.solution_drop_rejected.emit(reason)
            return
        if solution_path:
            event.setDropAction(QtCore.Qt.DropAction.CopyAction)
            event.accept()
            self.solution_dropped.emit(solution_path)
            return
        paths = self._local_file_paths(event.mimeData())
        if paths:
            scene_pos = self.mapToScene(event.position().toPoint())
            if self._file_drop_target_at(scene_pos):
                event.setDropAction(QtCore.Qt.DropAction.CopyAction)
                event.accept()
                self.files_dropped.emit(list(paths), QtCore.QPointF(scene_pos))
                return
        super().dropEvent(event)

    def _validate_accept_connection(self, from_port, to_port):
        if _rejection_message(from_port, to_port) is not None:
            return False
        return super()._validate_accept_connection(from_port, to_port)

    def apply_live_connection(self, event):
        """松手建线前先做类型判定；拒绝时提示原因并保持画布现状（ADR-0161）。"""
        if self._LIVE_PIPE.isVisible() and self._start_port is not None:
            end_port = None
            for item in self.scene().items(event.scenePos()):
                if isinstance(item, PortItem):
                    end_port = item
                    break
            if end_port is not None and end_port is not self._start_port:
                message = _rejection_message(self._start_port, end_port)
                if message is not None:
                    # 与父类 restore_connection 分支同语义：把摘下的旧线接回去，
                    # 清掉 detached 状态，收起 live pipe，不发 connection_changed。
                    if self._detached_port:
                        self.establish_connection(self._start_port, self._detached_port)
                        self._detached_port = None
                    self.end_live_connection()
                    self.connection_rejected.emit(message)
                    return
        super().apply_live_connection(event)

    def establish_connection(self, start_port, end_port):
        """建管线后按输出端口色着色（管线色 = 输出端口色，ADR-0118 方案 C）。

        库的 ``apply_live_connection`` 在「从已连接的输入端口按下、拖回它原来的
        输出端口」时走 restore 分支（``_detached_port == end_port`` 或位移 ≤ 2px），
        直接调本方法新建 ``PipeItem``，且**不发 port_connected 信号** → 主题钩子
        ``theme._on_port_connected`` 收不到通知，新管线保持库默认色（PipeEnum.COLOR 橙）。
        所有管线都经本方法创建（PortItem.connect_to 与 restore 分支同路），在此统一补色；
        幂等：port_connected 钩子随后仍会写入同色（ADR-0118 / ADR-0119）。
        """
        if start_port.port_type == PortTypeEnum.IN.value:
            in_port, out_port = start_port, end_port
        elif end_port.port_type == PortTypeEnum.IN.value:
            in_port, out_port = end_port, start_port
        else:
            super().establish_connection(start_port, end_port)
            return
        before = list(out_port.connected_pipes)
        super().establish_connection(in_port, out_port)
        for pipe in out_port.connected_pipes:
            if pipe not in before:
                pipe.color = tuple(out_port.color)
                pipe.reset()
