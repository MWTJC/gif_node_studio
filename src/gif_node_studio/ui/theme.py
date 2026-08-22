"""全局主题应用：Fusion 样式 + 设置中保存的颜色方案。"""

from __future__ import annotations

from .settings_manager import SettingsManager, apply_color_scheme


def apply_theme(app, settings: SettingsManager | None = None):
    """应用全局主题：Fusion 样式 + 深色颜色方案（固定，ADR-0100）。

    主题固定为深色（暂无细化亮色主题的计划），不再读取设置；未传入设置
    管理器时按默认构造（设置文件位置不影响主题）。
    """
    app.setStyle("Fusion")
    settings = settings if settings is not None else SettingsManager()
    apply_color_scheme(app, settings.theme())
