#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 ImageMagick minimal 运行时复制到应用 runtime 目录。

minimal 集 = 13 个 CORE_RL DLL + PNG/GIF 两个 coder（2026-08 实测：
MagickCore 导入表闭包 + coder 依赖；无需配置 XML / VC 运行库，
官方有序仿色阈值图编译进 MagickCore，自定义图由 app data/ 提供）。

用法：改顶部 SOURCE_DIR（或设环境变量 IMAGEMAGICK_SOURCE_DIR）后
     python scripts/prepare_imagemagick_runtime.py
"""
import os
import shutil

from pathlib import Path

# 手动指定的ImageMagick文件夹路径
IM_DIR = r"<programs-dir>\ImageMagick-7.1.2-Q16-HDRI"

#: 本机 ImageMagick 安装根目录（或 portable 解压目录）；环境变量可覆盖
SOURCE_DIR = os.environ.get("IMAGEMAGICK_SOURCE_DIR") or IM_DIR

#: 目标目录：开发态 app_root_dir() 所指（Nuitka 打包也从这里携带）
DEST_DIR = (Path(__file__).resolve().parents[1] / "src" / "anime_gif_node_studio"
            / "runtime" / "imagemagick")

#: 实测最小集：核心 + MagickCore 导入表闭包 + PNG delegate
CORE_FILES = (
    "CORE_RL_MagickCore_.dll",
    "CORE_RL_MagickWand_.dll",
    "CORE_RL_bzip2_.dll",
    "CORE_RL_freetype_.dll",
    "CORE_RL_lcms_.dll",
    "CORE_RL_lqr_.dll",
    "CORE_RL_raqm_.dll",
    "CORE_RL_xml_.dll",
    "CORE_RL_zlib_.dll",
    "CORE_RL_glib_.dll",
    "CORE_RL_fribidi_.dll",
    "CORE_RL_harfbuzz_.dll",
    "CORE_RL_png_.dll",
)

#: coder 模块（modules/coders/ 下）
CODER_FILES = ("IM_MOD_RL_png_.dll", "IM_MOD_RL_gif_.dll")


def main() -> None:
    src = Path(SOURCE_DIR)
    if not (src / "CORE_RL_MagickWand_.dll").is_file():
        raise SystemExit(f"[error] SOURCE_DIR 不是 ImageMagick 运行时根目录: {src}")
    if DEST_DIR.exists():
        shutil.rmtree(DEST_DIR)
    coders = DEST_DIR / "modules" / "coders"
    coders.mkdir(parents=True)
    for name in CORE_FILES:
        shutil.copy2(src / name, DEST_DIR / name)
    for name in CODER_FILES:
        shutil.copy2(src / "modules" / "coders" / name, coders / name)
    print(f"[ok] {len(CORE_FILES) + len(CODER_FILES)} 个文件已复制到 {DEST_DIR}")


if __name__ == "__main__":
    main()
