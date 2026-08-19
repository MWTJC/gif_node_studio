"""MainWindow 预设存取/缓存清理/关闭 mixin。"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from loguru import logger
from PySide6 import QtCore, QtWidgets

from ..nodes.node_base import StudioNode
from .session import SessionLoadReport, sanitize_session_data, save_session_clean


class MainWindowSessionMixin:
    """预设存取/缓存清理/关闭（MainWindow 的一部分）。"""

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
