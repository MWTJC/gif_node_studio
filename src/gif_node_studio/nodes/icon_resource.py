"""节点图标资源：分类主色映射 + 图标路径解析。

着底色+白形图标（Bforartists 式，见桌面图标设计技能案例）已在
``<workspace>/_icon_proto`` 生成，SVG 产物复制到
``runtime/icons/<kind>.svg``（与 runtime/gifsicle 等并列的只读程序资源）。
本模块提供：
- ``CATEGORY_COLORS`` —— NodeCategory → 主色（用于节点标题栏左缘分类色条）；
- ``node_icon_path(kind)`` —— 解析某稳定 kind 的图标 SVG 路径；
- ``category_color(category)`` —— 分类主色转 (r,g,b)，供 QPainter 绘制。

图标管线（设计令牌/形素词表/像素 lint）详见 desktop-app-icon-design 技能。
"""

from __future__ import annotations

from pathlib import Path

from ..core.paths import app_root_dir
from .definitions import NodeCategory

# 分类主色（Material 400 系，深色节点图上可辨；与图标底板压暗色同源）。
CATEGORY_COLORS: dict[NodeCategory, str] = {
    NodeCategory.INPUT: "#66BB6A",
    NodeCategory.PREFORMAT: "#26C6DA",
    NodeCategory.FORMAT: "#4DB6AC",
    NodeCategory.PROCESS: "#42A5F5",
    NodeCategory.SEQUENCE: "#AB47BC",
    NodeCategory.MOTION: "#FFA726",
    NodeCategory.CHANNEL: "#EC407A",
    NodeCategory.OUTPUT: "#EF5350",
    NodeCategory.ANALYSIS: "#FFCA28",
    NodeCategory.BACKDROP: "#90A4AE",
}


def icons_dir() -> Path:
    """图标目录：``runtime/icons``（与 runtime/imagemagick、runtime/gifsicle 并列）。"""
    return app_root_dir() / "runtime" / "icons"


# 图标文件名 → 稳定节点 kind 的别名表。
# 图标集在 _icon_proto 生成时用了展示名/旧 kind（gif_compose、icon_compose、
# aspect_ratio、color_depth、resolution_view、optimize_analysis、ico_analysis），
# 与注册表稳定 kind（gif_export、ico_compose、aspect_squeeze、dither、
# res1to1_view、gif_analysis_view、ico_analysis_view）不完全一致。此处做一次
# 显式映射（不改动已生成的 SVG 文件，避免与生成器解耦）；未来若生成器改用
# 注册表 kind 命名，映射退化为无操作。
_KIND_ALIASES: dict[str, str] = {
    "aspect_squeeze": "aspect_ratio",
    "ico_compose": "icon_compose",
    "gif_export": "gif_compose",
    "dither": "color_depth",
    "res1to1_view": "resolution_view",
    "gif_analysis_view": "optimize_analysis",
    "ico_analysis_view": "ico_analysis",
}


def node_icon_path(kind: str) -> Path:
    """解析某 kind 的图标路径（首选 PNG；缺失时调用方按 .exists() 回退）。

    注意：QPixmap 无法渲染本项目 SVG（Qt 的 qsvg 作图插件对细 stroke/填充
    处理不可靠，实测载入后全透明），故运行时统一用 QSvgRenderer 预渲染的 PNG。
    """
    return icons_dir() / f"{kind}.png"


def category_color(category: NodeCategory) -> tuple[int, int, int]:
    """分类主色转 (r,g,b)，供标题栏分类色条 QPainter 绘制。"""
    hexc = CATEGORY_COLORS.get(category, "#90A4AE")
    return tuple(int(hexc[i : i + 2], 16) for i in (1, 3, 5))
