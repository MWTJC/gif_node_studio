<p align="center">
  <img src="build_src/ico/logo.gif" alt="GIF Node Studio" width="128">
</p>

<h1 align="center">GIF Node Studio</h1>

<p align="center">节点式 GIF 制作器：在节点画布上把视频 / 图片序列编排成 GIF、ICO 或 PNG 序列。</p>

- 技术栈：PySide6 · NodeGraphQt · PyAV（含进程内 FFmpeg 滤镜图）· Wand（ImageMagick）· Gifsicle · Pillow
- 数值端口（2026-12 新增）：素材输入节点输出宽 / 高 / 帧率，可接「数值常数 / 数值运算」节点，也可接入 GIF 合成的「帧率」输入端口（连线覆盖参数）
- 节点库检索与关键词（2026-12 新增）：左上角检索框按标题 + 检索关键词（同义词）过滤，Tab 聚焦、↑↓ 选择、Enter 添加（有唯一选中节点时自动连线并把新节点放到其右侧，Shift+Enter 只添加不连线）；节点新增「形态学运算」（9 种算法 + 结构元形状）、「高斯模糊」「锐化（USM）」「高反差保留」「曲线」，序列叠加新增混合模式下拉
- 命令行模式（2026-12 新增）：`--cli` 触发（默认打印 CLI 帮助后退出），CLI 下设 `--version`、`--catalog [PATH]`（导出节点目录 JSON，给大模型/脚本生成方案用）、`--solution <json>`、`--solutions <多个 json 或文件夹>`、必填 `--cache <目录>`；每个方案须含「输出到路径」节点（失败写 `logs/cli.log` 后继续下一个）；格式约定见 [docs/cli.md](docs/cli.md)。输出节点调整：「格式化 PNG 输出」改名「序列输出」，新增「输出到路径」，导出终端只输出「格式化清单」（ADR-0187~0190）；节点库分类默认全部折叠、不再记忆展开状态（ADR-0191）

![](./imgs/17fgR3.png)

## 快速开始

1. 从release下载安装包并安装本软件
2. 运行本软件
3. 如下图，鼠标点击左上角菜单栏： `文件` -> `导入预设` -> `logo`
4. <mark>**滚动鼠标滚轮，可缩放画布；按下鼠标滚轮期间，拖动鼠标，可拖动画布**</mark>
5. 找到画布右边的 `GIF 合成节点`，点击节点里的`▶`按键
6. 点击节点底部的 `导出…` 以保存生成物
7. 找到画布右边的 `ico 合成节点`，点击节点里的`▶`按键
8. 点击节点底部的 `导出…` 以保存生成物
9. 好了，你已经学会这个软件了，enjoy（雾

![](./imgs/录屏1.gif)


## Gallery

### 风格化

![](./imgs/风格化1.gif)

### 录屏优化

![](./imgs/录屏1.gif)
> 849*522 1.95MB 34s@9.5fps

## 节点易用性

核心操作都在「画布连线 + 参数面板」里完成；每个参数的取值与含义见
[节点清单](docs/nodes/README.md)。

### 画面裁剪

在 1:1 预览上直接拖红色裁剪线，可锁定纵横比；节点可放在处理链任意位置。

![](./imgs/KF5r85.png)

### 序列剃刀

![](./imgs/ZG6JyT.png)

### 序列截取

![](./imgs/JsDR9J.png)

### 帧滑条与 1:1 预览

![](./imgs/EVdfR8.gif)

### 平移滚动

![](./imgs/vo2JUc.png)
![](./imgs/rh7YNE.gif)
> 550*551 875KB 2s@24fps

### 超级键 / 颜色键抠像

![](./imgs/dLPSzc.png)

### 分析视图

![](./imgs/kqesTz.gif)

### 导出

![](./imgs/A78yYC.png)

## 文档

- [文档中心](docs/README.md)：架构、数据模型、节点约定、决策记录、测试与打包
- [节点清单](docs/nodes/README.md)：全部节点与参数说明
- [决策记录](docs/decisions/README.md)：架构决策（每条一个文件）
- 使用手册（`docs/guides/`，编写中）：概念篇与各配方图文教程


## 开发运行

### 环境要求

- Windows
- Python 3.11 + [uv](https://docs.astral.sh/uv/)（NodeGraphQt 在更高版本 Python 有 import 问题）
- ImageMagick 7 运行时（Wand 动态库绑定，不需要 `magick.exe` CLI；使用随包 `runtime/imagemagick/` 目录）
- gifsicle（1.96，请自行编译）（「GIF 优化」节点使用；随包 `runtime/gifsicle/` 目录）
- gifski（1.34.0，官方 Windows CLI，AGPL-3.0-or-later）（「GIF 合成(gifski)」节点使用；随包 `runtime/gifski/` 目录，运行 `scripts/prepare_gifski_runtime.py` 从官方 zip 解压）

### 从代码运行
```bash
# 安装环境
uv sync
# 生成资源包文件
uv run scripts/pack_rc.py
# 启动
$env:PYTHONPATH="src"
uv run src/gif_node_studio/__main__.py
```

运行时资产放入对应目录（或参照 `scripts/prepare_*_runtime.py`）：

- `src/gif_node_studio/runtime/imagemagick`
- `src/gif_node_studio/runtime/gifsicle`
- `src/gif_node_studio/runtime/gifski`

节点说明配图随 `src/gif_node_studio/data/help/` 入库（随 `data/` 整目录进发行包）：缺图或坏图只是不出图（`logs/app.log` 记一条 warning），不影响节点使用；要从设计源重渲染：`uv run python scripts/render_help_illustrations.py`（见 [docs/node-authoring-guide.md](docs/node-authoring-guide.md)）。

### 测试

```bash
uv run pytest -q
```

测试覆盖自检冒烟（`--test` 走与生产完全相同的初始化路径后自动退出）、预览 DPI 回归、启动画面探针等，详见 [docs/testing.md](docs/testing.md)。

## 许可

本项目以 **MIT** 发布（见 [LICENSE](LICENSE)）。

依赖与随包分发的第三方组件各有其自身许可——Qt/PySide6 按 LGPL-3.0、`py-visactor-elk`
含 EPL-2.0 部分、随包 CLI `gifsicle` 为 GPL-2.0、`gifski` 为 AGPL-3.0——它们的来源、
许可与合规说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
