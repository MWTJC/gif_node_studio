"""软件日志（loguru，软件根目录 logs/，1 MB 覆盖）与临时缓存目录（软件根目录 cache/）测试。

- ``setup_logging`` 把文件 sink 绑到 ``app_root_dir()/logs/app.log``，单文件 1 MB 轮转并只保留最新一份；
- ``MainWindow`` 默认工作区为 ``app_root_dir()/cache``（打包后为 exe 目录下的 cache/）；
- 本文件按文件名排序在其它 MainWindow 测试之前运行：先把日志 sink 绑到临时目录，
  避免后续测试在真实项目根目录写 logs/。
"""

from __future__ import annotations

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtWidgets


@pytest.fixture(scope="session", autouse=True)
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    return app


def test_setup_logging_writes_to_app_root_logs(tmp_path, monkeypatch):
    """loguru 文件日志写入软件根目录 logs/app.log，内容可见。"""
    import anime_gif_node_studio.logging_setup as logging_setup
    from loguru import logger

    monkeypatch.setattr(logging_setup, "app_root_dir", lambda: tmp_path)
    logging_setup._configured = False  # 强制本测试重新绑定到临时目录
    logging_setup.setup_logging()
    logger.info("测试日志消息 42")

    log_file = tmp_path / "logs" / "app.log"
    deadline = time.time() + 3.0
    while time.time() < deadline:
        if log_file.exists() and "测试日志消息 42" in log_file.read_text(encoding="utf-8"):
            break
        time.sleep(0.05)
    assert log_file.exists()
    assert "测试日志消息 42" in log_file.read_text(encoding="utf-8")


def test_app_root_dir_points_to_project_root():
    """开发模式下软件根目录 = 项目根目录（src 的上上级）。"""
    from pathlib import Path

    from anime_gif_node_studio.paths import app_root_dir

    root = Path(app_root_dir())
    assert (root / "src" / "anime_gif_node_studio").is_dir()
    assert (root / "pyproject.toml").is_file()


def test_default_cache_dir_under_app_root(tmp_path, monkeypatch):
    """MainWindow 默认临时工作区位于软件根目录 cache/ 下。"""
    import anime_gif_node_studio.ui as ui_module
    from anime_gif_node_studio.settings_manager import SettingsManager
    from anime_gif_node_studio.ui import MainWindow

    monkeypatch.setattr(ui_module, "app_root_dir", lambda: tmp_path)
    window = MainWindow(  # workspace=None → app_root_dir()/cache
        settings=SettingsManager(str(tmp_path / "settings.ini")),
    )
    try:
        assert str(window.backend.workspace) == str(tmp_path / "cache")
        assert window.backend.workspace.parent == tmp_path
    finally:
        window.worker.shutdown()
        window.close()
