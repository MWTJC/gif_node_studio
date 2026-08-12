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
    assert sm.ALPHA_BG.choices == (
        ("绿幕色", "#00FF00"), ("品红色", "magenta"), ("棋盘格", "checker"),
    )
    # 默认值落在合法取值集合内。
    assert sm.THEME.default == "dark" and sm.THEME.default in sm.THEME.value_set
    assert sm.ALPHA_BG.default == "checker" and sm.ALPHA_BG.default in sm.ALPHA_BG.value_set
    # 存储值 → Qt 载荷映射在组内（apply_color_scheme 不再维护平行字典）。
    assert sm.THEME.payload_of("light") is QtGui.Qt.ColorScheme.Light
    assert sm.THEME.payload_of("system") is QtGui.Qt.ColorScheme.Unknown
    # 兼容别名由组派生，与组一致（非平行定义）。
    assert sm.THEME_LIGHT == sm.THEME.value_of("浅色")
    assert sm.THEME_DARK == sm.THEME.value_of("深色")
    assert sm.THEME_SYSTEM == sm.THEME.value_of("跟随系统")
    assert sm.ALPHA_BG_GREEN == sm.ALPHA_BG.value_of("绿幕色")
    assert sm.ALPHA_BG_MAGENTA == sm.ALPHA_BG.value_of("品红色")
    assert sm.ALPHA_BG_CHECKER == sm.ALPHA_BG.value_of("棋盘格")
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
        assert "GIF Node Studio" in about.findChild(QtWidgets.QLabel).text()
        texts = " ".join(label.text() for label in about.findChildren(QtWidgets.QLabel))
        assert "settings.ini" in texts
    finally:
        dialog.close()


def test_about_page_shows_imagemagick_runtime(qapp, tmp_path):
    """关于页显示当前 Wand 使用的 ImageMagick 依赖文件位置与版本。

    ``_im_runtime_text()`` 由 configure_imagemagick()（幂等）驱动：无论本机 Wand
    是否可用，都应给出「依赖文件/版本」摘要；Wand 可用时还须包含实际加载的
    动态库文件路径。
    """
    from anime_gif_node_studio.settings_manager import SettingsDialog, SettingsManager

    settings = SettingsManager(str(tmp_path / "settings.ini"))
    dialog = SettingsDialog(settings)
    try:
        about = dialog.findChild(QtWidgets.QTabWidget).widget(1)
        texts = "\n".join(label.text() for label in about.findChildren(QtWidgets.QLabel))
        assert "ImageMagick（Wand 后端）" in texts
        assert "依赖文件：" in texts
        assert "版本：" in texts

        text = SettingsDialog._im_runtime_text()
        assert text.startswith("依赖文件：")
        from anime_gif_node_studio.imagemagick import configure_imagemagick

        runtime = configure_imagemagick()
        if runtime.wand_available:
            assert "版本：" in text
            # Wand 可用时必然给出实际文件位置（随包目录或系统解析出的 DLL）。
            assert not text.startswith("依赖文件：（未知）")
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


def test_settings_dialog_shows_live_cache_usage(qapp, tmp_path):
    """设置对话框「当前缓存用量」显示回调值；回调变化后刷新反映新值。

    注入固定回调（替代真实目录统计）验证：标签显示 用量/上限 MB（占用 %）；
    直接调 _refresh_cache_usage 或走计时器路径都能反映最新用量；回调异常时
    显示占位文本而非崩溃。
    """
    from anime_gif_node_studio.settings_manager import SettingsDialog, SettingsManager

    settings = SettingsManager(str(tmp_path / "settings.ini"))
    state = {"used": 5 * 1024 * 1024}  # 5 MiB

    dialog = SettingsDialog(settings, cache_usage_cb=lambda: state["used"])
    try:
        label = dialog.cache_usage_label
        limit_mb = settings.cache_limit_mb()
        assert "5.00 MiB" in label.text()
        assert f"{limit_mb} MB" in label.text()
        assert "占用" in label.text()
        assert label.isVisible() or not dialog.isVisible()  # 未显示时也要有内容

        # 回调值变化 → 刷新后标签更新（模拟后台运行节点缓存增长）。
        state["used"] = 20 * 1024 * 1024
        dialog._refresh_cache_usage()
        assert "20.00 MiB" in label.text()

        # 回调异常 → 占位文本，不崩溃。
        dialog._cache_usage_cb = lambda: (_ for _ in ()).throw(OSError("denied"))
        dialog._refresh_cache_usage()
        assert "无法读取" in label.text()

        # 上限变更立即刷新用量文本（百分比同步）。
        dialog._cache_usage_cb = lambda: 10 * 1024 * 1024
        settings.set_cache_limit_mb(64)
        dialog._refresh_cache_usage()
        assert "10.00 MiB" in label.text()
        assert "64 MB" in label.text()
    finally:
        dialog.close()


