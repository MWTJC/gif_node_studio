#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
prepare_imagemagick_runtime.py

从本机已有的 ImageMagick 安装目录（或已解压的 portable 目录）中，
抽取运行时文件并放入 <project>/runtime/imagemagick/。

这是 anime-gif-node-studio 唯一的 ImageMagick 运行时来源
（开发 / CI / 打包分发都用这个目录）。

用法:
    python scripts/prepare_imagemagick_runtime.py
    python scripts/prepare_imagemagick_runtime.py --source "C:\\Program Files\\ImageMagick-7.1.2-Q16-HDRI"
    python scripts/prepare_imagemagick_runtime.py --mode minimal --force
    python scripts/prepare_imagemagick_runtime.py --dry-run -v

源目录优先级:
    --source 参数  >  环境变量 IMAGEMAGICK_SOURCE_DIR  >  SOURCE_DIR 变量  >  自动探测

"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Iterable, Iterator

# ======================================================================
#  配置区：把这里改成你机器上的 ImageMagick 目录即可
# ======================================================================

#: 默认源目录（可留空，留空则走环境变量 / 自动探测）
SOURCE_DIR: str = r"C:\Program Files\ImageMagick-7.1.2-Q16-HDRI"

#: 环境变量名（CI 上通常用它覆盖）
ENV_SOURCE_DIR = "IMAGEMAGICK_SOURCE_DIR"

#: 自动探测用的通配路径（仅当上面两者都没给出时使用）
AUTO_DETECT_GLOBS = [
    r"C:\Program Files\ImageMagick-7*",
    r"C:\Program Files\ImageMagick-*",
    r"C:\Program Files (x86)\ImageMagick-*",
    r"C:\ImageMagick*",
    r"C:\tools\ImageMagick*",
]

#: 判定「这是 ImageMagick 运行时根目录」的标志文件
WAND_DLL_GLOB = "CORE_RL_MagickWand*.dll"

# ----------------------------------------------------------------------
#  最小可用集合（PNG / GIF 读写）
#     核心 DLL + zlib/png 依赖 + png/gif coder 模块 + 配置 XML + VC 运行库
# ----------------------------------------------------------------------
MINIMAL_INCLUDE_GLOBS: list[str] = [
    # --- 核心库 ---------------------------------------------------
    "CORE_RL_MagickCore_*.dll",     # 引擎本体（大多数 delegate 已静态链入）
    "CORE_RL_MagickWand_*.dll",     # C API，wand / ctypes 直接加载的就是它
    "CORE_RL_Magick++_*.dll",       # C++ 绑定；纯 Python 项目其实可去掉

    # --- 依赖库（部分构建是动态链接才会出现这些文件）----------------
    "*zlib*.dll",
    "*libz*.dll",
    "*png*.dll",                    # libpng / png16 等（注意不会误伤 IM_MOD_*）
    "*bzip*.dll",

    # --- 编解码模块（modules 构建才有；static 构建则不存在）---------
    "IM_MOD_RL_png_*.dll",
    "IM_MOD_RL_gif_*.dll",
    "IM_MOD_RL_miff_*.dll",         # ImageMagick 内部中间格式，留着更保险

    # --- VC / UCRT 运行库 -----------------------------------------
    "vcruntime140*.dll",
    "msvcp140*.dll",
    "concrt140*.dll",
    "vcomp140*.dll",
    "ucrtbase.dll",
    "api-ms-win-*.dll",

    # --- 配置文件（colors/log/magic/policy/type/configure ...）------
    "*.xml",
]

#: 任何模式下都强制保留（合规 / 排障需要）
ALWAYS_KEEP_GLOBS: list[str] = [
    "LICENSE*",
    "NOTICE*",
]

# ----------------------------------------------------------------------
#  排除规则（full 模式：整目录拷贝后剔除这些）
# ----------------------------------------------------------------------
EXCLUDE_DIR_NAMES = {
    "images",        # 文档配图
    "www",
    "doc", "docs",
    "include",       # 头文件
    "lib",           # 静态库 / 导入库
    "demo", "samples",
    "__pycache__",
}

EXCLUDE_FILE_GLOBS = [
    "uninstall*",
    "ChangeLog*",
    "NEWS*",
    "index.html",
    "*.html", "*.htm",
    "*.chm",
    "*.lib", "*.exp", "*.pdb",
    "*.h", "*.hpp",
    "*.url", "*.lnk", "*.ico",
    "*.log",
    "Thumbs.db", "desktop.ini",
]

#: CLI 可执行文件；默认剔除（我们通过 MagickWand 调库，不走命令行）
CLI_EXE_NAMES = {
    "magick.exe", "convert.exe", "mogrify.exe", "identify.exe",
    "composite.exe", "montage.exe", "compare.exe", "conjure.exe",
    "stream.exe", "display.exe", "animate.exe", "import.exe",
    "imdisplay.exe", "ffmpeg.exe",
}

#: 写入目标目录的元信息文件（用于幂等判断 / 排障）
MANIFEST_NAME = ".imagemagick_runtime.json"


