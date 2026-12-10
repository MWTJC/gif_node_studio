"""入口守卫：ELK 的 spawn worker 会以 ``__mp_main__`` 重跑入口模块（ADR-0152）。

``py-visactor-elk`` 用 ``multiprocessing`` 的 spawn 起布局 worker；Windows 的 spawn
会以 ``runpy.run_path(main_path, run_name="__mp_main__")`` 重新执行主脚本的顶层代码。
入口没有 ``if __name__ == "__main__":`` 守卫时，worker 子进程会把 GUI 再启动一次
（实测：ELK 布局在应用里必失败/挂死）。本用例用 runpy 精确复现该行为。
"""

from __future__ import annotations

import runpy
from pathlib import Path

import pytest

import gif_node_studio

pytestmark = pytest.mark.decision("152")

ENTRY = Path(__file__).resolve().parent.parent / "src" / "gif_node_studio" / "__main__.py"


def test_entry_module_does_not_boot_main_as_mp_main(monkeypatch) -> None:
    called: list[int] = []
    monkeypatch.setattr(gif_node_studio, "main", lambda: called.append(1) or 0)

    runpy_result = runpy.run_path(str(ENTRY), run_name="__mp_main__")

    assert runpy_result is not None, "runpy 未执行入口模块"
    assert not called, (
        "入口模块在 __mp_main__ 下调用了 main()：spawn worker 子进程会再启动一次 GUI"
        "（ADR-0152 的 ELK 布局依赖入口守卫）"
    )
