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
    home: Path | None
    magick_executable: Path
    wand_available: bool


def configure_imagemagick(candidates: Iterable[Path] = DEFAULT_INSTALLS) -> ImageMagickRuntime:
    home = next((Path(path) for path in candidates if (Path(path) / "magick.exe").is_file()), None)
    if home:
        os.environ["MAGICK_HOME"] = str(home)
        os.environ["PATH"] = str(home) + os.pathsep + os.environ.get("PATH", "")
        executable = home / "magick.exe"
    else:
        found = shutil.which("magick")
        if not found:
            raise RuntimeError("未找到 ImageMagick 7（magick.exe）")
        executable = Path(found)
    try:
        from wand.image import Image as WandImage
        with WandImage(width=1, height=1):
            pass
        wand_available = True
    except (ImportError, OSError):
        wand_available = False
    return ImageMagickRuntime(home, executable, wand_available)