# ======================================================================
#  工具函数
# ======================================================================

def log(msg: str) -> None:
    print(msg, flush=True)


def match_any(name: str, globs: Iterable[str]) -> bool:
    """大小写不敏感的通配匹配。"""
    low = name.lower()
    return any(fnmatch.fnmatchcase(low, g.lower()) for g in globs)


def human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            return f"{num:.1f}{unit}"
        num /= 1024
    return f"{num:.1f}GB"


# ======================================================================
#  源目录解析
# ======================================================================

def find_runtime_root(base: Path) -> Path | None:
    """
    在 base 下（含自身）递归找 CORE_RL_MagickWand*.dll，
    返回它所在的目录 —— 那就是真正的运行时根目录。

    这样无论用户给的是安装根目录、portable 解压目录、还是它们的上一层，
    都能定位到正确位置（等价于原 bat 里的 `for /r ... goto :found`）。
    """
    if not base.is_dir():
        return None

    direct = sorted(base.glob(WAND_DLL_GLOB))
    if direct:
        return base

    try:
        hits = sorted(base.rglob(WAND_DLL_GLOB))
    except OSError:
        return None
    return hits[0].parent if hits else None


def resolve_source(cli_source: str | None) -> Path:
    """按优先级确定源目录，并定位到运行时根目录。"""
    candidates: list[tuple[str, str]] = []

    if cli_source:
        candidates.append(("--source", cli_source))
    if os.environ.get(ENV_SOURCE_DIR):
        candidates.append((f"env:{ENV_SOURCE_DIR}", os.environ[ENV_SOURCE_DIR]))
    if SOURCE_DIR:
        candidates.append(("SOURCE_DIR", SOURCE_DIR))

    for origin, raw in candidates:
        base = Path(os.path.expandvars(raw)).expanduser()
        root = find_runtime_root(base)
        if root:
            log(f"[source] {root}   (来自 {origin})")
            return root
        log(f"[warn ] {origin} 指向的目录不可用或找不到 {WAND_DLL_GLOB}: {base}")

    # 尝试 PATH 里的 magick.exe
    exe = shutil.which("magick")
    if exe:
        root = find_runtime_root(Path(exe).resolve().parent)
        if root:
            log(f"[source] {root}   (来自 PATH 中的 magick.exe)")
            return root

    # 常见安装位置
    import glob as _glob
    for pattern in AUTO_DETECT_GLOBS:
        for hit in sorted(_glob.glob(pattern), reverse=True):  # 版本号大的优先
            root = find_runtime_root(Path(hit))
            if root:
                log(f"[source] {root}   (自动探测)")
                return root

    raise SystemExit(
        "[error] 未找到 ImageMagick 运行时目录。\n"
        "        请用 --source 指定，或设置环境变量 "
        f"{ENV_SOURCE_DIR}，或修改脚本顶部的 SOURCE_DIR。"
    )


# ======================================================================
#  文件筛选
# ======================================================================

def is_excluded(rel: Path, keep_cli: bool, extra_excludes: list[str]) -> bool:
    name = rel.name

    if match_any(name, ALWAYS_KEEP_GLOBS):
        return False

    # 目录级排除
    for part in rel.parts[:-1]:
        if part.lower() in EXCLUDE_DIR_NAMES:
            return True

    if not keep_cli and name.lower() in CLI_EXE_NAMES:
        return True

    if match_any(name, EXCLUDE_FILE_GLOBS):
        return True

    if extra_excludes and (match_any(name, extra_excludes)
                           or match_any(rel.as_posix(), extra_excludes)):
        return True

    return False


def is_minimal(rel: Path) -> bool:
    """minimal 模式的白名单判断（按文件名匹配，因此 modules/coders/ 下的也能命中）。"""
    return (match_any(rel.name, MINIMAL_INCLUDE_GLOBS)
            or match_any(rel.name, ALWAYS_KEEP_GLOBS))


