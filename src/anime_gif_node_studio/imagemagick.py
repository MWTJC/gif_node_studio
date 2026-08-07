"""ImageMagick 运行时探测与定位（Wand 专用，不依赖 magick.exe CLI）。

Wand 通过 ctypes 直接绑定 ImageMagick 动态库（MagickWand/MagickCore DLL），
因此本模块只负责：定位安装目录、注入环境变量、验证 Wand 可用性。
发行打包时需随程序携带 ImageMagick 运行时文件（DLL + modules + 配置 XML），
具体清单见 docs/TECHNICAL.md 的打包章节。
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


DEFAULT_INSTALLS = (
    Path(r"<programs-dir>\ImageMagick-7.1.1-Q16-HDRI"),
    Path(r"<programs-dir>\ImageMagick-7.1.2-Q16"),
)


@dataclass(frozen=True)
class ImageMagickRuntime:
    home: Path | None  # 找到的 ImageMagick 根目录（含 DLL 与配置）；None 表示由系统解析
    wand_available: bool  # Wand 是否可实际创建图像
    version: str | None  # ImageMagick 版本字符串


def _has_magick_library(directory: Path) -> bool:
    """目录内是否包含 MagickWand 动态库（Wand 的绑定目标）。"""
    if not directory.is_dir():
        return False
    return any(directory.glob("CORE_RL_MagickWand*.dll")) or any(
        directory.glob("MagickWand*.dll")
    )


def configure_imagemagick(candidates: Iterable[Path] = DEFAULT_INSTALLS) -> ImageMagickRuntime:
    """定位 ImageMagick 并验证 Wand 可用；仅使用 Wand（不再需要 magick.exe）。

    找到安装目录后注入环境变量，使 Wand 的 ctypes 加载器与 MagickCore 的
    配置/模块查找都指向该目录；未找到时交由系统路径解析（仍可能可用）。
    返回的 runtime 恒不抛错——Wand 不可用时由调用方（backend）在真正需要
    GIF 能力时给出明确报错。
    """
    home = next((Path(path) for path in candidates if _has_magick_library(Path(path))), None)
    if home is not None:
        os.environ["MAGICK_HOME"] = str(home)
        os.environ["WAND_MAGICK_LIBRARY_PATH"] = str(home)
        os.environ["MAGICK_CONFIGURE_PATH"] = str(home)  # colors.xml/policy.xml 等
        os.environ["MAGICK_MODULE_PATH"] = str(home / "modules")
        os.environ["PATH"] = str(home) + os.pathsep + os.environ.get("PATH", "")
    try:
        from wand.image import Image as WandImage

        with WandImage(width=1, height=1):
            pass
        version: str | None = None
        try:
            import wand.version as wand_version

            version = getattr(wand_version, "MAGICK_VERSION", None)
        except Exception:
            pass
        return ImageMagickRuntime(home, True, version)
    except (ImportError, OSError):
        return ImageMagickRuntime(home, False, None)


def require_wand(runtime: ImageMagickRuntime, operation: str) -> None:
    """GIF 相关操作前的 Wand 可用性守卫，报错信息包含排查方向。"""
    if not runtime.wand_available:
        raise RuntimeError(
            f"{operation}需要 Wand 与 ImageMagick 动态库（当前不可用）。"
            "请安装 ImageMagick 7 或将安装目录加入 "
            "imagemagick.DEFAULT_INSTALLS；发行包需随程序携带 ImageMagick 运行时。"
        )
