"""决策索引：解析 docs/decisions/NNNN.md（每条决策一个文件）的标题，得到「决策号 → (标题, 文件名)」。

测试与决策绑定（ADR-0150）：每条用例用 ``@pytest.mark.decision("146")`` 声明它守护的
决策；用例失败时 conftest 把决策标题与文档链接打印进失败输出，便于判断「破坏的是哪条
决策的契约」。
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

DECISIONS_DIR = Path(__file__).resolve().parent.parent / "docs" / "decisions"
_HEADING = re.compile(r"^# (\d+)\. (.+)$", re.MULTILINE)


@lru_cache(maxsize=1)
def decision_index() -> dict[str, tuple[str, str]]:
    """决策号 → (标题, 文件名)；键为不带前导零的十进制字符串。"""
    index: dict[str, tuple[str, str]] = {}
    for path in sorted(DECISIONS_DIR.glob("[0-9][0-9][0-9][0-9].md")):
        for number, title in _HEADING.findall(path.read_text(encoding="utf-8")):
            index[number] = (title.strip(), path.name)
    return index


def decision_numbers(item) -> list[str]:
    """用例声明的决策号（按声明顺序去重）。"""
    numbers: list[str] = []
    for mark in item.iter_markers("decision"):
        for number in mark.args:
            number = str(number)
            if number not in numbers:
                numbers.append(number)
    return numbers


def decision_lines(item) -> list[str]:
    """失败输出的决策说明行（标题 + 可跳转的文档锚点）。"""
    index = decision_index()
    lines = []
    for number in decision_numbers(item):
        title, volume = index.get(number, ("未在决策记录中找到该编号", ""))
        where = f"docs/decisions/{volume}#d{number}" if volume else "docs/decisions/"
        lines.append(f"[ADR-{int(number):04d}] {title}  ←  {where}")
    return lines
