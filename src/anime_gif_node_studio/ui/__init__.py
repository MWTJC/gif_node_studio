"""ui：UI 适配层。

按职责分文件（2026-08 代码整理，见关键 ADR-0082）：

- ``ui.py`` —— `MainWindow` 组合类（实例状态 + 六个职责 mixin 汇总 +
  `__init__` 信号接线）。
- ``main_window_menus.py`` / ``main_window_node.py`` / ``main_window_view.py`` /
  ``main_window_execution.py`` / ``main_window_preview.py`` /
  ``main_window_session.py`` —— MainWindow 六个职责 mixin。
- ``session.py`` —— 节点方案存档保存 / 旧存档兼容清洗。
- ``widgets.py`` —— 节点说明面板 / 节点库按钮 / 底部状态栏。
- ``theme.py`` —— 全局主题应用（apply_theme）。
- ``actions.py`` —— 动作定义唯一登记处（菜单/工具栏共用）。
- ``settings_manager.py`` —— 设置管理器（QSettings）与设置对话框。
- ``hotkeys/`` —— 画布右键菜单/顶栏共用的 graph 级功能函数。
"""
