"""全局主题应用：Fusion 样式 + 设置中保存的颜色方案。"""

from __future__ import annotations

from .settings_manager import SettingsManager, apply_color_scheme


def apply_theme(app, settings: SettingsManager | None = None):
    """应用全局主题：Fusion 样式 + 设置中保存的颜色方案（默认深色）。

    主题由设置管理器提供（浅色/深色/跟随系统）；未传入设置管理器时
    按用户数据目录 settings.ini 读取（不存在时用默认「深色」）。
    """
    app.setStyle("Fusion")
    settings = settings if settings is not None else SettingsManager()
    apply_color_scheme(app, settings.theme())
