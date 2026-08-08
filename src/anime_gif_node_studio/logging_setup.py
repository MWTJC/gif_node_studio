from __future__ import annotations

from pathlib import Path

from loguru import logger

from .paths import app_root_dir

_configured = False


def logs_dir() -> Path:
    """日志目录：软件根目录下的 ``logs``。"""
    path = app_root_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def setup_logging() -> None:
    """配置 loguru 文件日志（进程内幂等，可重复调用）。

    - 位置：软件根目录 ``logs/app.log``（打包后为 exe 目录下的 logs）；
    - 轮转：单文件达到 **1 MB** 即轮转并**只保留最新一份**（旧日志被覆盖，
      磁盘占用 ≈ 1 MB）；``enqueue=True`` 使工作线程中的日志调用线程安全；
    - 默认 stderr sink 保留：开发时 `uv run` 终端同样可见日志。
    """
    global _configured
    if _configured:
        return
    logger.add(
        logs_dir() / "app.log",
        rotation="1 MB",
        retention=1,
        encoding="utf-8",
        enqueue=True,
        format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {name}:{function}:{line} | {message}",
    )
    _configured = True
    logger.info("日志已初始化：{}", logs_dir() / "app.log")
