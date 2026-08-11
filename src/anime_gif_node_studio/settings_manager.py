"""设置管理器（QSettings，INI 文件存储于软件根目录）与设置对话框。

- ``SettingsManager``：QSettings（``Format.IniFormat``）封装的读写入口，
  设置文件固定为**软件根目录** ``settings.ini``（开发=项目根，打包=exe 目录，
  与 ``paths.app_root_dir()`` 一致）；构造时可传入自定义路径（测试用）。
- 设定项：
  * 颜色主题（``ui/theme``）：浅色 / 深色 / 跟随系统，对应
    ``app.styleHints().setColorScheme(QtGui.Qt.ColorScheme.Dark/Light/Unknown)``；
  * 连线样式（``view/pipe_style``）与背景网格（``view/grid_mode``）：
    由工具栏「连线样式」「背景网格」按钮切换，**不在设置界面显示**，
    但每次切换后自动保存到设置（应用启动时恢复）。
- ``SettingsDialog``：固定尺寸对话框，QTabWidget 切换「设置」/「关于」页；
  「重置设置」恢复默认（深色主题、网格线背景、曲线连线样式）并发出
  ``reset_requested`` 信号，由主窗口重新应用连线/网格样式。
"""

from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from .paths import app_root_dir

# ---------------------------------------------------------------------------
# 设定项取值
# ---------------------------------------------------------------------------

# 颜色主题（QSettings 中存储的字符串键）
THEME_LIGHT = "light"
THEME_DARK = "dark"
THEME_SYSTEM = "system"
# 下拉菜单顺序：[浅色, 深色, 跟随系统]（(显示文本, 存储值)）
THEME_CHOICES = (
    ("浅色", THEME_LIGHT),
    ("深色", THEME_DARK),
    ("跟随系统", THEME_SYSTEM),
)

# 透明背景色（1:1 查看节点的「透明背景」勾选后使用的预览框背景色）
ALPHA_BG_GREEN = "#00FF00"       # 绿幕色
ALPHA_BG_MAGENTA = "magenta"   # 品红色
# 下拉菜单顺序：[绿幕色, 品红色]（(显示文本, 存储值)）
ALPHA_BG_CHOICES = (
    ("绿幕色", ALPHA_BG_GREEN),
    ("品红色", ALPHA_BG_MAGENTA),
)


class SettingsManager:
    """QSettings 驱动的设置管理器；设置文件为软件根目录 settings.ini。"""

    # 默认设置（用户约定）：Dark 主题、网格线背景（GRID_DISPLAY_LINES）、
    # 曲线连线样式（PipeLayoutEnum.CURVED）。
    DEFAULT_THEME = THEME_DARK
    DEFAULT_PIPE_STYLE = 1   # NodeGraphQt PipeLayoutEnum.CURVED.value
    DEFAULT_GRID_MODE = 2    # NodeGraphQt ViewerEnum.GRID_DISPLAY_LINES.value

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else app_root_dir() / "settings.ini"
        self._settings = QtCore.QSettings(str(self.path), QtCore.QSettings.Format.IniFormat)
        self._settings.setFallbacksEnabled(False)

    # --- 通用读写 ---

    def get(self, key: str, default=None):
        return self._settings.value(key, default)

    def set(self, key: str, value) -> None:
        self._settings.setValue(key, value)
        self._settings.sync()

    @staticmethod
    def _as_int(value, default: int) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return int(default)

    # --- 颜色主题 ---

    def theme(self) -> str:
        value = self.get("ui/theme", self.DEFAULT_THEME)
        if value not in (THEME_LIGHT, THEME_DARK, THEME_SYSTEM):
            return self.DEFAULT_THEME
        return value

    def set_theme(self, theme: str) -> None:
        if theme not in (THEME_LIGHT, THEME_DARK, THEME_SYSTEM):
            raise ValueError(f"未知颜色主题：{theme}")
        self.set("ui/theme", theme)

    # --- 连线样式 / 背景网格（工具栏切换后自动保存；设置界面不可见） ---

    def pipe_style(self) -> int:
        return self._as_int(self.get("view/pipe_style", self.DEFAULT_PIPE_STYLE), self.DEFAULT_PIPE_STYLE)

    def set_pipe_style(self, style: int) -> None:
        self.set("view/pipe_style", int(style))

    def grid_mode(self) -> int:
        return self._as_int(self.get("view/grid_mode", self.DEFAULT_GRID_MODE), self.DEFAULT_GRID_MODE)

    def set_grid_mode(self, mode: int) -> None:
        self.set("view/grid_mode", int(mode))

    # --- 透明背景色（1:1 查看节点「透明背景」勾选后的预览框背景色） ---

    def alpha_bg(self) -> str:
        value = self.get("view/alpha_bg", ALPHA_BG_GREEN)
        if value not in (ALPHA_BG_GREEN, ALPHA_BG_MAGENTA):
            return ALPHA_BG_GREEN
        return value

    def set_alpha_bg(self, value: str) -> None:
        if value not in (ALPHA_BG_GREEN, ALPHA_BG_MAGENTA):
            raise ValueError(f"未知透明背景色：{value}")
        self.set("view/alpha_bg", value)

    # --- 重置 ---

    def reset(self) -> None:
        """恢复默认设置：深色主题、网格线背景、曲线连线样式、绿幕透明背景。"""
        self.set_theme(self.DEFAULT_THEME)
        self.set_pipe_style(self.DEFAULT_PIPE_STYLE)
        self.set_grid_mode(self.DEFAULT_GRID_MODE)
        self.set_alpha_bg(ALPHA_BG_GREEN)


