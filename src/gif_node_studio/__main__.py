# nuitka-project: --mode=standalone
# nuitka-project: --windows-console-mode=attach
# nuitka-project: --output-dir=dist
# nuitka-project: --enable-plugin=pyside6
# nuitka-project: --include-module=PySide6.QtSvg
# nuitka-project: --include-data-dir={MAIN_DIRECTORY}/data/=./data/
# nuitka-project: --include-data-dir={MAIN_DIRECTORY}/node_presets/=./node_presets/
# nuitka-project: --include-raw-dir={MAIN_DIRECTORY}/runtime/=./runtime/
# 体积裁剪（ADR-0164）：qt6pdf 仅被 imageformats/qpdf 插件引用（项目无 PDF 支持）；
# PIL 的 AVIF 解码器不在输入后缀白名单内，AvifImagePlugin 对缺失 _avif 有 ImportError 兜底。
# 插件族粒度：--noinclude-dlls 用 fnmatch 匹配 dist 内目标路径，故写 *xxx.dll。
# nuitka-project: --noinclude-dlls=*qpdf.dll
# nuitka-project: --noinclude-dlls=*qt6pdf.dll
# 平台插件只保留 windows（真实桌面）与 offscreen（--test/CI 离屏）：direct2d/minimal 是可选 QPA 插件。
# nuitka-project: --noinclude-dlls=*qdirect2d.dll
# nuitka-project: --noinclude-dlls=*qminimal.dll
# nuitka-project: --nofollow-import-to=PIL._avif
# 体积裁剪（ADR-0164）：样式固定 Fusion（内建），不加载 styles 插件族；应用无网络功能，排除 tls 后端。
# nuitka-project: --noinclude-qt-plugins=styles
# nuitka-project: --noinclude-qt-plugins=tls
# PE 版本资源（ADR-0165）：此前 exe 的 FileVersion/CompanyName 等全空。
# CI 按 tag 覆盖 file-version / product-version 两行（见 .github/workflows/win-release-gitea.yml）。
# nuitka-project: --company-name=mwtjc
# nuitka-project: --product-name="GIF Node Studio"
# nuitka-project: --file-description="GIF Node Studio"
# nuitka-project: --file-version=0.0.0.0
# nuitka-project: --product-version=0.0.0.0
# nuitka-project: --copyright="Copyright (c) 2026 mwtjc"

# pyelk 用 importlib 动态加载 `pyelk.algorithms.<算法>.provider`（execution/providers.py
# 里的算法表），静态分析看不见 —— 不整包包含的话，冻结后布局 worker 直接报
# `No module named 'pyelk.algorithms.layered.provider'`（v0.8.20 安装版实测）。
# `--include-package-data` 同时把 `pyelk/_licenses/` 的 NOTICE 带进安装包。
# nuitka-project: --include-package=pyelk
# nuitka-project: --include-package-data=pyelk
# nuitka-project: --windows-icon-from-ico={MAIN_DIRECTORY}/../../build_src/ico/app_icon.ico

from gif_node_studio import main

# Nuitka: register PyAV's runtime-cimport modules (see _nuitka_av_shim.py).
from gif_node_studio import _nuitka_av_shim  # noqa: F401

# 入口守卫：``py-visactor-elk`` 用 ``multiprocessing`` 的 spawn 起布局 worker，
# 子进程会以 ``__mp_main__`` 重新执行本模块的顶层代码——没有守卫就会在子进程里
# 再启一次 GUI（ADR-0152 的 ELK 布局依赖这一点）。
if __name__ == "__main__":
    raise SystemExit(main())


