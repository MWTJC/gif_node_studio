"""节点说明配图的资源定位（ADR-0207）：按节点 kind 约定文件名，无 Qt 依赖。

配图放 ``data/help/``（``paths.help_images_dir()``，随 ``data/`` 目录进发行包），
文件名 = 节点 ``kind``：

- ``<kind>.png`` / ``<kind>.gif`` —— 主图（静态 PNG 或可播放 GIF，文件名同源二选一；
  两种都在时先 PNG 后 GIF）；
- ``<kind>_2.png``、``<kind>_3.png`` … —— 追加图（按序号升序）。

找不到配图（目录缺失 / 无此节点图）→ 空列表：面板照旧只显示文字，不报错。
kind 只允许小写字母/数字/下划线（防路径穿越，也免与文件名约定混）。
"""

from __future__ import annotations

import re
from pathlib import Path

from . import paths

_KIND_PATTERN = re.compile(r"^[a-z0-9_]+$")
_EXTRA_PATTERN_SUFFIX = r"_(\d+)\.png"


def help_media_for(kind: str, base: Path | None = None) -> list[Path]:
    """按节点 kind 返回配图文件（有序）；无配图返回空列表。

    ``base`` 可注入配图目录（测试用）；缺省 = ``paths.help_images_dir()``。
    """
    if not kind or not _KIND_PATTERN.match(kind):
        return []
    folder = base if base is not None else paths.help_images_dir()
    if not folder.is_dir():
        return []
    found: list[Path] = []
    for ext in (".png", ".gif"):
        candidate = folder / f"{kind}{ext}"
        if candidate.is_file():
            found.append(candidate)
    extras: list[tuple[int, Path]] = []
    pattern = re.compile(re.escape(kind) + _EXTRA_PATTERN_SUFFIX)
    for candidate in folder.glob(f"{kind}_*.png"):
        match = pattern.fullmatch(candidate.name)
        if match and candidate.is_file():
            extras.append((int(match.group(1)), candidate))
    found.extend(path for _index, path in sorted(extras))
    return found
