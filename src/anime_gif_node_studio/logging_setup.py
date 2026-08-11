from __future__ import annotations

import faulthandler
from pathlib import Path

from loguru import logger

from .paths import app_root_dir

_configured = False
_FH_FILE: object | None = None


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


def install_hang_diagnostics() -> None:
    """卡死诊断：进程挂起 30 秒后自动转储全部线程的 Python 栈到日志。

    ``faulthandler.dump_traceback_later`` 的看门狗运行在独立线程
    （Windows 用 WaitForSingleObject 等待），不依赖 Qt 事件循环；转储会
    打印每个线程当前执行的 Python 帧。若卡死在 Wand/ImageMagick 原生
    调用内部，则显示进入该调用的最后一帧——足以定位「卡死」发生在哪个
    节点、哪一步操作（如 quantize / coalesce / save / PNG 导出），
    无需 C 级排查。

    ``repeat=True``：卡死期间每 30 秒再转储一次，便于观察栈是否变化
    （栈变化 = 仍在推进或极慢；栈纹丝不动 = 真正挂死）。
    """
    global _FH_FILE
    if _FH_FILE is not None:
        return
    try:
        # 保持文件句柄引用，防止 faulthandler 内部持有的文件对象被 GC 关闭。
        _FH_FILE = (logs_dir() / "faulthandler.log").open(
            "a", encoding="utf-8", buffering=1
        )
        faulthandler.dump_traceback_later(30, repeat=True, file=_FH_FILE)
        logger.info("faulthandler 卡死诊断已安装：挂起 30s 后转储线程栈 → logs/faulthandler.log")
    except Exception:
        logger.exception("faulthandler 诊断安装失败（不影响启动）")