# ---------------------------------------------------------------------------
# 应用函数
# ---------------------------------------------------------------------------


def apply_color_scheme(app, theme: str) -> None:
    """按主题设置 QApplication 的颜色方案（浅色/深色/跟随系统）。"""
    scheme = {
        THEME_LIGHT: QtGui.Qt.ColorScheme.Light,
        THEME_DARK: QtGui.Qt.ColorScheme.Dark,
        THEME_SYSTEM: QtGui.Qt.ColorScheme.Unknown,  # Unknown = 跟随系统
    }.get(theme, QtGui.Qt.ColorScheme.Dark)
    app.styleHints().setColorScheme(scheme)


def apply_pipe_style(graph, style: int) -> None:
    """把连线样式应用到 NodeGraphQt 图（style 为 PipeLayoutEnum.value，非法时回退默认）。"""
    from NodeGraphQt.constants import PipeLayoutEnum

    valid = {
        PipeLayoutEnum.STRAIGHT.value,
        PipeLayoutEnum.CURVED.value,
        PipeLayoutEnum.ANGLE.value,
    }
    style = int(style) if str(style).isdigit() else -1
    graph.set_pipe_style(style if style in valid else PipeLayoutEnum.CURVED.value)


def apply_grid_mode(graph, mode: int) -> None:
    """把背景网格样式应用到 NodeGraphQt 图（mode 为 ViewerEnum.value，非法时回退默认）。"""
    from NodeGraphQt.constants import ViewerEnum

    valid = {
        ViewerEnum.GRID_DISPLAY_NONE.value,
        ViewerEnum.GRID_DISPLAY_DOTS.value,
        ViewerEnum.GRID_DISPLAY_LINES.value,
    }
    mode = int(mode) if str(mode).isdigit() else -1
    graph.set_grid_mode(mode if mode in valid else ViewerEnum.GRID_DISPLAY_LINES.value)


# ---------------------------------------------------------------------------
# 设置对话框
# ---------------------------------------------------------------------------


