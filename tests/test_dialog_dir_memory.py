"""导出/导入文件对话框起始目录记忆（ADR-0133）回归测试。

覆盖：
- SettingsManager：`dialog/export_dir` / `dialog/import_dir` 默认 ''、读写往返、
  无效值（不存在目录/文件路径）不落盘、reset() 清空；
- nodes.widgets.file_dialog_start：打开框/目录框起始值裁决（当前值优先 →
  记忆目录 → ''）；
- FilePathWidget.browse：空参数行从记忆目录打开、选定后回写「上次导入目录」；
- MainWindow 导出框辅助：_export_dialog_default 拼接记忆目录 + 默认文件名、
  _remember_export_dir 记录所选目录。
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6 import QtWidgets

pytestmark = pytest.mark.decision("133")


@pytest.fixture()
def qt_app():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


@pytest.fixture()
def settings():
    from gif_node_studio.ui.settings_manager import SettingsManager

    tmp = Path(tempfile.mkdtemp(prefix="agif_dlgdir_"))
    return SettingsManager(str(tmp / "settings.ini"))


# ---------------------------------------------------------------------------
# SettingsManager
# ---------------------------------------------------------------------------


def test_defaults_empty(settings):
    assert settings.last_export_dir() == ""
    assert settings.last_import_dir() == ""


def test_roundtrip_and_invalid_values(settings, tmp_path):
    target = tmp_path / "out"
    target.mkdir()
    settings.set_last_export_dir(str(target))
    assert settings.last_export_dir() == str(target)

    # 导入目录独立记忆（同一文件两个键互不串扰）。
    source = tmp_path / "in"
    source.mkdir()
    settings.set_last_import_dir(str(source))
    assert settings.last_import_dir() == str(source)
    assert settings.last_export_dir() == str(target)

    # 不存在的目录：不落盘，读回 ''。
    settings.set_last_export_dir(str(tmp_path / "ghost"))
    assert settings.last_export_dir() == str(target)
    # 文件路径（非目录）：不落盘。
    probe = tmp_path / "a.png"
    probe.write_bytes(b"x")
    settings.set_last_import_dir(str(probe))
    assert settings.last_import_dir() == str(source)
    # 空串/None：清除记忆。
    settings.set_last_export_dir("")
    assert settings.last_export_dir() == ""


def test_reset_clears_memory(settings, tmp_path):
    target = tmp_path / "out"
    target.mkdir()
    settings.set_last_export_dir(str(target))
    settings.set_last_import_dir(str(target))
    settings.reset()
    assert settings.last_export_dir() == ""
    assert settings.last_import_dir() == ""


# ---------------------------------------------------------------------------
# nodes/widgets.file_dialog_start（纯函数）
# ---------------------------------------------------------------------------


def test_file_dialog_start_open(tmp_path):
    from gif_node_studio.nodes.widgets import file_dialog_start

    existing = tmp_path / "a.png"
    existing.write_bytes(b"x")
    memo = str(tmp_path / "memo")
    # 当前值有效 → 沿用（对话框在其目录打开并选中该文件）。
    assert file_dialog_start(str(existing), memo, "open") == str(existing)
    # 当前值指向存在的目录（文件未定）→ 沿用。
    assert file_dialog_start(str(tmp_path), memo, "open") == str(tmp_path)
    # 当前值为失效路径（文件与目录均不存在）→ 回落记忆目录。
    assert file_dialog_start(str(tmp_path / "gone" / "b.png"), memo, "open") == memo
    # 全空 → ''（对话框默认程序当前目录）。
    assert file_dialog_start("", "", "open") == ""
    assert file_dialog_start(str(tmp_path / "gone" / "b.png"), "", "open") == ""


def test_file_dialog_start_directory_and_save(tmp_path):
    from gif_node_studio.nodes.widgets import file_dialog_start

    memo = str(tmp_path / "memo")
    assert file_dialog_start("", memo, "directory") == memo
    # 当前值不是目录 → 回落记忆。
    assert file_dialog_start(str(tmp_path / "nope"), memo, "directory") == memo
    # save 型（导出保存框不走导入记忆，保持参数值原样）。
    assert file_dialog_start("out.gif", memo, "save") == "out.gif"


# ---------------------------------------------------------------------------
# FilePathWidget.browse（打开文件行 + 记忆回写）
# ---------------------------------------------------------------------------


def test_browse_uses_remembered_dir_and_records(qt_app, settings, tmp_path, monkeypatch):
    from gif_node_studio.nodes.definitions import VideoFileParam
    from gif_node_studio.nodes.widgets import FilePathWidget

    remembered = tmp_path / "remembered"
    remembered.mkdir()
    settings.set_last_import_dir(str(remembered))

    chosen = remembered / "movie.mp4"
    chosen.write_bytes(b"x")
    captured = {}

    def fake_open(parent, title, start, filter_):
        captured["start"] = start
        return str(chosen), filter_

    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", staticmethod(fake_open))

    panel = SimpleNamespace(settings=settings)
    widget = FilePathWidget(VideoFileParam("path", "视频文件", default=""), panel=panel)
    widget.browse()

    assert captured["start"] == str(remembered)  # 空参数行从记忆目录打开
    assert widget.edit.text() == str(chosen)
    assert settings.last_import_dir() == str(remembered)  # 选定后仍为该目录


def test_browse_existing_value_wins(qt_app, settings, tmp_path, monkeypatch):
    from gif_node_studio.nodes.definitions import GifFileParam
    from gif_node_studio.nodes.widgets import FilePathWidget

    other_dir = tmp_path / "other"
    other_dir.mkdir()
    settings.set_last_import_dir(str(other_dir))

    # 节点已填路径（来自上次会话/预设），其所在目录与记忆目录不同。
    current_dir = tmp_path / "current"
    current_dir.mkdir()
    current_file = current_dir / "anim.gif"
    current_file.write_bytes(b"x")
    captured = {}

    def fake_open(parent, title, start, filter_):
        captured["start"] = start
        return str(current_file), filter_

    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", staticmethod(fake_open))

    panel = SimpleNamespace(settings=settings)
    widget = FilePathWidget(GifFileParam("path", "GIF 文件", default=""), panel=panel)
    widget.edit.setText(str(current_file))
    widget.browse()

    assert captured["start"] == str(current_file)  # 已填值目录优先
    # 选择后把记忆目录更新到当前文件目录。
    assert settings.last_import_dir() == str(current_dir)


# ---------------------------------------------------------------------------
# MainWindow 导出框辅助（不弹真实对话框）
# ---------------------------------------------------------------------------


def test_export_dialog_default_and_remember(settings, tmp_path):
    from gif_node_studio.ui.ui import MainWindow

    # 借用 MainWindow 的导出框目录辅助（方法只依赖 self.settings），避免完整构造。
    class _FakeWindow:
        _export_dialog_default = MainWindow._export_dialog_default
        _remember_export_dir = MainWindow._remember_export_dir

    window = _FakeWindow()
    window.settings = settings

    # 无记忆 → 纯默认文件名（对话框落在程序当前目录，等同旧行为）。
    assert window._export_dialog_default("output.gif") == "output.gif"

    target = tmp_path / "exports"
    target.mkdir()
    settings.set_last_export_dir(str(target))
    assert window._export_dialog_default("output.gif") == str(target / "output.gif")
    assert window._export_dialog_default("sequence_.png") == str(target / "sequence_.png")

    # 选定导出目标 → 记忆其所在目录；空路径不记（目录须真实存在才记忆）。
    deep = tmp_path / "deep"
    deep.mkdir()
    window._remember_export_dir(str(deep / "a.gif"))
    assert settings.last_export_dir() == str(deep)
    window._remember_export_dir("")
    assert settings.last_export_dir() == str(deep)