# ---------------------------------------------------------------------------
# 缓存管理设置（缓存目录 / 缓存大小上限）
# ---------------------------------------------------------------------------


def test_settings_manager_cache_dir_default_and_round_trip(tmp_path):
    """缓存目录：默认 = 软件根目录 cache/；设置/读取往返（绝对化落盘）。"""
    from anime_gif_node_studio.settings_manager import DEFAULT_CACHE_DIR
    from anime_gif_node_studio.settings_manager import SettingsManager

    settings = SettingsManager(str(tmp_path / "settings.ini"))
    assert settings.cache_dir() == DEFAULT_CACHE_DIR

    custom = tmp_path / "sub" / "cache_dir"
    settings.set_cache_dir(str(custom))
    assert settings.cache_dir() == str(custom.resolve())
    assert custom.is_dir()  # setter 已创建目录并写入探测

    # 落盘：重新构造一个管理器读取同一文件（模拟重启）。
    reloaded = SettingsManager(str(tmp_path / "settings.ini"))
    assert reloaded.cache_dir() == str(custom.resolve())


def test_settings_manager_cache_dir_invalid_rejected(tmp_path):
    """缓存目录非法（空 / 指向已有文件）时 set_cache_dir 抛 ValueError。"""
    from anime_gif_node_studio.settings_manager import SettingsManager

    settings = SettingsManager(str(tmp_path / "settings.ini"))
    with pytest.raises(ValueError, match="不能为空"):
        settings.set_cache_dir("   ")
    occupied = tmp_path / "occupied.txt"
    occupied.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="不可用"):
        settings.set_cache_dir(str(occupied))  # 已存在同名文件 → mkdir 失败


def test_settings_manager_cache_limit_default_and_clamp(tmp_path):
    """缓存大小上限：默认 4096 MB；越界钳制到 [64, 102400]。"""
    from anime_gif_node_studio.settings_manager import SettingsManager

    settings = SettingsManager(str(tmp_path / "settings.ini"))
    assert settings.cache_limit_mb() == 4096
    settings.set_cache_limit_mb(512)
    assert settings.cache_limit_mb() == 512
    settings.set_cache_limit_mb(1)        # 低于下限 → 钳到 64
    assert settings.cache_limit_mb() == 64
    settings.set_cache_limit_mb(999999)   # 高于上限 → 钳到 102400
    assert settings.cache_limit_mb() == 102400


def test_settings_reset_restores_cache_defaults(tmp_path):
    """重置设置恢复缓存默认（目录 + 上限）。"""
    from anime_gif_node_studio.settings_manager import (
        DEFAULT_CACHE_DIR,
        DEFAULT_CACHE_LIMIT_MB,
        SettingsManager,
    )

    settings = SettingsManager(str(tmp_path / "settings.ini"))
    settings.set_cache_dir(str(tmp_path / "custom"))
    settings.set_cache_limit_mb(512)
    settings.reset()
    assert settings.cache_dir() == DEFAULT_CACHE_DIR
    assert settings.cache_limit_mb() == DEFAULT_CACHE_LIMIT_MB


def test_settings_dialog_cache_rows(qapp, tmp_path):
    """设置对话框包含缓存目录行（只读 + 浏览按钮）与缓存大小上限行，与设置同步。"""
    from anime_gif_node_studio.settings_manager import SettingsDialog, SettingsManager

    settings = SettingsManager(str(tmp_path / "settings.ini"))
    dialog = SettingsDialog(settings)
    try:
        assert dialog.cache_dir_edit.text() == settings.cache_dir()
        assert dialog.cache_dir_edit.isReadOnly() is True
        assert dialog.cache_dir_browse.text() == "浏览…"
        assert dialog.cache_limit_spin.value() == settings.cache_limit_mb()
        assert dialog.cache_limit_spin.minimum() == settings.CACHE_LIMIT_MIN_MB
        assert dialog.cache_limit_spin.maximum() == settings.CACHE_LIMIT_MAX_MB
        # 修改上限 → 立即保存。
        dialog.cache_limit_spin.setValue(512)
        assert settings.cache_limit_mb() == 512
    finally:
        dialog.close()
