# 发行打包：需随程序携带的 ImageMagick 运行时

> 原文档章节：`TECHNICAL.md` §13。

Wand 通过 ctypes 绑定 MagickWand/MagickCore 动态库，因此**发行包必须包含 ImageMagick 运行时文件**（`magick.exe` CLI 不需要）。运行时目录约定为程序根目录下 `runtime/imagemagick/`：开发时 = 项目根 `runtime/imagemagick/`，打包后 = exe 所在目录的 `runtime/imagemagick/`。以本机 `<programs-dir>\ImageMagick-7.1.1-Q16-HDRI`（约 59 MB）为例，拷贝以下内容到该目录；启动时 `configure_imagemagick()` 按 `MAGICK_HOME` → `runtime/imagemagick/` → PATH 的顺序自动发现：

| 类别 | 文件 | 说明 |
|---|---|---|
| 核心 DLL | `CORE_RL_MagickCore_.dll`、`CORE_RL_MagickWand_.dll` | Wand 绑定目标（名称随版本/Q 深度变化，如 `MagickCore-7.Q16-HDRI-*.dll`） |
| 依赖 DLL | `CORE_RL_*.dll`（zlib/png/jpeg-turbo/lcms/xml/tiff/webp/freetype 等全部） | MagickCore 的编解码与图像库依赖 |
| 编解码模块 | `modules/coders/IM_MOD_RL_*.dll`（至少 PNG、GIF） | 按需格式的 coder；建议整目录拷贝（约 6 MB） |
| 滤镜模块 | `modules/filters/FILTER_*.dll` | resize/锐化等滤镜模块 |
| 配置 XML | `colors.xml`、`configure.xml`、`delegates.xml`、`english.xml`、`locale.xml`、`log.xml`、`policy.xml`、`thresholds.xml`、`type.xml`、`type-ghostscript.xml`、`sRGB.icc` | 颜色名/策略/类型定义；`MAGICK_CONFIGURE_PATH` 指向该目录 |
| VC 运行库 | `msvcp140*.dll`、`vcruntime140*.dll`、`vcomp140.dll`、`mfc140u.dll` | 目标机缺 VC++ 2015–2022 运行库时需携带 |

最小可用集合（只做 PNG/GIF 读写）≈ 核心 DLL + zlib/png 依赖 + `IM_MOD_RL_png_`/`IM_MOD_RL_gif_` + 配置 XML + VC 运行库；建议直接整目录拷贝（剔除 `magick.exe`、`uninstall*`、`ChangeLog*`、`index.html`、`images/` 等非运行文件）。

启动时 `configure_imagemagick()` 会设置：`MAGICK_HOME`、`MAGICK_CONFIGURE_PATH`（配置 XML）、`MAGICK_MODULE_PATH`（modules/）、`PATH`（VC 运行库与依赖 DLL 解析）。wand 0.7 的 ctypes 加载器只认 `MAGICK_HOME`（和 `WAND_MAGICK_LIBRARY_SUFFIX`）；旧文档提到的 `WAND_MAGICK_LIBRARY_PATH` 为无效变量，已移除。

## CI（GitHub Actions）获取 portable 运行时

官方 Windows portable 包发布在 GitHub Releases（`.7z` 格式；旧的 `imagemagick.org/archive/binaries/` 已下线）。Windows runner 预装 7-Zip，钉版本下载解压到 `runtime/imagemagick/` 并设 `MAGICK_HOME`：

```bash
curl -sL -o im.7z https://github.com/ImageMagick/ImageMagick/releases/download/7.1.2-29/ImageMagick-7.1.2-29-portable-Q16-HDRI-x64.7z
7z x -y -oruntime im.7z    # 解压出 runtime/ImageMagick-*/ 版本目录
IM_DIR=$(find runtime -maxdepth 2 -name 'CORE_RL_MagickWand*.dll' -printf '%h\n' | head -1)
echo "MAGICK_HOME=$IM_DIR" >> "$GITHUB_ENV"
```

> 判据与 `imagemagick._has_magick_library` 一致（找到含 `CORE_RL_MagickWand*.dll` 的目录）。
> Nuitka 打包时用 `--include-data-files` 把 `runtime/imagemagick/` 一并放入发行目录，使 exe 旁即为运行时目录。

## Nuitka standalone 打包（2026-08 修正：exe 启动报错排查）

构建命令（配置写在 `src/anime_gif_node_studio/__main__.py` 的 `# nuitka-project:` 指令里）：

```bash
uv run nuitka .\src\anime_gif_node_studio
```

即 `--mode=standalone --output-dir=dist --enable-plugin=pyside6,upx`，外加两个关键修正：

1. **`--include-module=PySide6.QtSvg`**：NodeGraphQt 经 `Qt.py`（qt_py shim）使用 QtSvg，
   Qt.py 用 `__import__("PySide6.QtSvg")` **动态导入**，Nuitka 静态分析看不到 → standalone 包缺
   `PySide6/QtSvg.pyd`（但 qt6svg.dll 与 qsvg 插件都在）→ 启动报
   `ImportError: cannot import name 'QtSvg' from 'Qt' (…dist\Qt.py)`（来自
   `NodeGraphQt/qgraphics/node_svg.py` 第 4 行 `from Qt import QtCore, QtGui, QtSvg, QtWidgets`）。
   注意：Nuitka standalone 的导入是**封闭世界**——编译期未注册的模块运行时不可导入，
   把 QtSvg.pyd 事后拷进 dist **无效**，必须在编译期注册。

2. **`_nuitka_av_shim.py`**（`__main__.py` 中 import）：PyAV 的 Python 模块是 Cython 编译的
   `.pyd`，它们在**运行时**才 `import av.utils` 等 cimport 伙伴模块（如 av/stream.pyd 解析
   cimport 符号），而这些模块没有任何静态导入者 → Nuitka 不注册 → 启动报
   `ModuleNotFoundError: No module named 'av.utils'`。shim 把 17 个运行时模块显式静态导入
   （集合由差分 `import av` 后 `sys.modules` 与包内静态导入语句算出，脚本见
   `<workspace>\nuitka-qt-repro\av_dynamic.py`）。**不能用 `--include-package=av` 替代**：
   它会重复包含已静态导入的 `av.codec.context`，在 Nuitka 4.1.3 触发
   `AssertionError: av.codec.context`（ModuleNodes.py avoid_duplicates，Nuitka 自身的 bug）。
   升级 PyAV 后若出现新的 `No module named 'av.xxx'`，重跑差分脚本扩充 shim 即可。

验证：`dist/anime_gif_node_studio.dist\anime_gif_node_studio.exe` 应能启动
（`QT_QPA_PLATFORM=offscreen` 下存活超过数秒即通过导入阶段；修复前 1 秒内退出并打印 traceback）。
