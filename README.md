# GIF Node Studio

节点式 GIF 制作器：在节点画布上把视频 / 图片序列编排成 GIF、ICO 或 PNG 序列。

![logo.gif](build_src/ico/logo.gif)

主要使用下面的技术：
- PySide6
- NodeGraphQt
- PyAV（含进程内 FFmpeg 滤镜图）
- Wand（ImageMagick）
- Gifsicle
- Pillow

## 例子
### 风格化

<img alt="风格化1.gif" height="200" src="docs/imgs/%E9%A3%8E%E6%A0%BC%E5%8C%961.gif"/>

<img alt="风格化2.gif" height="200" src="docs/imgs/%E9%A3%8E%E6%A0%BC%E5%8C%962.gif"/>

### 录屏优化
<center>
    <img src="docs/imgs/%E5%BD%95%E5%B1%8F1.gif" alt="录屏1.gif">
    <br>
    <div>849*522 1.95MB</div>
</center>

## 特性

- **节点式工作流**：输入 → 截取 → 格式化 → 处理（含画面裁剪等）→ 输出，按端口颜色连线（橙色 = 格式化清单，蓝色 = 序列图片）
- **多种输入**：视频（PyAV 流式解码）、连续编号图片序列、GIF、ICO（解码为从大到小的 PNG 清单）、空白 / 渐变序列
- **可视化裁剪**：序列级画面裁剪节点，在 1:1 预览图（框 = 素材像素尺寸，跟随图片）上直接拖拽裁剪框，支持纵横比锁定，可放在处理链任意位置
- **丰富处理节点**：时间 / 帧位截取、序列往复 / 抽帧 / 长度统一、序列相加 / 序列叠加（层叠合成，含「不缩放」策略）、帧冻结（首/末帧定格延长）、**序列剃刀**（胶片条拖拽剃刀线切割，实时预览切割处两侧帧）、亮度 / 饱和度 / 对比度 / 二值化 / 灰度化 / 反相 / **色阶**（黑白场 + 伽马 + 输出区间，把两端浅灰压实）、**色相/饱和度**（PS 式：全图或按目标色域/取色器，取代原「色相调整」）、旋转、纵横比挤压、**百分比缩放**（单序列输入，用户定义缩放 % + 缩放算法）、颜色量化（ImageMagick 原生）、**半调网点**（调幅网屏，输出纯黑白——丝印 / 铜层类制版图稿）、帧差静止保持（录屏 → GIF 时域去噪）、通道分离 / 合并、超级键抠像、**颜色键抠像**（容差自控 + 羽化，滤色逻辑与超级键不同）、平移滚动动效、**空间域清理**（保边平滑 / 中值去斑 / 形态学清理 / 像素放大——专治录屏转出 GIF 的振铃白边、软边与抖动杂色）
- **多种输出**：GIF 合成（wand 原样合成）、GIF 合成(FFmpeg)（PyAV 进程内 palettegen/paletteuse，编码时直接做帧优化）、GIF 合成(gifski)（每帧独立调色板 + 时域仿色，质量天花板，AGPL 随包 CLI）、GIF 优化（gifsicle）、WebP / APNG 动画导出（Pillow 内建）、ICO 合成、PNG 序列导出，均带「导出…」按钮直接保存
- **分析节点**：GIF 调色板、1:1 分辨率、GIF 优化形态、ICO 分辨率查看、伪影诊断（源侧伪影度量 + 伪影热力图）
- **自动模式**：修改参数或连线后自动重跑受影响链路；后台线程串行执行，可随时停止
- **缓存用量状态栏警告**：每次运行节点后统计缓存总用量，超过设置上限（自动清理无法压回）时状态栏显示**纯文本**警告（不使用 emoji/特殊符号——特殊字符会拖慢软件初始化）
- **自动保存**：设置管理器可设间隔（分钟，默认 10 开启、0 = 关闭）；方案有未保存更改时按间隔自动保存；正常退出自动清理自动保存文件，异常退出后下次启动弹窗提示恢复

完整节点清单与参数说明见 [docs/node-list.md](docs/node-list.md)。

## 环境要求

- Windows
- Python 3.11 + [uv](https://docs.astral.sh/uv/) （NodeGraphQt在更高版本python有import问题）
- ImageMagick 7 运行时（Wand 动态库绑定，不需要 `magick.exe` CLI；使用随包 `runtime/imagemagick/` 目录）
- gifsicle（1.96，请自行编译）（「GIF 优化」节点使用；随包 `runtime/gifsicle/` 目录）
- gifski（1.34.0，官方 Windows CLI，AGPL-3.0-or-later）（「GIF 合成(gifski)」节点使用；随包 `runtime/gifski/` 目录，运行 `scripts/prepare_gifski_runtime.py` 从官方 zip 解压）

## 开发运行
```bash
git clone
cd 进入
```
将imagemagick与gifsicle（1.96）与gifski-cli分别复制到  
`src\gif_node_studio\runtime\gifsicle`   
与  
`src\gif_node_studio\runtime\imagemagick` 
与
`src\gif_node_studio\runtime\gifski` 
（或者参照`scripts\prepare_imagemagick_runtime.py`与`scripts\prepare_gifsicle_runtime.py`与`scripts/prepare_gifski_runtime.py`）

```bash
# 安装环境
uv sync
# 生成资源包文件
uv run scripts/pack_rc.py
# 启动
$env:PYTHONPATH="src"
uv run src/gif_node_studio/__main__.py
```

## 基本使用

1. 从左侧节点库创建节点（按输入 / 预格式化 / 格式化 / 序列处理 / 画面处理 / 动效处理 / 通道处理 / 输出 / 分析分类）。
2. 按端口颜色连线：橙色为「格式化清单」，蓝色为「序列图片」。
3. 单击节点，在右侧「节点参数」面板编辑参数。
4. 点击「运行至此节点」执行，或开启「自动模式」让修改自动触发重跑。
5. 输出节点带「导出…」按钮，直接保存结果文件。

节点方案可通过「保存预设 / 读取预设」存档与恢复（NodeGraphQt JSON），菜单栏「文件 → 导入预设」可增量导入 `node_presets/` 目录中的全部预设。

## 文档

- [docs/ 文档中心](docs/README.md)：架构、数据模型、节点约定、决策记录、测试与打包
- [节点清单](docs/node-list.md)：全部节点与参数说明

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

