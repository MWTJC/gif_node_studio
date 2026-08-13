from __future__ import annotations

import sys
from pathlib import Path


def app_root_dir() -> Path:
    """软件根目录：程序运行产物的基准目录。

    - 打包（Nuitka standalone / PyInstaller）后为**可执行文件所在目录**；
    - 开发时为**包目录**（``src/anime_gif_node_studio``，即本模块所在目录的上两级，非项目根）。

    日志（``logs/``）与临时缓存（``cache/``）都位于该目录之下，保证
    “软件根目录下的 logs / cache” 语义在源码运行与打包发行时一致。
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent
