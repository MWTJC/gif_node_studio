"""重测分层契约（ADR-0178）：``slow`` marker 已注册，且 ADR 列出的慢用例都带标记。

覆盖：
- pytest 配置里注册了 ``slow`` marker（``-m slow`` / ``-m "not slow"`` 可用）；
- ADR-0178 决定的慢用例清单（文件 → 用例名，整文件见 ``test_selftest.py``）都真的带
  ``@pytest.mark.slow``（函数级装饰器或该文件模块级 ``pytestmark`` 含 slow；AST 检查，
  不导入测试模块）；
- 名单外的用例不得带 slow 标记（防止整文件一刀切，把便宜的逻辑测也踢出快回路）。

口径（ADR-0178）：真实外部二进制 / 真实时间等待的播放与计时 / 子进程整启动才标 slow。
"""
from __future__ import annotations

import ast
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytestmark = pytest.mark.decision("178")

TESTS_DIR = Path(__file__).resolve().parent

# ADR-0178 的慢用例清单（函数名；test_selftest.py 是整文件模块级 slow）。
SLOW_TESTS: dict[str, set[str]] = {
    "test_preview_fps_limit.py": {
        "test_apng_player_fps_limit_drops_frames_keeps_timeline",
        "test_apng_player_without_limit_plays_native_rate",
        "test_apng_player_limit_switchable_while_playing",
        "test_panel_freezes_qmovie_when_cap_below_native",
        "test_panel_plays_qmovie_when_cap_above_native",
        "test_players_share_clock_when_capped",
        "test_apng_player_keeps_rate_when_each_tick_costs_most_of_frame",
    },
    "test_apng_preview_player.py": {
        "test_apng_player_plays_frames",
        "test_apng_player_pause_resume",
        "test_panel_dispatches_webp_to_qmovie",
        "test_panel_plays_exported_apng_product",
    },
    "test_gif_duration_analysis.py": {
        "test_export_gif_duration_matches_ffmpeg",
        "test_analysis_gif_frames_metadata_duration_diagnosis",
    },
    "test_selftest.py": {"test_selftest_initializes_and_exits_pass"},
}


def _is_marked_slow(source: str) -> set[str]:
    """返回该测试模块中带 slow 标记的用例函数名集合（函数级或模块级）。"""
    tree = ast.parse(source)
    module_slow = False
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "pytestmark":
                    module_slow = "slow" in ast.unparse(node.value)
    marked: set[str] = set()
    for node in tree.body:
        if not (isinstance(node, ast.FunctionDef) and node.name.startswith("test_")):
            continue
        function_slow = any(
            "pytest.mark.slow" in ast.unparse(decorator) for decorator in node.decorator_list
        )
        if module_slow or function_slow:
            marked.add(node.name)
    return marked


def test_slow_marker_is_registered(pytestconfig):
    entries = pytestconfig.getini("markers")
    assert any(entry.startswith("slow:") for entry in entries), (
        f"pytest 未注册 slow marker（tests/conftest.py pytest_configure）：{entries}"
    )


def test_slow_marked_tests_match_adr_table():
    actual: dict[str, set[str]] = {}
    for path in sorted(TESTS_DIR.glob("test_*.py")):
        marked = _is_marked_slow(path.read_text(encoding="utf-8"))
        if marked:
            actual[path.name] = marked
    assert actual == SLOW_TESTS, (
        "slow 标记集合与 ADR-0178 清单不一致（新增慢用例请同步 ADR-0178 与本表）：\n"
        f"多标：{ {k: v - SLOW_TESTS.get(k, set()) for k, v in actual.items()} }\n"
        f"漏标：{ {k: v - actual.get(k, set()) for k, v in SLOW_TESTS.items()} }"
    )