def collect_files(src_root: Path, mode: str, keep_cli: bool,
                  extra_excludes: list[str]) -> list[Path]:
    """返回相对 src_root 的待复制文件列表。"""
    picked: list[Path] = []
    for path in sorted(src_root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(src_root)
        if rel.name == MANIFEST_NAME:
            continue
        if is_excluded(rel, keep_cli, extra_excludes):
            continue
        if mode == "minimal" and not is_minimal(rel):
            continue
        picked.append(rel)
    return picked


# ======================================================================
#  校验
# ======================================================================

def verify(dest: Path, strict: bool) -> bool:
    ok = True

    wand = list(dest.glob(WAND_DLL_GLOB))
    if not wand:
        log(f"[error] 缺少 {WAND_DLL_GLOB}")
        ok = False
    else:
        log(f"[check] 核心库 OK: {wand[0].name}")

    all_dlls = [p.name.lower() for p in dest.rglob("*.dll")]
    has_modules = any(n.startswith("im_mod_rl_") for n in all_dlls)
    if has_modules:
        for fmt in ("png", "gif"):
            if not any(n.startswith(f"im_mod_rl_{fmt}_") for n in all_dlls):
                log(f"[error] 缺少 {fmt.upper()} coder 模块 IM_MOD_RL_{fmt}_*.dll")
                ok = False
        if ok:
            log("[check] PNG / GIF coder 模块 OK")
    else:
        log("[check] 未发现 IM_MOD_RL_* 模块 —— 该构建应为静态 coder，属正常情况")

    xmls = list(dest.rglob("*.xml"))
    if not xmls:
        log("[warn ] 未复制到任何配置 XML（colors/log/magic/policy/type...），"
            "运行时可能报 configure 相关警告")
        if strict:
            ok = False
    else:
        log(f"[check] 配置 XML: {len(xmls)} 个")

    vcrt = [n for n in all_dlls
            if n.startswith(("vcruntime140", "msvcp140", "concrt140", "vcomp140"))]
    if not vcrt:
        log("[warn ] 未发现 VC 运行库 DLL —— 目标机器需自行安装 VC++ Redistributable")
    else:
        log(f"[check] VC 运行库: {', '.join(sorted(vcrt))}")

    return ok


# ======================================================================
#  主流程
# ======================================================================

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="从本机 ImageMagick 目录准备项目内运行时",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--source", help="ImageMagick 安装 / 解压目录")
    parser.add_argument("--dest", help="目标目录，默认 <project>/runtime/imagemagick")
    parser.add_argument("--mode", choices=("full", "minimal"), default="full",
                        help="full=整目录拷贝并剔除非运行文件(推荐, 默认); "
                             "minimal=只拷白名单(体积最小)")
    parser.add_argument("--force", action="store_true", help="目标已存在时也重新准备")
    parser.add_argument("--keep-cli", action="store_true",
                        help="保留 magick.exe 等命令行程序")
    parser.add_argument("--exclude", action="append", default=[],
                        metavar="GLOB", help="额外排除的通配模式，可重复")
    parser.add_argument("--strict", action="store_true",
                        help="把警告也视为失败")
    parser.add_argument("--dry-run", action="store_true", help="只打印不实际复制")
    parser.add_argument("-v", "--verbose", action="store_true", help="逐个打印文件")
    args = parser.parse_args(argv)

    if os.name != "nt":
        log("[warn ] 当前不是 Windows，CORE_RL_*.dll 布局仅适用于 Windows 构建")

    # --- 路径 --------------------------------------------------------
    project_root = Path(r"<workspace>\anime-gif-node-studio\src\anime_gif_node_studio").resolve()
    dest = Path(args.dest).resolve() if args.dest else project_root / "runtime" / "imagemagick"
    log(f"[root  ] {project_root}")
    log(f"[dest  ] {dest}")

    # --- 幂等：已存在则跳过 --------------------------------------------
    if not args.force and dest.is_dir() and list(dest.glob(WAND_DLL_GLOB)):
        log(f"[skip  ] 运行时已存在: {dest}   (加 --force 可重建)")
        return 0

    src_root = resolve_source(args.source)
    if dest.exists() and src_root.resolve() == dest.resolve():
        log("[error] 源目录与目标目录相同，已中止")
        return 1

    # --- 收集 --------------------------------------------------------
    rels = collect_files(src_root, args.mode, args.keep_cli, args.exclude)
    if not rels:
        log("[error] 没有匹配到任何文件，请检查源目录 / 筛选规则")
        return 1

    total = sum((src_root / r).stat().st_size for r in rels)
    log(f"[plan  ] mode={args.mode}  文件 {len(rels)} 个  合计 {human_size(total)}")
    if args.verbose or args.dry_run:
        for r in rels:
            log(f"         + {r.as_posix()}")

    if args.dry_run:
        log("[dry-run] 未做任何写入")
        return 0

    # --- 写入（先写临时目录，成功后再原子替换，失败不破坏旧运行时）--------
    staging = dest.parent / (dest.name + ".new")
    backup = dest.parent / (dest.name + ".old")
    for tmp in (staging, backup):
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)

    staging.mkdir(parents=True, exist_ok=True)
    for rel in rels:
        target = staging / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_root / rel, target)
    log(f"[copy  ] 已写入暂存目录 {staging.name}")

    # 元信息
    manifest = {
        "source": str(src_root),
        "mode": args.mode,
        "keep_cli": args.keep_cli,
        "file_count": len(rels),
        "total_bytes": total,
        "prepared_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "generator": Path(__file__).name,
    }
    (staging / MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    # 暂存目录先校验，通过了才替换正式目录
    if not verify(staging, args.strict):
        log("[error] 校验未通过，正式目录保持不变")
        shutil.rmtree(staging, ignore_errors=True)
        return 1

    if dest.exists():
        dest.rename(backup)
    try:
        staging.rename(dest)
    except OSError as exc:
        log(f"[error] 替换目录失败: {exc}")
        if backup.exists():
            backup.rename(dest)          # 回滚
        return 1
    shutil.rmtree(backup, ignore_errors=True)

    log(f"[ok    ] 运行时就绪: {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())