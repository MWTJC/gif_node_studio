"""设置管理器（QSettings，软件根目录 settings.ini）与设置对话框回归测试。

- SettingsManager：INI 文件落盘、默认值（深色主题/曲线连线/网格线背景）、
  读写往返、重置；非法值回退默认。
- MainWindow：启动时按设置恢复连线样式/背景网格；工具栏切换后自动保存；
  提供「设置」按钮；open_settings 弹出 SettingsDialog。
- SettingsDialog：固定尺寸；QTabWidget 含「设置」/「关于」两页；颜色主题
  下拉 [浅色, 深色, 跟随系统]；「重置设置」恢复默认并发出 reset_requested。
- apply_theme / apply_color_scheme：主题映射到 Qt ColorScheme。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtWidgets


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app
    app.processEvents()


def make_settings(tmp_path):
    from anime_gif_node_studio.settings_manager import SettingsManager

    return SettingsManager(str(tmp_path / "settings.ini"))


def make_window(tmp_path, settings=None):
    from anime_gif_node_studio.settings_manager import SettingsManager
    from anime_gif_node_studio.ui import MainWindow

    return MainWindow(
        workspace=str(tmp_path),
        settings=settings or SettingsManager(str(tmp_path / "settings.ini")),
    )


# ---------------------------------------------------------------------------
# SettingsManager
# ---------------------------------------------------------------------------


def test_settings_manager_defaults_and_file(tmp_path):
    """默认设置 = 深色主题 + 曲线连线 + 网格线背景；文件落在指定路径（软件根目录语义）。"""
    settings = make_settings(tmp_path)
    assert settings.theme() == "dark"
    assert settings.pipe_style() == 1   # PipeLayoutEnum.CURVED
    assert settings.grid_mode() == 2    # ViewerEnum.GRID_DISPLAY_LINES
    # 尚未写入任何值时文件可不存在（QSettings 惰性创建）。
    assert settings.path == tmp_path / "settings.ini"


def test_settings_manager_round_trip(tmp_path):
    settings = make_settings(tmp_path)
    settings.set_theme("light")
    settings.set_pipe_style(0)   # straight
    settings.set_grid_mode(0)    # none
    assert settings.theme() == "light"
    assert settings.pipe_style() == 0
    assert settings.grid_mode() == 0
    # 落盘：重新构造一个管理器读取同一文件（模拟重启）。
    reloaded = make_settings(tmp_path)
    assert reloaded.theme() == "light"
    assert reloaded.pipe_style() == 0
    assert reloaded.grid_mode() == 0


def test_settings_manager_invalid_values_fall_back(tmp_path):
    settings = make_settings(tmp_path)
    settings.set("ui/theme", "neon")
    settings.set("view/pipe_style", "abc")
    assert settings.theme() == "dark"      # 非法主题回退默认
    assert settings.pipe_style() == 1      # 非法连线样式回退默认
    with pytest.raises(ValueError):
        settings.set_theme("neon")


def test_settings_manager_reset(tmp_path):
    settings = make_settings(tmp_path)
    settings.set_theme("light")
    settings.set_pipe_style(0)
    settings.set_grid_mode(0)
    settings.reset()
    assert settings.theme() == "dark"
    assert settings.pipe_style() == 1
    assert settings.grid_mode() == 2
    reloaded = make_settings(tmp_path)
    assert reloaded.theme() == "dark" and reloaded.pipe_style() == 1 and reloaded.grid_mode() == 2


def test_setting_groups_are_single_source():
    """设置组（SettingGroup）：下拉选项/默认值/载荷/兼容别名全部由组派生。

    新增或改名设置项只改 THEME / ALPHA_BG 组定义一处——choices、value_set、
    默认值、apply 载荷与旧别名（THEME_LIGHT 等）均从组派生，不存在平行常量。
    """
    from anime_gif_node_studio import settings_manager as sm
    from PySide6 import QtGui

    # 下拉选项（标签, 存储值）按声明顺序。
    assert sm.THEME.choices == (
        ("浅色", "light"), ("深色", "dark"), ("跟随系统", "system"),
    )
    assert sm.ALPHA_BG.choices == (("绿幕色", "#00FF00"), ("品红色", "magenta"))
    # 默认值落在合法取值集合内。
    assert sm.THEME.default == "dark" and sm.THEME.default in sm.THEME.value_set
    assert sm.ALPHA_BG.default == "#00FF00" and sm.ALPHA_BG.default in sm.ALPHA_BG.value_set
    # 存储值 → Qt 载荷映射在组内（apply_color_scheme 不再维护平行字典）。
    assert sm.THEME.payload_of("light") is QtGui.Qt.ColorScheme.Light
    assert sm.THEME.payload_of("system") is QtGui.Qt.ColorScheme.Unknown
    # 兼容别名由组派生，与组一致（非平行定义）。
    assert sm.THEME_LIGHT == sm.THEME.value_of("浅色")
    assert sm.THEME_DARK == sm.THEME.value_of("深色")
    assert sm.THEME_SYSTEM == sm.THEME.value_of("跟随系统")
    assert sm.ALPHA_BG_GREEN == sm.ALPHA_BG.value_of("绿幕色")
    assert sm.ALPHA_BG_MAGENTA == sm.ALPHA_BG.value_of("品红色")
    # 漂移保护：默认值不在选项内 → 构造即报错。
    with pytest.raises(ValueError):
        sm.SettingGroup("bogus", (sm.SettingOption("甲", "a"),), default="不存在的值")


# ---------------------------------------------------------------------------
# 应用函数
# ---------------------------------------------------------------------------


def test_apply_color_scheme_mapping(qapp, monkeypatch, tmp_path):
    from anime_gif_node_studio import settings_manager as sm

    calls = []

    def spy(app, theme):
        calls.append(theme)

    monkeypatch.setattr(sm, "apply_color_scheme", spy)
    sm.apply_color_scheme(qapp, sm.THEME_LIGHT)
    sm.apply_color_scheme(qapp, sm.THEME_DARK)
    sm.apply_color_scheme(qapp, sm.THEME_SYSTEM)
    assert calls == ["light", "dark", "system"]


def test_apply_theme_reads_settings(qapp, monkeypatch, tmp_path):
    import anime_gif_node_studio.ui as ui_module
    from anime_gif_node_studio.ui import apply_theme

    settings = make_settings(tmp_path)
    settings.set_theme("light")

    applied = []

    def spy(app, theme):
        applied.append(theme)

    monkeypatch.setattr(ui_module, "apply_color_scheme", spy)
    apply_theme(qapp, settings)
    assert applied == ["light"]
    assert qapp.style().objectName().lower() == "fusion"


# ---------------------------------------------------------------------------
# MainWindow：启动恢复 + 工具栏切换自动保存
# ---------------------------------------------------------------------------


def test_mainwindow_applies_saved_view_settings(tmp_path):
    """启动时按设置恢复连线样式/背景网格（默认：曲线 + 网格线）。"""
    settings = make_settings(tmp_path)
    settings.set_pipe_style(0)   # straight
    settings.set_grid_mode(1)    # dots
    window = make_window(tmp_path, settings)
    try:
        assert window.graph.pipe_style() == 0
        assert window.graph.scene().grid_mode == 1
    finally:
        window.worker.shutdown()


def test_mainwindow_default_view_settings(tmp_path):
    """无设置文件时使用默认值：曲线连线 + 网格线背景。"""
    window = make_window(tmp_path)
    try:
        from NodeGraphQt.constants import PipeLayoutEnum, ViewerEnum

        assert window.graph.pipe_style() == PipeLayoutEnum.CURVED.value
        assert window.graph.scene().grid_mode == ViewerEnum.GRID_DISPLAY_LINES.value
    finally:
        window.worker.shutdown()


def test_toggle_actions_persist_to_settings(qapp, tmp_path):
    """工具栏「连线样式」「背景网格」切换后自动保存（设置界面不可见）。"""
    settings = make_settings(tmp_path)
    window = make_window(tmp_path, settings)
    try:
        before_pipe = settings.pipe_style()
        window.toggle_pipe_style()
        after_pipe = settings.pipe_style()
        assert after_pipe != before_pipe
        assert after_pipe == window.graph.pipe_style()

        before_grid = settings.grid_mode()
        window.toggle_grid_mode()
        after_grid = settings.grid_mode()
        assert after_grid != before_grid
        assert after_grid == window.graph.scene().grid_mode
    finally:
        window.worker.shutdown()


def test_toolbar_has_settings_button(qapp, tmp_path):
    window = make_window(tmp_path)
    try:
        assert window.settings_action.text() == "设置"
        assert window.settings_action.isEnabled()
    finally:
        window.worker.shutdown()


def test_apply_view_settings(qapp, tmp_path):
    """重置设置后重应用连线/网格（open_settings 的连接目标）。"""
    settings = make_settings(tmp_path)
    window = make_window(tmp_path, settings)
    try:
        settings.set_pipe_style(0)
        settings.set_grid_mode(0)
        window._apply_view_settings()
        assert window.graph.pipe_style() == 0
        assert window.graph.scene().grid_mode == 0
    finally:
        window.worker.shutdown()


# ---------------------------------------------------------------------------
# SettingsDialog
# ---------------------------------------------------------------------------


def test_settings_dialog_layout(qapp, tmp_path):
    """固定尺寸；QTabWidget 含「设置」「关于」两页；主题下拉 [浅色, 深色, 跟随系统]。"""
    from anime_gif_node_studio.settings_manager import SettingsDialog, SettingsManager

    settings = SettingsManager(str(tmp_path / "settings.ini"))
    dialog = SettingsDialog(settings)
    try:
        assert dialog.windowTitle() == "设置"
        assert dialog.isModal()
        assert dialog.width() == SettingsDialog.DIALOG_WIDTH
        assert dialog.height() == SettingsDialog.DIALOG_HEIGHT
        assert dialog.maximumWidth() == dialog.minimumWidth() == SettingsDialog.DIALOG_WIDTH

        tabs = dialog.findChild(QtWidgets.QTabWidget)
        assert tabs is not None
        assert tabs.count() == 2
        assert [tabs.tabText(i) for i in range(tabs.count())] == ["设置", "关于"]

        combo = dialog.theme_combo
        assert [combo.itemText(i) for i in range(combo.count())] == ["浅色", "深色", "跟随系统"]
        assert [combo.itemData(i) for i in range(combo.count())] == ["light", "dark", "system"]
        # 默认（未保存任何主题）→ 深色。
        assert combo.currentData() == "dark"
        # 关于页包含设置文件位置与程序名。
        about = tabs.widget(1)
        assert "Anime GIF Node Studio" in about.findChild(QtWidgets.QLabel).text()
        texts = " ".join(label.text() for label in about.findChildren(QtWidgets.QLabel))
        assert "settings.ini" in texts
    finally:
        dialog.close()


def test_settings_dialog_theme_change_applies_and_saves(qapp, monkeypatch, tmp_path):
    """切换主题下拉 → 立即保存到设置并应用颜色方案（浅色/深色/跟随系统）。"""
    from anime_gif_node_studio import settings_manager as sm
    from anime_gif_node_studio.settings_manager import SettingsDialog, SettingsManager

    settings = SettingsManager(str(tmp_path / "settings.ini"))
    applied = []
    monkeypatch.setattr(sm, "apply_color_scheme", lambda app, theme: applied.append(theme))

    dialog = SettingsDialog(settings)
    try:
        dialog.theme_combo.setCurrentText("浅色")
        assert settings.theme() == "light"
        assert applied[-1] == "light"

        dialog.theme_combo.setCurrentText("跟随系统")
        assert settings.theme() == "system"
        assert applied[-1] == "system"

        dialog.theme_combo.setCurrentText("深色")
        assert settings.theme() == "dark"
        assert applied[-1] == "dark"
    finally:
        dialog.close()


def test_settings_dialog_reset(qapp, tmp_path):
    """「重置设置」：恢复默认（深色/曲线/网格线）、同步下拉、发出 reset_requested。"""
    from anime_gif_node_studio.settings_manager import SettingsDialog, SettingsManager

    settings = SettingsManager(str(tmp_path / "settings.ini"))
    settings.set_theme("light")
    settings.set_pipe_style(0)
    settings.set_grid_mode(0)

    dialog = SettingsDialog(settings)
    emitted = []
    dialog.reset_requested.connect(lambda: emitted.append(True))
    try:
        dialog.reset_button.click()
        assert settings.theme() == "dark"
        assert settings.pipe_style() == 1
        assert settings.grid_mode() == 2
        assert dialog.theme_combo.currentData() == "dark"
        assert emitted == [True]
    finally:
        dialog.close()