class SettingsDialog(QtWidgets.QDialog):
    """设置对话框：固定尺寸；QTabWidget 切换「设置」/「关于」页。

    - 「设置」页：颜色主题下拉菜单（浅色/深色/跟随系统，变更即时生效并保存）、
      「重置设置」按钮（恢复默认：深色主题、网格线背景、曲线连线样式）；
      连线样式/背景网格**不在此界面显示**（由工具栏切换并自动保存）。
    - 「关于」页：程序名称、版本、简介、技术栈与设置文件位置。
    - 点击「重置设置」后发出 ``reset_requested`` 信号，主窗口据此把连线/网格
      样式重新应用到画布。
    """

    reset_requested = QtCore.Signal()
    # 透明背景色变更（str：green / magenta）——主窗口据此把新颜色应用到
    # 所有「图片1:1分辨率查看」节点的预览框背景。
    alpha_bg_changed = QtCore.Signal(str)

    DIALOG_WIDTH = 440
    DIALOG_HEIGHT = 340

    def __init__(self, settings: SettingsManager, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("设置")
        self.setFixedSize(self.DIALOG_WIDTH, self.DIALOG_HEIGHT)
        self.setModal(True)

        tabs = QtWidgets.QTabWidget(self)

        # ---- 设置页 ----
        settings_page = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(settings_page)
        form.setContentsMargins(14, 14, 14, 14)
        form.setSpacing(10)

        self.theme_combo = QtWidgets.QComboBox()
        for label, key in THEME_CHOICES:
            self.theme_combo.addItem(label, key)
        index = self.theme_combo.findData(settings.theme())
        if index < 0:
            index = self.theme_combo.findData(SettingsManager.DEFAULT_THEME)
        self.theme_combo.setCurrentIndex(index)
        self.theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        form.addRow("颜色主题", self.theme_combo)

        self.alpha_bg_combo = QtWidgets.QComboBox()
        for label, key in ALPHA_BG_CHOICES:
            self.alpha_bg_combo.addItem(label, key)
        index = self.alpha_bg_combo.findData(settings.alpha_bg())
        if index < 0:
            index = self.alpha_bg_combo.findData(ALPHA_BG_GREEN)
        self.alpha_bg_combo.setCurrentIndex(index)
        self.alpha_bg_combo.currentIndexChanged.connect(self._on_alpha_bg_changed)
        alpha_hint = QtWidgets.QLabel("「图片1:1分辨率查看」节点勾选「透明背景」后，预览框使用该颜色（默认绿幕色）。")
        alpha_hint.setWordWrap(True)
        alpha_hint.setStyleSheet("color:#909090;")
        form.addRow("透明背景色", self.alpha_bg_combo)
        form.addRow(alpha_hint)

        hint = QtWidgets.QLabel("「连线样式」「背景网格」由工具栏按钮切换，变更后自动保存到设置。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#909090;")
        form.addRow(hint)

        self.reset_button = QtWidgets.QPushButton("重置设置")
        self.reset_button.setToolTip("恢复默认设置：深色主题、网格线背景、曲线连线样式")
        self.reset_button.clicked.connect(self._on_reset)
        form.addRow(self.reset_button)
        form.addItem(
            QtWidgets.QSpacerItem(
                20, 40,
                QtWidgets.QSizePolicy.Policy.Minimum,
                QtWidgets.QSizePolicy.Policy.Expanding,
            )
        )
        tabs.addTab(settings_page, "设置")

        # ---- 关于页 ----
        about_page = QtWidgets.QWidget()
        about_layout = QtWidgets.QVBoxLayout(about_page)
        about_layout.setContentsMargins(16, 16, 16, 16)
        about_layout.setSpacing(8)

        title = QtWidgets.QLabel("Anime GIF Node Studio")
        title.setStyleSheet("font-size:17px;font-weight:bold")
        about_layout.addWidget(title)
        about_layout.addWidget(QtWidgets.QLabel(f"版本 {self._version()}"))

        desc = QtWidgets.QLabel(
            "节点式动漫/视频片段 GIF 制作器：通过连接节点构建处理流程，"
            "输出 GIF 或 PNG 序列。"
        )
        desc.setWordWrap(True)
        about_layout.addWidget(desc)

        about_layout.addSpacing(6)
        stack = QtWidgets.QLabel(
            "技术栈：PySide6 · NodeGraphQt · PyAV · Pillow · Wand (ImageMagick)"
        )
        stack.setWordWrap(True)
        about_layout.addWidget(stack)

        settings_location = QtWidgets.QLabel(f"设置文件：{self.settings.path}")
        settings_location.setWordWrap(True)
        settings_location.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
        )
        about_layout.addWidget(settings_location)

        about_layout.addStretch()
        tabs.addTab(about_page, "关于")

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(tabs)
        close_row = QtWidgets.QHBoxLayout()
        close_row.addStretch()
        close_button = QtWidgets.QPushButton("关闭")
        close_button.clicked.connect(self.accept)
        close_row.addWidget(close_button)
        layout.addLayout(close_row)

    @staticmethod
    def _version() -> str:
        try:
            from importlib.metadata import version

            return version("anime-gif-node-studio")
        except Exception:
            return "0.1.0"

    # --- 事件 ---

    def _on_theme_changed(self, _index: int) -> None:
        theme = self.theme_combo.currentData()
        self.settings.set_theme(theme)
        self._apply_theme(theme)

    def _on_alpha_bg_changed(self, _index: int) -> None:
        """透明背景色变更：立即保存，并把新颜色应用到所有 1:1 查看节点面板。"""
        value = self.alpha_bg_combo.currentData()
        self.settings.set_alpha_bg(value)
        self.alpha_bg_changed.emit(value)

    def _on_reset(self) -> None:
        self.settings.reset()
        index = self.theme_combo.findData(self.settings.theme())
        self.theme_combo.setCurrentIndex(index)
        # 主题未变化时 currentIndexChanged 不触发，仍需显式应用一次。
        self._apply_theme(self.settings.theme())
        alpha_index = self.alpha_bg_combo.findData(self.settings.alpha_bg())
        self.alpha_bg_combo.setCurrentIndex(alpha_index)
        if self.settings.alpha_bg() != self.alpha_bg_combo.currentData():
            self.alpha_bg_changed.emit(self.settings.alpha_bg())
        self.reset_requested.emit()

    @staticmethod
    def _apply_theme(theme: str) -> None:
        app = QtWidgets.QApplication.instance()
        if app is not None:
            apply_color_scheme(app, theme)
