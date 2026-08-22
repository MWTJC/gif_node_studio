"""MainWindow 预览/导出 mixin。"""

from __future__ import annotations

import shutil
from pathlib import Path

from PySide6 import QtWidgets

from ..core.domain import AnalysisResult, MediaKind, MediaManifest, MultiOutput, SequenceArtifact

# PNG 序列导出默认文件名前缀（导出时弹保存框的默认文件名）。
PNG_EXPORT_DEFAULT_PREFIX = "sequence_"


class MainWindowPreviewMixin:
    """预览/导出（MainWindow 的一部分）。"""

    def preview_export_path(self, node):
        # 固定缓存文件/目录名由节点类声明（CACHE_FILENAME），唯一源头在节点。
        return self.backend.for_node(node.id).workspace / type(node).CACHE_FILENAME



    def preview_path_for_node(self, node):
        if node.KIND == "sequence_crop":
            # 可视化裁剪：面板 overlay 显示「未应用本节点裁剪」的源图
            # （上游输出序列首帧/清单预览，不依赖本节点是否已运行），红框即
            # 本节点裁剪范围；裁剪结果由面板的结果缩略图按当前参数实时裁剪源图生成。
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
        """裁剪节点可视化 overlay 的源图：上游输出（未应用本节点裁剪）。

        链式裁剪时上游也是裁剪节点，其输出序列首帧已是「被上游裁过」的图，
        与链式语义一致（本节点的红框画在上游结果上）。上游输出可能是：
        - 序列产物（``SequenceArtifact``）→ 取首帧（新序列级裁剪的常规上游）；
        - 清单（``MediaManifest``）→ 取携带的预览图（旧存档/清单级上游兜底）。
        """
        for input_port in node.input_ports():
            for output_port in input_port.connected_ports():
                upstream = output_port.node()
                data = upstream.preview_output or upstream.output_data
                if isinstance(data, SequenceArtifact) and data.frames:
                    return Path(data.frames[0])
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
        （gif 合成 → 复制缓存 GIF；格式化 PNG 输出 → 复制缓存 PNG 序列到用户目录；
        ico 合成 → 复制缓存 ICO）。"""
        export_kind = getattr(type(node), "EXPORT_KIND", None)
        if export_kind == "gif":
            self.export_gif(node)
        elif export_kind == "png":
            self.export_png(node)
        elif export_kind == "ico":
            self.export_ico(node)



    def export_ico(self, node):
        """导出缓存 ICO：弹保存框（默认 output.ico），把缓存里计算好的 preview.ico 复制到目标。"""
        if getattr(type(node), "EXPORT_KIND", None) != "ico":
            return
        if self.worker.busy:
            self.statusBar().showMessage("已有任务运行中")
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(None, "导出 ICO", "output.ico", "图标 (*.ico)")
        if not path:
            return
        preview = self.preview_export_path(node)
        if node.dirty or not preview.exists():
            QtWidgets.QMessageBox.information(self, "尚未生成缓存", "请先运行节点生成缓存 ICO，再点击导出。")
            return
        shutil.copy2(preview, path)
        self.statusBar().showMessage(f"已导出：{path}")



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
