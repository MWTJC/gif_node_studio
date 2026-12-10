# 第三方组件与许可（THIRD_PARTY_NOTICES）

本项目自身以 [MIT](LICENSE) 发布。以下组件**原样**（未修改）随项目使用或随安装包分发，
各自遵循其自身许可；本文件满足这些许可的告知义务。

## Python 依赖

| 组件 | 版本 | 许可 |
|---|---|---|
| PySide6 / Qt（shiboken6） | 6.11.x | **LGPL-3.0-only** OR GPL-2.0-only OR GPL-3.0-only（本项目按 LGPL-3.0 使用） |
| NodeGraphQt | 0.6.44 | MIT |
| py-visactor-elk（`import pyelk`） | 0.1.4 | **MIT AND (EPL-2.0 OR GPL-3.0-or-later) AND Apache-2.0** |
| wand | 0.7.x | MIT |
| Pillow | 12.x | MIT-CMU |
| numpy | 2.x | BSD-3-Clause（并含 0BSD / MIT / Zlib / CC0 等内嵌组件） |
| av（PyAV） | 18.x | BSD-3-Clause |
| loguru | 0.7.x | MIT |
| platformdirs | 4.x | MIT |
| qtawesome | 1.x | MIT |
| looseversion | 1.x | Python Software Foundation License |
| pytest（仅开发） | 9.x | MIT |

## 随包分发的二进制（`runtime/`，由 `scripts/prepare_*_runtime.py` 从官方发行物解压，未修改）

| 组件 | 版本 | 许可 | 用途 |
|---|---|---|---|
| ImageMagick（动态库，经 Wand 绑定） | 官方式 | ImageMagick License（Apache-2.0 兼容） | 色彩量化 / 图像处理 |
| gifsicle | 1.96 | **GPL-2.0** | 「GIF 优化」节点 |
| gifski | 1.34.0 | **AGPL-3.0-or-later** | 「GIF 合成(gifski)」节点 |

## 合规说明

- **PySide6 / Qt（LGPL-3.0）**：安装包内 Qt 库以**动态库**形式单独分发且未修改，
  使用者可自行替换同名 DLL 以换用修改版 Qt（LGPL-3.0 §4 的替换要求）；Qt 源码见
  <https://download.qt.io/>，PySide6 源码见 <https://code.qt.io/cgit/pyside/pyside-setup.git/>。
- **py-visactor-elk（EPL-2.0）**：本项目**未修改**其任何文件，`pyelk/` 目录内容与 PyPI
  `py-visactor-elk==0.1.4` 发行物一致；EPL-2.0 覆盖部分（ELK 移植代码）的源码可从
  <https://pypi.org/project/py-visactor-elk/0.1.4/> 或其上游仓库取得。若本项目的使用者
  修改了这些 EPL 文件，修改部分须以 EPL-2.0 公开。
- **gifski（AGPL-3.0）** 与 **gifsicle（GPL-2.0）**：均以**独立可执行程序**随包分发，
  通过子进程调用（未静态/动态链接进本项目代码），属聚合分发；对应源码见
  <https://github.com/ImageOptim/gifski> 与 <https://github.com/kohler/gifsicle>。
  若本项目被修改为把它们的代码链接进自身，则本项目整体须遵循相应 copyleft 许可。
- 由于本项目以 MIT 发布，随包分发的 GPL/AGPL 可执行程序不改变本项目其余部分的许可；
  再分发安装包时请保留本文件与 `runtime/` 内各组件自带的许可文件。
