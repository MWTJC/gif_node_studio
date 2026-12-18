"""测试与决策绑定（ADR-0150）：每条用例必须声明它守护的决策。

规则：`@pytest.mark.decision("N")` 的编号必须存在于 `docs/decisions/`；没有声明的用例
视为「与决策无关」——应按规则删除，或补上它真正守护的那条决策。
"""
from __future__ import annotations

import pytest

from _decision_index import decision_index, decision_numbers

pytestmark = pytest.mark.decision("150")


def test_every_test_declares_a_decision(request):
    unbound = [item.nodeid for item in request.session.items if not decision_numbers(item)]
    assert not unbound, (
        "以下用例未绑定决策（ADR-0150）：无关联应删除，有关联则加 "
        '@pytest.mark.decision("N")：\n' + "\n".join(unbound)
    )


def test_decision_markers_reference_recorded_decisions(request):
    index = decision_index()
    assert index, "未解析到任何决策记录（docs/decisions/*.md 的 `## N. 标题`）"
    unknown = sorted(
        {
            f"{item.nodeid} → ADR-{int(number):04d}"
            for item in request.session.items
            for number in decision_numbers(item)
            if number not in index
        }
    )
    assert not unknown, "用例引用了不存在的决策号：\n" + "\n".join(unknown)
