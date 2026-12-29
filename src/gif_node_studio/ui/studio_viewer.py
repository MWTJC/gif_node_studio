"""画布视图子类：建线前拦截非法端口连接（ADR-0161）+ 画布平移入口（ADR-0175）。

一、端口语义校验（ADR-0161）
NodeGraphQt 官方扩展点：``NodeGraph(undo_stack=..., viewer=...)``。拖拽路径有两道钩子：

- 悬停（``sceneMouseMoveEvent``）每帧调 ``_validate_accept_connection``：返回
  False 时指针色变紫（库内置 ``[150, 60, 255]``），此处不发提示（会刷屏）；
- 松手（``apply_live_connection``）在本类提前判定：拒绝时恢复被摘下的旧线
  （如有）并收起 live pipe，不走父类的 ``connection_changed`` 分支 → 不建新线、
  不断旧线、不入撤销栈；同时发出 ``connection_rejected(原因)`` 供状态栏提示。

规则本身来自 ``connection_rules.connection_type_mismatch``（与存档清洗、
执行计划校验共用同一事实源）。

二、平移入口（ADR-0175）
库的 ``NodeViewer`` 只有一条平移路径（中键 / Alt+左键），且中键有缺陷：
``mousePressEvent`` 在指针周边扫到任何节点就把 ``MMB_state`` 清零（节点外
20 场景像素内按下中键不平移），按在端口上则会误启动一次"拖线"（松手不结束，
残留 live pipe）。这里在 ``super()`` 之前接走中键与"空格装填的左键"，把两条
路径统一到库自己的 ``_set_viewer_pan``（方向：内容跟手）：

- 中键（未按 Alt）：任何位置直接平移；Alt+中键仍是库的缩放、Alt+左键仍是库的
  平移（原样透传给父类）。
- 空格临时抓手：``set_space_pan_armed(True/False)`` 由 MainWindow 的应用级事件
  过滤器驱动（空格按下装填 / 松开卸下）；装填时左键按下不进入选择、拖节点、
  橡皮筋，只平移。``is_editing_text()`` 供过滤器判断"场景焦点项正在就地编辑
  文本"（节点/背景框标题），此时空格必须留给输入。
"""

from __future__ import annotations

from PySide6 import QtCore, QtWidgets
from NodeGraphQt.constants import PortTypeEnum
from NodeGraphQt.qgraphics.port import PortItem
from NodeGraphQt.widgets.viewer import NodeViewer

from ..nodes.registry import definition_by_type_identifier
from .connection_rules import connection_type_mismatch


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
    """在库的建线前校验点叠加端口语义类型检查 + 画布平移入口的画布视图。"""

    connection_rejected = QtCore.Signal(str)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._space_pan_armed = False
        self._space_panning = False
        self._middle_panning = False

    # --- 建线前校验（ADR-0161） ---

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

    # --- 平移入口（ADR-0175） ---

    def space_pan_armed(self) -> bool:
        return self._space_pan_armed

    def set_space_pan_armed(self, armed: bool) -> None:
        """装填 / 卸下「空格临时抓手」。幂等；进行中的拖动不受松开空格影响。"""
        armed = bool(armed)
        if armed == self._space_pan_armed:
            return
        self._space_pan_armed = armed
        self._refresh_pan_cursor()

    def is_editing_text(self) -> bool:
        """场景焦点项是否处于就地文本编辑（节点 / 背景框标题的 NodeTextItem）。"""
        scene = self.scene()
        focus_item = scene.focusItem() if scene is not None else None
        if not isinstance(focus_item, QtWidgets.QGraphicsTextItem):
            return False
        return bool(focus_item.textInteractionFlags() & QtCore.Qt.TextInteractionFlag.TextEditable)

    def _refresh_pan_cursor(self) -> None:
        if self._space_panning or self._middle_panning:
            self.viewport().setCursor(QtCore.Qt.CursorShape.ClosedHandCursor)
        elif self._space_pan_armed:
            self.viewport().setCursor(QtCore.Qt.CursorShape.OpenHandCursor)
        else:
            self.viewport().unsetCursor()

    def _pan_by_pointer(self, pos) -> None:
        previous_pos = self.mapToScene(self._previous_pos)
        current_pos = self.mapToScene(pos)
        delta = previous_pos - current_pos
        self._set_viewer_pan(delta.x(), delta.y())
        self._previous_pos = pos

    def _starts_pan(self, event) -> bool:
        """该鼠标按下是否由本类接管为平移：中键（未按 Alt）或空格装填态的左键。"""
        if event.button() == QtCore.Qt.MouseButton.MiddleButton and not self.ALT_state:
            return True
        return (
            self._space_pan_armed
            and event.button() == QtCore.Qt.MouseButton.LeftButton
            and not self._LIVE_PIPE.isVisible()
        )

    def _begin_pan(self, event) -> None:
        if event.button() == QtCore.Qt.MouseButton.MiddleButton:
            self.MMB_state = True
            self._middle_panning = True
        else:
            self._space_panning = True
        self._origin_pos = event.pos()
        self._previous_pos = event.pos()
        self._refresh_pan_cursor()

    def mousePressEvent(self, event):
        # 中键（未按 Alt）：任何位置直接进入平移；不把事件交给场景，
        # 顺带消掉库的「节点 20px 内清零 MMB_state」与「中键按端口误起拖线」。
        # 空格装填时的左键：只平移，不选中 / 不拖节点 / 不起橡皮筋 / 不入撤销栈。
        if self._starts_pan(event):
            self._begin_pan(event)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        """平移接管态的第二次按下：Qt 只发 ``MouseButtonDblClick``（按-松-迅速再按，
        Windows 的 WM_LBUTTONDBLCLK 不伴随 Press）→ 按按下同款接管；否则
        「空格 + 拖 → 松 → 迅速再拖」会丢状态拖不动（ADR-0175 补丁）。
        """
        if self._starts_pan(event):
            self._begin_pan(event)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        if self._space_panning:
            self._pan_by_pointer(event.pos())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.MouseButton.MiddleButton and self._middle_panning:
            self._middle_panning = False
            self.MMB_state = False
            self._previous_pos = event.pos()
            self._refresh_pan_cursor()
            event.accept()
            return
        if event.button() == QtCore.Qt.MouseButton.LeftButton and self._space_panning:
            self._space_panning = False
            self._previous_pos = event.pos()
            self._refresh_pan_cursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)
