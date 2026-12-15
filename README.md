# GIF Node Studio

节点式 GIF 制作器：在节点画布上把视频 / 图片序列编排成 GIF、ICO 或 PNG 序列。

- 技术栈：PySide6 · NodeGraphQt · PyAV（含进程内 FFmpeg 滤镜图）· Wand（ImageMagick）· Gifsicle · Pillow

〔图片占位：主界面总览——标注 ① 节点库 ② 节点画布 ③ 节点参数面板 ④ 预览区 ⑤ 运行 / 导出〕

## Gallery

### 风格化

〔图片占位：风格化示例 GIF 1（建议保留循环效果）〕

〔图片占位：风格化示例 GIF 2〕

### 录屏优化

〔图片占位：录屏优化前后对照 GIF（图注：尺寸 / 时长 / 帧速 / 体积）〕

## 节点易用性

核心操作都在「画布连线 + 参数面板」里完成；每个参数的取值与含义见
[节点清单](docs/node-list.md)。

### 画面裁剪

在 1:1 预览上直接拖红色裁剪线，可锁定纵横比；节点可放在处理链任意位置。

〔图片占位：画面裁剪交互截图 / 动图（裁剪线拖拽 + 纵横比锁定）〕

### 序列剃刀

胶片条双手柄拖拽切割，实时预览切割处两侧帧。

〔图片占位：序列剃刀交互截图 / 动图（胶片条 + 剃刀线 + 两侧帧预览）〕

### 帧滑条与 1:1 预览

序列节点带帧滑条逐帧查看；1:1 预览支持透明棋盘格检查。

〔图片占位：帧滑条 + 1:1 透明背景预览截图〕

### 平移滚动

无缝循环位移，可选速度曲线与插值方式。

〔图片占位：平移滚动预览截图 / 动图〕

### 超级键 / 颜色键抠像

选取背景色一键抠像；「边缘腐蚀 px」清掉抠像后残留的背景色描边。

〔图片占位：抠像前后对照 GIF（边缘腐蚀 0 vs 2 px）〕

### 分析视图

GIF 调色板、存储帧视图、伪影热力图等分析节点直接输出可视化结果。

〔图片占位：调色板查看 / 伪影热力图截图〕

### 导出

GIF 合成（wand / FFmpeg / gifski 三种后端）、GIF 优化、WebP / APNG、ICO 合成、PNG 序列导出，均带「导出…」按钮。

〔图片占位：导出节点 / 导出结果截图〕

## 快速开始

1. 从左侧节点库创建节点（输入 / 预格式化 / 格式化 / 序列处理 / 画面处理 / 动效处理 / 通道处理 / 输出 / 分析）。
2. 按端口颜色连线：橙色为「格式化清单」，蓝色为「序列图片」。
3. 单击节点，在右侧「节点参数」面板编辑参数。
4. 点击「运行至此节点」执行，或开启「自动模式」让修改自动触发重跑。
5. 输出节点带「导出…」按钮，直接保存结果文件。

节点方案可通过「保存预设 / 读取预设」存档与恢复（NodeGraphQt JSON）；菜单栏
「文件 → 导入预设」可增量导入 `node_presets/` 目录中的全部预设。

〔图片占位（可选）：节点连线 / 自动模式操作演示动图〕

## 文档

- [文档中心](docs/README.md)：架构、数据模型、节点约定、决策记录、测试与打包
- [节点清单](docs/node-list.md)：全部节点与参数说明
- [决策记录](docs/decisions/README.md)：架构决策（每条一个文件）
- 使用手册（`docs/guides/`，编写中）：概念篇与各配方图文教程

## 环境要求

- Windows
- Python 3.11 + [uv](https://docs.astral.sh/uv/)（NodeGraphQt 在更高版本 Python 有 import 问题）
- ImageMagick 7 运行时（Wand 动态库绑定，不需要 `magick.exe` CLI；使用随包 `runtime/imagemagick/` 目录）
- gifsicle（1.96，请自行编译）（「GIF 优化」节点使用；随包 `runtime/gifsicle/` 目录）
- gifski（1.34.0，官方 Windows CLI，AGPL-3.0-or-later）（「GIF 合成(gifski)」节点使用；随包 `runtime/gifski/` 目录，运行 `scripts/prepare_gifski_runtime.py` 从官方 zip 解压）

## 开发运行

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

## 测试

```bash
uv run pytest -q
```

测试覆盖自检冒烟（`--test` 走与生产完全相同的初始化路径后自动退出）、预览 DPI 回归、启动画面探针等，详见 [docs/testing.md](docs/testing.md)。

## 许可

本项目以 **MIT** 发布（见 [LICENSE](LICENSE)）。

依赖与随包分发的第三方组件各有其自身许可——Qt/PySide6 按 LGPL-3.0、`py-visactor-elk`
含 EPL-2.0 部分、随包 CLI `gifsicle` 为 GPL-2.0、`gifski` 为 AGPL-3.0——它们的来源、
许可与合规说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
