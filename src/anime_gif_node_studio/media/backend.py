"""媒体后端：MediaBackend 组合类。

实现按职责拆分为多个 mixin（本文件只保留实例状态与组合）：

- ``backend_format.py``（MediaBackendFormatMixin）—— 解码/格式化/预览提取；
- ``backend_color.py``（MediaBackendColorMixin）—— 颜色处理；
- ``backend_sequence.py``（MediaBackendSequenceMixin）—— 序列结构处理；
- ``backend_export.py``（MediaBackendExportMixin）—— ico/GIF/PNG 导出；
- ``backend_quantize.py``（MediaBackendQuantizeMixin）—— 颜色量化；
- ``backend_analysis.py``（MediaBackendAnalysisMixin）—— 分析；
- ``backend_cache.py``（MediaBackendCacheMixin）—— 缓存/工作区管理。

调色板/阈值图辅助在 ``palettes.py``，wand/PIL 图像底层辅助在 ``image_utils.py``。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from .backend_analysis import MediaBackendAnalysisMixin
from .backend_cache import MediaBackendCacheMixin
from .backend_color import MediaBackendColorMixin
from .backend_export import MediaBackendExportMixin
from .backend_format import MediaBackendFormatMixin
from .backend_quantize import MediaBackendQuantizeMixin
from .backend_sequence import MediaBackendSequenceMixin
from .image_utils import DEFAULT_SEQUENCE_FPS, ICON_SIZES, PNG_CACHE_COMPRESS_LEVEL, PNG_EXPORT_WORKERS  # noqa: F401（re-export 供旧引用）
from .imagemagick import ImageMagickRuntime, configure_imagemagick  # noqa: F401（re-export 供旧引用）

ProgressReporter = Callable[[float | None, str], None]


class MediaBackend(
    MediaBackendFormatMixin,
    MediaBackendColorMixin,
    MediaBackendSequenceMixin,
    MediaBackendExportMixin,
    MediaBackendQuantizeMixin,
    MediaBackendAnalysisMixin,
    MediaBackendCacheMixin,
):
    """节点执行后端：解码、变换、编码、探测、缓存管理（方法见各 mixin）。"""

    def __init__(
        self,
        workspace: str | Path,
        root_workspace: str | Path | None = None,
        imagemagick: ImageMagickRuntime | None = None,
        progress_callback: ProgressReporter | None = None,
    ):
        self.workspace = Path(workspace)
        self.root_workspace = Path(root_workspace) if root_workspace is not None else self.workspace
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.imagemagick = imagemagick or configure_imagemagick()
        self.progress_callback = progress_callback

    def for_node(self, node_id: str, progress_callback: ProgressReporter | None = None) -> "MediaBackend":
        safe_id = "".join(character if character.isalnum() or character in "-_" else "_" for character in node_id)
        return MediaBackend(
            self.root_workspace / "nodes" / safe_id,
            self.root_workspace,
            self.imagemagick,
            progress_callback if progress_callback is not None else self.progress_callback,
        )

    def _progress(self, fraction: float | None, label: str) -> None:
        if self.progress_callback:
            self.progress_callback(fraction, label)

    def _job_dir(self, prefix: str) -> Path:
        path = self.workspace / f"{prefix}_{uuid4().hex[:10]}"
        path.mkdir(parents=True)
        return path
