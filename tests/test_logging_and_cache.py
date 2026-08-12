"""软件日志（loguru，软件根目录 logs/，1 MB 覆盖）与临时缓存管理测试。

- ``setup_logging`` 把文件 sink 绑到 ``app_root_dir()/logs/app.log``，单文件 1 MB 轮转并只保留最新一份；
- 默认缓存目录常量 = ``app_root_dir()/cache``；``MainWindow`` 无 workspace 参数时
  工作区 = 设置里的缓存目录（可在设置对话框修改，下次启动生效）；
- 缓存总量限制：``backend.enforce_cache_limit`` 超限自动淘汰最旧中间缓存
  （保留各节点最新 job 与导出固定缓存），运行后状态栏给出提示；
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


def test_default_cache_dir_under_app_root():
    """默认缓存目录常量 = 软件根目录 cache/（settings_manager.DEFAULT_CACHE_DIR）。"""
    from pathlib import Path

    from anime_gif_node_studio.paths import app_root_dir
    from anime_gif_node_studio.settings_manager import DEFAULT_CACHE_DIR

    assert Path(DEFAULT_CACHE_DIR) == Path(app_root_dir()) / "cache"


# ---------------------------------------------------------------------------
# faulthandler 诊断：时间戳写入 / 心跳 / 不稳定观察者
# ---------------------------------------------------------------------------


def test_dump_thread_stacks_prefixes_each_line():
    """线程栈转储每行前加 loguru 风格时间戳（YYYY-MM-DD HH:MM:SS.mmm | …）。"""
    import io

    from anime_gif_node_studio.logging_setup import _dump_thread_stacks

    sink = io.StringIO()
    _dump_thread_stacks(sink)
    content = sink.getvalue()
    lines = content.splitlines()
    assert any("Thread 0x" in line for line in lines), "应包含各线程栈标题"
    assert any('File "' in line or " in " in line for line in lines), "应包含 Python 帧行"
    for line in lines:
        if not line:
            continue  # 线程之间的空行分隔（无时间戳）
        assert line.startswith("20"), f"每行应有时间戳：{line!r}"
        assert " | " in line


def test_heartbeat_stale_detection():
    """heartbeat() 刷新心跳；心跳过期判定随阈值变化。"""
    from anime_gif_node_studio import logging_setup

    logging_setup.heartbeat()
    assert logging_setup.heartbeat_stale(threshold=0.001) is False

    # 把心跳拨回过去 → 超过阈值即视为疑似卡死。
    old = logging_setup._last_heartbeat
    logging_setup._last_heartbeat = old - 60.0
    try:
        assert logging_setup.heartbeat_stale(threshold=30.0) is True
        assert logging_setup.heartbeat_stale(threshold=120.0) is False
    finally:
        logging_setup._last_heartbeat = old


def test_watchdog_tick_notifies_observer_on_stale_heartbeat(tmp_path):
    """疑似卡死（转储 + 心跳过期）→ 写标记行并通知观察者；心跳正常时不通知。"""
    from anime_gif_node_studio import logging_setup

    sink = tmp_path / "fh.log"
    raw = sink.open("a", encoding="utf-8")
    notified = []
    logging_setup.add_faulthandler_observer(notified.append)
    old_file = logging_setup._fh_file
    logging_setup._fh_file = raw
    try:
        # 心跳正常：转储写入不通知。
        logging_setup.heartbeat()
        logging_setup._watchdog_tick()
        assert notified == []

        # 心跳过期：写标记行 + 通知观察者。
        old = logging_setup._last_heartbeat
        logging_setup._last_heartbeat = old - 120.0
        try:
            logging_setup._watchdog_tick()
        finally:
            logging_setup._last_heartbeat = old
        assert len(notified) == 1
        content = sink.read_text(encoding="utf-8")
        assert "疑似卡死" in content, "转储文件应含不稳定标记行"
        assert "疑似卡死" in notified[0]
    finally:
        logging_setup._fh_file = old_file
        raw.close()


def test_faulthandler_log_rotates_at_size_cap(tmp_path, monkeypatch):
    """转储文件超上限 → 轮转为 faulthandler.log.1 并重开新文件（只留最新）。"""
    from anime_gif_node_studio import logging_setup

    monkeypatch.setattr(logging_setup, "FAULTHANDLER_ROTATE_BYTES", 200)
    monkeypatch.setattr(logging_setup, "logs_dir", lambda: tmp_path)

    path = tmp_path / "faulthandler.log"
    old_file = logging_setup._fh_file
    raw = path.open("a", encoding="utf-8")
    raw.write("x" * 300)  # 已超上限
    raw.flush()
    logging_setup._fh_file = raw
    try:
        logging_setup._rotate_if_needed()

        assert (tmp_path / "faulthandler.log.1").exists(), "旧内容应轮转为 .1"
        assert "x" * 300 in (tmp_path / "faulthandler.log.1").read_text(encoding="utf-8")[:400]
        new_file = logging_setup._fh_file
        assert new_file is not raw, "应重开新文件句柄"
        assert path.stat().st_size < 300  # 新文件不再是 300 字节旧内容
        new_file.close()

        # 未超限不轮转
        raw2 = path.open("a", encoding="utf-8")
        raw2.write("abc")
        raw2.flush()
        old_raw2 = raw2
        logging_setup._fh_file = raw2
        logging_setup._rotate_if_needed()
        assert logging_setup._fh_file is old_raw2, "未超限不应轮转"
        raw2.close()
    finally:
        logging_setup._fh_file = old_file
        raw.close()


def test_mainwindow_uses_settings_cache_dir(tmp_path):
    """MainWindow 无 workspace 参数时，backend 工作区 = 设置的缓存目录（下次启动生效）。"""
    from anime_gif_node_studio.settings_manager import SettingsManager
    from anime_gif_node_studio.ui import MainWindow

    settings = SettingsManager(str(tmp_path / "settings.ini"))
    custom = tmp_path / "my_cache"
    settings.set_cache_dir(str(custom))
    window = MainWindow(  # workspace=None → 读设置里的缓存目录
        settings=settings,
    )
    try:
        assert str(window.backend.workspace) == str(custom.resolve())
    finally:
        window.worker.shutdown()
        window.close()


# ---------------------------------------------------------------------------
# 缓存总量限制（backend.enforce_cache_limit：超限淘汰最旧中间缓存）
# ---------------------------------------------------------------------------


def _make_job_dir(root, node_id: str, name: str, size: int):
    """在 root/nodes/<node_id>/ 下构造一个 job 目录（内含 size 字节的帧文件）。"""
    job = root / "nodes" / node_id / name
    job.mkdir(parents=True, exist_ok=True)
    (job / "frame_000000.png").write_bytes(b"\x00" * size)
    return job


def test_total_cache_size_sums_all_files(tmp_path):
    """total_cache_size 统计缓存根下全部文件（含固定缓存）。"""
    from anime_gif_node_studio.backend import MediaBackend

    backend = MediaBackend(tmp_path / "root")
    root = backend.root_workspace
    _make_job_dir(root, "node_a", "format_aaaaaaaaaa", 100)
    _make_job_dir(root, "node_b", "format_bbbbbbbbbb", 200)
    (root / "nodes" / "node_a" / "preview.gif").write_bytes(b"\x01" * 50)
    assert backend.total_cache_size() == 350


def test_enforce_cache_limit_evicts_oldest_keeps_latest_and_fixed(tmp_path):
    """淘汰只删最旧 job：保留每节点最新 job 与固定缓存，其余按 mtime 从旧到新删。"""
    import os

    from anime_gif_node_studio.backend import MediaBackend

    backend = MediaBackend(tmp_path / "root")
    root = backend.root_workspace
    old = _make_job_dir(root, "node_a", "format_aaaa111111", 400)
    latest = _make_job_dir(root, "node_a", "format_aaaa222222", 400)
    fixed = root / "nodes" / "node_a" / "preview.gif"
    fixed.write_bytes(b"\x01" * 100)
    base = 1_700_000_000.0
    os.utime(old, (base, base))
    os.utime(latest, (base + 10, base + 10))

    # 总量 900 > 限额 1000×0.8=800 → 淘汰最旧 old（400）→ 剩 500 ≤ 800。
    freed, removed = backend.enforce_cache_limit(limit_bytes=1000)
    assert (freed, removed) == (400, 1)
    assert not old.exists()
    assert latest.is_dir() and fixed.is_file()
    assert backend.total_cache_size() == 500


def test_enforce_cache_limit_keeps_latest_per_node(tmp_path):
    """多个节点各有新旧 job 时：每节点保留最新，旧 job 按 mtime 全局淘汰。"""
    import os

    from anime_gif_node_studio.backend import MediaBackend

    backend = MediaBackend(tmp_path / "root")
    root = backend.root_workspace
    a_old = _make_job_dir(root, "node_a", "format_aa11111111", 300)
    a_new = _make_job_dir(root, "node_a", "format_aa22222222", 300)
    b_job = _make_job_dir(root, "node_b", "format_bb11111111", 300)
    base = 1_700_000_000.0
    os.utime(a_old, (base, base))
    os.utime(a_new, (base + 10, base + 10))
    os.utime(b_job, (base + 20, base + 20))

    # 总量 900 > 目标 800 → 只淘汰最旧的 a_old（300）→ 剩 600。
    freed, removed = backend.enforce_cache_limit(limit_bytes=1000)
    assert (freed, removed) == (300, 1)
    assert not a_old.exists()
    assert a_new.is_dir() and b_job.is_dir()


def test_enforce_cache_limit_noop_under_limit(tmp_path):
    """未超限时不动任何缓存（零淘汰）。"""
    from anime_gif_node_studio.backend import MediaBackend

    backend = MediaBackend(tmp_path / "root")
    root = backend.root_workspace
    job = _make_job_dir(root, "node_a", "format_abc0000000", 100)
    freed, removed = backend.enforce_cache_limit(limit_bytes=1024 * 1024)
    assert (freed, removed) == (0, 0)
    assert job.is_dir()


def test_run_triggers_cache_eviction_note(tmp_path, monkeypatch):
    """端到端：运行节点后超限缓存被自动淘汰，状态栏给出提示（限额经设置注入）。"""
    import os

    from PIL import Image
    from PySide6 import QtCore

    from anime_gif_node_studio.settings_manager import SettingsManager
    from anime_gif_node_studio.ui import MainWindow

    settings = SettingsManager(str(tmp_path / "settings.ini"))
    cache_root = tmp_path / "cache_root"
    settings.set_cache_dir(str(cache_root))
    # 注入极小限额（绕过 set_cache_limit_mb 的下限钳制）：1 MB → 淘汰目标 0.8 MB。
    monkeypatch.setattr(settings, "cache_limit_mb", lambda: 1)

    window = MainWindow(settings=settings)
    try:
        # 预置 3 个旧 job（各 500 KB；同一节点下仅最新保留）→ 总量 1.5 MB 超限。
        base = 1_700_000_000.0
        for index, name in enumerate(("format_aaaaaaaaaa", "format_bbbbbbbbbb", "format_cccccccccc")):
            job = _make_job_dir(cache_root, "stale_node", name, 500 * 1024)
            os.utime(job, (base + index, base + index))

        # 最小图：静态序列输入 → 格式化。
        seq_dir = tmp_path / "seq"
        seq_dir.mkdir(exist_ok=True)
        for index in range(2):
            Image.new("RGBA", (8, 8), (0, 0, 0, 255)).save(seq_dir / f"frame_{index:06d}.png")
        input_node = window.create_node("image_sequence_input")
        window._params_changed(input_node, {"path": str(seq_dir / "frame_000000.png")})
        fmt = window.create_node("format")
        window._params_changed(fmt, {"scale_percent": 100})
        input_node.outputs()["格式化清单"].connect_to(fmt.inputs()["格式化清单"])

        loop = QtCore.QEventLoop()
        QtCore.QTimer.singleShot(60000, loop.quit)
        window.worker.succeeded.connect(loop.quit)
        window.worker.failed.connect(loop.quit)
        window.run_to(fmt)
        loop.exec()
        window.worker.succeeded.disconnect(loop.quit)
        window.worker.failed.disconnect(loop.quit)
        assert not window.worker.busy, "运行未完成（疑似挂起）"

        # 最旧 2 个 job 被删，最新 job 保留；状态栏提示已显示并消费清空。
        remaining = sorted(p.name for p in (cache_root / "nodes" / "stale_node").iterdir() if p.is_dir())
        assert remaining == ["format_cccccccccc"]
        assert "缓存超限" in window.statusBar().currentMessage()
        assert window._cache_eviction_note is None
    finally:
        window._release_previews(window.graph.all_nodes())
        window.worker.shutdown()
