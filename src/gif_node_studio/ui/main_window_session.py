"""MainWindow 预设存取/缓存清理 mixin。

（关闭事件 closeEvent 已移回 ui.py 类体——PySide6 的 C++ 虚函数覆盖必须
在子类类体定义，mixin 里的同名方法会被遮蔽，见 ui.py 类体注释。）
"""

from __future__ import annotations

import json
from pathlib import Path

from loguru import logger
from PySide6 import QtCore, QtGui, QtWidgets

from ..core.paths import node_presets_dir
from ..nodes.node_base import StudioNode
from .session import SessionLoadReport, sanitize_session_data, save_session_clean


class MainWindowSessionMixin:
    """预设存取/缓存清理/关闭（MainWindow 的一部分）。"""

    def import_preset(self, *_args):
        """导入节点方案：弹文件框选择后合并进当前画布（不清空现有节点）。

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
        self.import_preset_file(path)

    def import_preset_file(self, path: str | Path) -> None:
        """把磁盘方案文件**增量合并**进当前画布（文件框「导入方案…」与
        菜单栏「导入预设」子菜单共用，见 ADR-0094）。

        与 ``import_preset`` 相同的合并语义（``clear_session=False``、不清空
        现有节点），但路径直接传入、不弹文件框；运行中拒绝执行。
        """
        if self.worker.busy:
            self.statusBar().showMessage("节点运行中，暂不能导入方案")
            return
        data, report = self._read_session_compat(str(path))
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
        # 导入 = 合并进当前画布，属未保存更改。deserialize_session 末尾清空
        # 撤销栈（count/index 归零），不置 None 会误判干净（ADR-0085）。
        self._clean_undo_pos = None
        self._show_load_report(report, f"已导入 {imported} 个节点")

    def open_presets_folder(self, *_args):
        """打开（必要时创建）node_presets 预设文件夹（资源管理器）。

        菜单栏「导入预设」子菜单底部的引导入口：用户把预设 JSON 丢进该
        目录即可在子菜单中看到（ADR-0094）。
        """
        directory = node_presets_dir()
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QtWidgets.QMessageBox.warning(self, "无法创建预设文件夹", f"创建 {directory} 失败：{exc}")
            return
        if not QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(directory))):
            QtWidgets.QMessageBox.warning(self, "无法打开预设文件夹", f"无法打开：{directory}")



    def clear_session_prompt(self, *_args):
        """清空当前方案：确认后移除全部节点并清理面板/缓存。

        破坏性操作按方案 clean/dirty 状态机确认（ADR-0085）：
        脏 → 保存/放弃/取消；干净但有内容 → 普通确认；画布已空 → 直接清空
        （无内容可丢，不弹窗）。
        """
        if self.worker.busy:
            self.statusBar().showMessage("节点运行中，暂不能清空方案")
            return
        if not self.graph.all_nodes():
            self.statusBar().showMessage("画布已为空")
            return
        if self._session_dirty:
            if not self._confirm_unsaved_changes("清空"):
                return
        else:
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
        # 清空后视为全新的未保存文档（画布无节点 → 恒为干净；撤销栈已被
        # clear_session 清空归零，不置 None 会误判干净，ADR-0085）。
        self._session_path = None
        self._clean_undo_pos = None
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
        """落盘当前方案并更新会话状态（路径 + 干净标记）。

        干净标记 = 当前撤销栈 (count, index)：此后撤销栈整体回到该形态
        才算干净（ADR-0085）。
        """
        save_session_clean(self.graph, path)
        self._session_path = Path(path)
        stack = self.graph.undo_stack()
        self._clean_undo_pos = (stack.count(), stack.index())
        # 已保存 = 用户完成数据保全，隐藏不稳定警告。
        self._unstable_warning.hide()
        self.statusBar().showMessage(f"已保存：{path}")



    def load_preset(self, *_args):
        if self.worker.busy: self.statusBar().showMessage("节点运行中，暂不能读取预设"); return
        # 读入新方案前先按当前方案 clean/dirty 判定确认（ADR-0085）：
        # 脏 → 保存/放弃/取消（「保存」走另存为被取消则中止）；干净但有
        # 内容 → 确认替换；干净且画布为空 → 直接继续。
        if not self._confirm_open_new():
            return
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
        # deserialize_session(clear_undo_stack=True) 末尾清栈 → count/index
        # 归零；记录实际位置作为干净标记（绑定面板的 set_values 值与模型
        # 一致，不会压入新撤销命令）。
        stack = self.graph.undo_stack()
        self._clean_undo_pos = (stack.count(), stack.index())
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

    def _confirm_unsaved_changes(self, action_text: str) -> bool:
        """脏方案被破坏性操作打断（打开新方案/清空/关闭）时的保存确认。

        按钮：保存（默认）/ 放弃 / 取消。

        Returns:
            True = 可以继续（保存成功或用户选择放弃）；
            False = 中止（用户取消，或「保存」走另存为被取消）。
        """
        ret = QtWidgets.QMessageBox.question(
            self,
            "未保存的更改",
            f"当前方案有未保存的更改，要保存后再{action_text}吗？",
            QtWidgets.QMessageBox.StandardButton.Save
            | QtWidgets.QMessageBox.StandardButton.Discard
            | QtWidgets.QMessageBox.StandardButton.Cancel,
            QtWidgets.QMessageBox.StandardButton.Save,
        )
        if ret == QtWidgets.QMessageBox.StandardButton.Save:
            return self.save_preset()
        return ret == QtWidgets.QMessageBox.StandardButton.Discard

    def _confirm_open_new(self) -> bool:
        """打开新方案前的确认（按当前方案 clean/dirty 判定，ADR-0085）。

        Returns:
            False = 中止（用户取消 / 保存走另存为被取消）；True = 可继续。
        """
        if self._session_dirty:
            return self._confirm_unsaved_changes("打开其他方案")
        return True

