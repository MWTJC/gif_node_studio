"""设置管理器（QSettings，INI 文件存储于用户数据目录）与设置对话框。

- ``SettingsManager``：QSettings（``Format.IniFormat``）封装的读写入口，
  设置文件固定为**用户数据目录** ``settings.ini``（开发=包目录，打包=
  ``%LOCALAPPDATA%\\Ghooost\\GIF Node Studio``，与 ``paths.user_data_dir()``
  一致，见关键 ADR-0084——程序目录对非管理员只读）；构造时可传入自定义
  路径（测试用）。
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

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6 import QtCore, QtGui, QtWidgets

from ..media.gifsicle import configure_gifsicle
from ..media.imagemagick import configure_imagemagick
from ..core.paths import user_data_dir

# ---------------------------------------------------------------------------
# 设定项取值
# ---------------------------------------------------------------------------
# 一组设置 = 一个 SettingGroup（唯一源头，镜像 options.ChoiceGroup 的思路）：
# 「显示标签 / 存储值 / 运行时载荷」绑定为一个对象，派生下拉 choices、
# 合法取值集合 value_set 与默认值。新增/改名设置项只改组定义一处，
# 校验、对话框、重置、应用函数全部由组派生——不再维护多套平行全局变量
# （曾出现「主题/透明背景色」的常量、CHOICES 元组、getter/setter 校验元组、
# apply 映射四处分列，改一处漏一处）。


@dataclass(frozen=True)
class SettingOption:
    """单个设置项：显示标签 + 存储值（QSettings 字符串键）+ 运行时载荷。"""

    label: str
    value: str
    payload: Any = None  # 运行时载荷（如 Qt 枚举）；None = 存储值即载荷


@dataclass(frozen=True)
class SettingGroup:
    """一组设置项（唯一源头），派生下拉选项、合法取值集合与默认值。"""

    name: str
    options: tuple[SettingOption, ...]
    default: str | None = None  # 默认存储值；None = 第一个选项的 value

    def __post_init__(self) -> None:
        if not self.options:
            raise ValueError(f"设置组 {self.name} 至少需要一个选项")
        if self.default is None:
            object.__setattr__(self, "default", self.options[0].value)
        elif self.default not in self.value_set:
            raise ValueError(f"设置组 {self.name} 的默认值 {self.default!r} 不在选项内")

    @property
    def choices(self) -> tuple[tuple[str, str], ...]:
        """下拉选项 (显示标签, 存储值)，按声明顺序。"""
        return tuple((option.label, option.value) for option in self.options)

    @property
    def labels(self) -> tuple[str, ...]:
        return tuple(option.label for option in self.options)

    @property
    def value_set(self) -> frozenset[str]:
        """合法存储值集合（getter/setter 校验用）。"""
        return frozenset(option.value for option in self.options)

    def value_of(self, label: str) -> str:
        """显示标签 → 存储值。"""
        for option in self.options:
            if option.label == label:
                return option.value
        raise KeyError(f"设置组 {self.name} 无标签 {label!r}（可用：{self.labels}）")

    def payload_of(self, value: str) -> Any:
        """存储值 → 运行时载荷（如 Qt 枚举）；非法值抛 KeyError。"""
        for option in self.options:
            if option.value == value:
                return option.payload if option.payload is not None else option.value
        raise KeyError(f"设置组 {self.name} 无存储值 {value!r}（可用：{sorted(self.value_set)}）")


# 颜色主题（QSettings 中存储的字符串键；载荷 = Qt 颜色方案枚举）
THEME = SettingGroup(
    "theme",
    (
        SettingOption("浅色", "light", QtGui.Qt.ColorScheme.Light),
        SettingOption("深色", "dark", QtGui.Qt.ColorScheme.Dark),
        SettingOption("跟随系统", "system", QtGui.Qt.ColorScheme.Unknown),  # Unknown = 跟随系统
    ),
    default="dark",
)

# 透明背景显示选项（1:1 查看节点的「透明背景」勾选后使用的预览框背景；
# 绿幕/品红的存储值即 CSS 色值，直接用于预览框背景样式；「棋盘格」为
# PS 式透明底纹，由面板绘制（CheckerPreviewLabel），存储值 "checker" 仅作
# 选项标识，不是 CSS 色值）
ALPHA_BG = SettingGroup(
    "alpha_bg",
    (
        SettingOption("绿幕色", "#00FF00"),
        SettingOption("品红色", "magenta"),
        SettingOption("棋盘格", "checker"),
    ),
    default="checker",
)

# ---------------------------------------------------------------------------
# 缓存管理设置（自由值，不走 SettingGroup——那是枚举类选项的唯一源头）
# ---------------------------------------------------------------------------
# - cache/dir：临时缓存根目录。默认 = 用户数据目录 cache/（与 MainWindow
#   现状一致；开发=包目录，打包=%LOCALAPPDATA%，见 paths.user_data_dir）；
#   可在设置对话框修改，下次启动生效。
# - cache/limit_mb：缓存总大小上限（MB）。默认 4 GB，钳制到 [64, 102400]；
#   超限时自动淘汰最旧中间缓存（见 backend.enforce_cache_limit）。
DEFAULT_CACHE_DIR = str(user_data_dir() / "cache")
CACHE_LIMIT_MIN_MB = 64
CACHE_LIMIT_MAX_MB = 102400
DEFAULT_CACHE_LIMIT_MB = 4096

# 兼容别名：均由选项组派生（非平行定义）——组内改名时这里在导入期抛 KeyError，
# 立刻暴露漂移而不是静默沿用旧值。
THEME_LIGHT = THEME.value_of("浅色")
THEME_DARK = THEME.value_of("深色")
THEME_SYSTEM = THEME.value_of("跟随系统")
THEME_CHOICES = THEME.choices
ALPHA_BG_GREEN = ALPHA_BG.value_of("绿幕色")
ALPHA_BG_MAGENTA = ALPHA_BG.value_of("品红色")
ALPHA_BG_CHECKER = ALPHA_BG.value_of("棋盘格")
ALPHA_BG_CHOICES = ALPHA_BG.choices


def _format_bytes(size: int) -> str:
    """字节数人类可读格式（与 media_info.format_bytes 同规则；此处内联避免
    引入 av/PIL 导入链——settings_manager 是轻量模块，被测试广泛导入）。"""
    value = float(max(0, size))
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{int(value)} B" if unit == "B" else f"{value:.2f} {unit}"
        value /= 1024
    return f"{value:.2f} TiB"


def default_cache_usage_bytes(settings: "SettingsManager") -> int:
    """默认缓存用量回调：统计设置中的缓存目录下全部文件字节总和。"""
    root = Path(settings.cache_dir())
    if not root.is_dir():
        return 0
    return sum(path.stat().st_size for path in root.rglob("*") if path.is_file())


class SettingsManager:
    """QSettings 驱动的设置管理器；设置文件为用户数据目录 settings.ini。"""

    # 默认设置（用户约定）：Dark 主题、网格线背景（GRID_DISPLAY_LINES）、
    # 曲线连线样式（PipeLayoutEnum.CURVED）。
    # 主题默认值由 THEME 选项组派生（唯一源头）。
    DEFAULT_THEME = THEME.default
    DEFAULT_PIPE_STYLE = 1   # NodeGraphQt PipeLayoutEnum.CURVED.value
    DEFAULT_GRID_MODE = 2    # NodeGraphQt ViewerEnum.GRID_DISPLAY_LINES.value
    # 缓存管理默认值（模块级常量，见文件顶部；类属性镜像供实例/对话框引用）。
    DEFAULT_CACHE_DIR = DEFAULT_CACHE_DIR
    CACHE_LIMIT_MIN_MB = CACHE_LIMIT_MIN_MB
    CACHE_LIMIT_MAX_MB = CACHE_LIMIT_MAX_MB
    DEFAULT_CACHE_LIMIT_MB = DEFAULT_CACHE_LIMIT_MB

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else user_data_dir() / "settings.ini"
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
        if value not in THEME.value_set:
            return self.DEFAULT_THEME
        return value

    def set_theme(self, theme: str) -> None:
        if theme not in THEME.value_set:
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

    # --- 透明背景显示选项（1:1 查看节点「透明背景」勾选后的预览框底色：
    # 绿幕/品红纯色（存储值即 CSS 色值）或 PS 式棋盘格（"checker"）） ---

    def alpha_bg(self) -> str:
        value = self.get("view/alpha_bg", ALPHA_BG.default)
        if value not in ALPHA_BG.value_set:
            return ALPHA_BG.default
        return value

    def set_alpha_bg(self, value: str) -> None:
        if value not in ALPHA_BG.value_set:
            raise ValueError(f"未知透明背景色：{value}")
        self.set("view/alpha_bg", value)

    # --- 缓存管理（临时缓存目录 / 总大小上限） ---

    def cache_dir(self) -> str:
        value = self.get("cache/dir", self.DEFAULT_CACHE_DIR)
        return value if value and str(value).strip() else self.DEFAULT_CACHE_DIR

    def set_cache_dir(self, value: str) -> None:
        raw = str(value).strip()
        if not raw:
            raise ValueError("缓存目录不能为空")
        path = Path(raw).expanduser()
        try:
            path.mkdir(parents=True, exist_ok=True)
            probe = path / ".write_probe"
            probe.write_text("probe", encoding="utf-8")
            probe.unlink(missing_ok=True)
        except OSError as exc:
            raise ValueError(f"缓存目录不可用（无法创建或写入）：{raw}（{exc}）") from exc
        # 存储绝对化路径（相对路径/家目录展开后落盘，避免下次启动时基准变化）。
        self.set("cache/dir", str(path.resolve()))

    def cache_limit_mb(self) -> int:
        value = self._as_int(self.get("cache/limit_mb", self.DEFAULT_CACHE_LIMIT_MB), self.DEFAULT_CACHE_LIMIT_MB)
        return max(self.CACHE_LIMIT_MIN_MB, min(self.CACHE_LIMIT_MAX_MB, value))

    def set_cache_limit_mb(self, mb: int) -> None:
        clamped = max(self.CACHE_LIMIT_MIN_MB, min(self.CACHE_LIMIT_MAX_MB, int(mb)))
        self.set("cache/limit_mb", clamped)

    # --- 重置 ---

    def reset(self) -> None:
        """恢复默认设置：深色主题、网格线背景、曲线连线样式、绿幕透明背景。"""
        self.set_theme(THEME.default)
        self.set_pipe_style(self.DEFAULT_PIPE_STYLE)
        self.set_grid_mode(self.DEFAULT_GRID_MODE)
        self.set_alpha_bg(ALPHA_BG.default)
        # 缓存设置：默认值即合法，直接写存储值（不做可用性探测，避免副作用）。
        self.set("cache/dir", self.DEFAULT_CACHE_DIR)
        self.set_cache_limit_mb(self.DEFAULT_CACHE_LIMIT_MB)


# ---------------------------------------------------------------------------
# 应用函数
# ---------------------------------------------------------------------------


def apply_color_scheme(app, theme: str) -> None:
    """按主题设置 QApplication 的颜色方案（浅色/深色/跟随系统）。

    存储值 → Qt 枚举的映射在 THEME 选项组的 payload 里（唯一源头），
    不再维护平行映射字典；非法值回退默认主题的载荷。
    """
    scheme = THEME.payload_of(theme if theme in THEME.value_set else THEME.default)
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
    DIALOG_HEIGHT = 500

    def __init__(
        self,
        settings: SettingsManager,
        parent=None,
        cache_usage_cb=None,
    ):
        super().__init__(parent)
        self.settings = settings
        # 缓存实时用量回调：返回当前缓存字节数；None = 默认统计设置里的缓存目录。
        # 主窗口传入 backend.total_cache_size() 以显示实际在用的缓存。
        self._cache_usage_cb = cache_usage_cb or (lambda: default_cache_usage_bytes(settings))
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
        for label, key in THEME.choices:
            self.theme_combo.addItem(label, key)
        index = self.theme_combo.findData(settings.theme())
        if index < 0:
            index = self.theme_combo.findData(THEME.default)
        self.theme_combo.setCurrentIndex(index)
        self.theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        form.addRow("颜色主题", self.theme_combo)

        self.alpha_bg_combo = QtWidgets.QComboBox()
        for label, key in ALPHA_BG.choices:
            self.alpha_bg_combo.addItem(label, key)
        index = self.alpha_bg_combo.findData(settings.alpha_bg())
        if index < 0:
            index = self.alpha_bg_combo.findData(ALPHA_BG.default)
        self.alpha_bg_combo.setCurrentIndex(index)
        self.alpha_bg_combo.currentIndexChanged.connect(self._on_alpha_bg_changed)
        form.addRow("透明背景色", self.alpha_bg_combo)

        # ---- 缓存管理：缓存目录（可调路径，下次启动生效）+ 总大小上限 ----
        cache_dir_row = QtWidgets.QWidget()
        cache_dir_layout = QtWidgets.QHBoxLayout(cache_dir_row)
        cache_dir_layout.setContentsMargins(0, 0, 0, 0)
        self.cache_dir_edit = QtWidgets.QLineEdit(settings.cache_dir())
        self.cache_dir_edit.setReadOnly(True)
        self.cache_dir_browse = QtWidgets.QPushButton("浏览…")
        self.cache_dir_browse.clicked.connect(self._on_browse_cache_dir)
        cache_dir_layout.addWidget(self.cache_dir_edit, 1)
        cache_dir_layout.addWidget(self.cache_dir_browse)
        form.addRow("缓存目录", cache_dir_row)
        cache_hint = QtWidgets.QLabel("临时缓存目录；更改将于下次启动生效。")
        cache_hint.setWordWrap(True)
        cache_hint.setStyleSheet("color:#909090;")
        form.addRow(cache_hint)

        self.cache_limit_spin = QtWidgets.QSpinBox()
        self.cache_limit_spin.setRange(settings.CACHE_LIMIT_MIN_MB, settings.CACHE_LIMIT_MAX_MB)
        self.cache_limit_spin.setSuffix(" MB")
        self.cache_limit_spin.setValue(settings.cache_limit_mb())
        self.cache_limit_spin.valueChanged.connect(self._on_cache_limit_changed)
        form.addRow("缓存上限", self.cache_limit_spin)
        limit_hint = QtWidgets.QLabel("缓存总大小超过上限时，自动清理最旧的中间缓存（保留各节点最新结果与导出缓存）。")
        limit_hint.setWordWrap(True)
        limit_hint.setStyleSheet("color:#909090;")
        form.addRow(limit_hint)

        # 缓存实时用量：对话框打开期间每秒刷新一次（后台运行节点时缓存会增长）。
        self.cache_usage_label = QtWidgets.QLabel()
        self.cache_usage_label.setStyleSheet("color:#909090;")
        form.addRow("缓存用量", self.cache_usage_label)
        self._cache_usage_timer = QtCore.QTimer(self)
        self._cache_usage_timer.setInterval(1000)
        self._cache_usage_timer.timeout.connect(self._refresh_cache_usage)
        self._refresh_cache_usage()

        hint = QtWidgets.QLabel("「连线样式」「背景网格」由工具栏按钮切换，变更后自动保存到设置。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#909090;")
        form.addRow(hint)

        self.reset_button = QtWidgets.QPushButton("重置设置")
        self.reset_button.setToolTip("恢复默认设置")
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

        title = QtWidgets.QLabel("GIF Node Studio")
        title.setStyleSheet("font-size:17px;font-weight:bold")
        about_layout.addWidget(title)
        about_layout.addWidget(QtWidgets.QLabel(f"版本 {self._version()}"))

        desc = QtWidgets.QLabel(
            "节点式 GIF 制作器：通过连接节点构建处理流程，"
            "输出 GIF 或 PNG 序列。"
        )
        desc.setWordWrap(True)
        about_layout.addWidget(desc)

        about_layout.addSpacing(6)
        stack = QtWidgets.QLabel(
            "技术栈：PySide6 · NodeGraphQt · PyAV · Pillow · Wand (ImageMagick) · gifsicle"
        )
        stack.setWordWrap(True)
        about_layout.addWidget(stack)

        about_layout.addSpacing(6)
        im_title = QtWidgets.QLabel("ImageMagick（Wand 后端）")
        im_title.setStyleSheet("font-weight:bold")
        about_layout.addWidget(im_title)
        im_runtime = QtWidgets.QLabel(self._im_runtime_text())
        im_runtime.setWordWrap(True)
        im_runtime.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
        )
        about_layout.addWidget(im_runtime)

        about_layout.addSpacing(6)
        gifsicle_title = QtWidgets.QLabel("gifsicle（GIF 优化后端）")
        gifsicle_title.setStyleSheet("font-weight:bold")
        about_layout.addWidget(gifsicle_title)
        gifsicle_runtime = QtWidgets.QLabel(self._gifsicle_runtime_text())
        gifsicle_runtime.setWordWrap(True)
        gifsicle_runtime.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
        )
        about_layout.addWidget(gifsicle_runtime)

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
            from .. import version_info
            text = f"{version_info.__version__} {version_info.__build__ if version_info.__build__ else '非发行'}"
            return text
        except Exception:
            return "err"

    @staticmethod
    def _im_runtime_text() -> str:
        """关于页的 ImageMagick 运行时摘要：当前 Wand 实际加载的依赖文件与版本。

        通过 ``configure_imagemagick()``（幂等，进程内只探测一次）拿到实际加载的
        MagickWand 动态库路径与版本；随包运行时 runtime/imagemagick/ 缺失时，
        Wand 会回退到系统解析（PATH/注册表），此时附带说明，避免用户误以为
        应用仍在使用自带的运行时。
        """
        runtime = configure_imagemagick()
        if not runtime.wand_available:
            return (
                "依赖文件：未找到（Wand 不可用）\n"
                "版本：—\n"
            )
        lines = [
            f"依赖文件：{runtime.library_path or '（未知）'}",
            f"版本：{runtime.version or '（未知）'}",
        ]
        if runtime.home is None:
            lines.append("随包运行时 runtime/imagemagick/ 未找到，当前由系统解析。")
        return "\n".join(lines)

    @staticmethod
    def _gifsicle_runtime_text() -> str:
        """关于页的 gifsicle 运行时摘要：随包 gifsicle.exe 路径与版本探测。

        通过 ``configure_gifsicle()``（幂等，进程内只探测一次）拿到可执行
        文件路径与 ``--version`` 解析的版本号；运行时缺失时明确提示，
        避免用户误以为 GIF 优化节点可用。
        """
        runtime = configure_gifsicle()
        if not runtime.available or runtime.exe is None:
            return (
                "依赖文件：未找到（runtime/gifsicle/gifsicle.exe）\n"
                "版本：—\n"
                "GIF 优化节点不可用（CLI 子进程后端缺失）。"
            )
        lines = [
            f"依赖文件：{runtime.exe}",
            f"版本：{runtime.version or '（未知）'}",
        ]
        if runtime.version_line:
            lines.append(runtime.version_line)
        return "\n".join(lines)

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

    def _on_browse_cache_dir(self) -> None:
        """选择缓存目录：校验可写后保存（下次启动生效），失败弹警告并保持原值。"""
        directory = QtWidgets.QFileDialog.getExistingDirectory(
            self, "选择缓存目录", self.cache_dir_edit.text()
        )
        if not directory:
            return
        try:
            self.settings.set_cache_dir(directory)
        except ValueError as exc:
            QtWidgets.QMessageBox.warning(self, "缓存目录不可用", str(exc))
            return
        self.cache_dir_edit.setText(self.settings.cache_dir())

    def _on_cache_limit_changed(self, mb: int) -> None:
        """缓存大小上限变更：立即保存（钳制到合法范围后落盘）。"""
        self.settings.set_cache_limit_mb(mb)
        self._refresh_cache_usage()

    def _refresh_cache_usage(self) -> None:
        """刷新「当前缓存用量」标签：用量 / 上限（MB），附带占用百分比。"""
        limit_mb = self.settings.cache_limit_mb()
        try:
            used = max(0, int(self._cache_usage_cb()))
        except Exception:
            self.cache_usage_label.setText("（无法读取缓存目录）")
            return
        limit_bytes = limit_mb * 1024 * 1024
        percent = used / limit_bytes * 100 if limit_bytes else 0.0
        self.cache_usage_label.setText(
            f"{_format_bytes(used)} / {limit_mb} MB（占用 {percent:.1f}%）"
        )

    def showEvent(self, event) -> None:
        """对话框显示期间每秒刷新缓存用量（exec() 的事件循环驱动 QTimer）。"""
        super().showEvent(event)
        self._refresh_cache_usage()
        self._cache_usage_timer.start()

    def hideEvent(self, event) -> None:
        self._cache_usage_timer.stop()
        super().hideEvent(event)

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
        # 缓存设置同步回默认（目录直接回写，上限经 valueChanged 自动保存）。
        self.cache_dir_edit.setText(self.settings.cache_dir())
        self.cache_limit_spin.setValue(self.settings.cache_limit_mb())
        self.reset_requested.emit()

    @staticmethod
    def _apply_theme(theme: str) -> None:
        app = QtWidgets.QApplication.instance()
        if app is not None:
            apply_color_scheme(app, theme)
