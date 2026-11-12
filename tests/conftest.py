"""pytest 全局配置：**测试与决策绑定**（ADR-0150）。

- 每条用例必须用 ``@pytest.mark.decision("N")``（可多个）声明它守护的决策；
  没有关联决策的用例应删除（`test_decision_binding.py` 会逐条点出漏网的）。
- 用例失败时把该决策的标题与文档锚点打印进失败输出，先看「破坏了哪条决策」，
  再读断言。
"""
from __future__ import annotations

import pytest

from _decision_index import decision_lines


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        'decision(*numbers): 用例守护的决策号（docs/decisions/NN-MM.md#dN），如 "146"',
    )


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report.when != "call" or not report.failed:
        return
    lines = decision_lines(item)
    if lines:
        report.sections.insert(0, ("决策关联", "\n".join(lines)))
