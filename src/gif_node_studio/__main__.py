# nuitka-project: --mode=standalone
# nuitka-project: --windows-console-mode=attach
# nuitka-project: --output-dir=dist
# nuitka-project: --enable-plugin=pyside6,upx
# nuitka-project: --include-module=PySide6.QtSvg
# nuitka-project: --include-data-dir={MAIN_DIRECTORY}/data/=./data/
# nuitka-project: --include-data-dir={MAIN_DIRECTORY}/node_presets/=./node_presets/
# nuitka-project: --include-raw-dir={MAIN_DIRECTORY}/runtime/=./runtime/
# nuitka-project: --include-data-files={MAIN_DIRECTORY}/img_resource_rc.py=./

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


