"""节点检索关键词（NodeDefinition.keywords）与匹配口径（ADR-0180）。

- 全量节点契约：keywords 为 tuple[str]、全小写非空、无重复、不得是标题子串、不与其它节点标题相同；
- matches_query 口径：子串、多词 AND、忽略大小写、空查询恒真；
- 节点库过滤框：搜「开闭」「morph」「形态学 腐蚀」都能命中形态学运算（且仅命中它）。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from gif_node_studio.nodes.definitions import NodeDefinition, matches_query
from gif_node_studio.nodes.registry import node_definitions

pytestmark = pytest.mark.decision("180")


def _visible_titles(window):
    return {
        button.text()
        for buttons in window.node_category_buttons.values()
        for button in buttons
        if button.isVisibleTo(window)
    }


def test_all_nodes_keywords_contract():
    definitions = node_definitions()
    titles = {definition.title for definition in definitions}
    for definition in definitions:
        keywords = definition.keywords
        assert isinstance(keywords, tuple), definition.kind
        for keyword in keywords:
            assert isinstance(keyword, str) and keyword and keyword.strip() == keyword, definition.kind
            assert keyword == keyword.lower(), (definition.kind, keyword)
            assert keyword not in definition.title.lower(), (definition.kind, keyword)
            assert keyword not in titles, (definition.kind, keyword)
        assert len(set(keywords)) == len(keywords), definition.kind


def test_matches_query_rules():
    definition = NodeDefinition(
        kind="demo",
        title="演示节点",
        category=None,
        icon=None,
        keywords=("开闭", "morph"),
    )
    assert matches_query(definition, "")
    assert matches_query(definition, "   ")
    assert matches_query(definition, "演示")
    assert matches_query(definition, "开闭")
    assert matches_query(definition, "MORPH")          # 忽略大小写
    assert matches_query(definition, "演示 开闭")       # 多词 AND，分别命中标题与关键词
    assert not matches_query(definition, "开闭 不存在")
    assert not matches_query(definition, "无关词")


def test_keyword_in_title_rejected_by_definition_validation():
    with pytest.raises(ValueError, match="已包含在标题"):
        NodeDefinition(kind="demo", title="形态学清理", category=None, icon=None, keywords=("形态学",))
    with pytest.raises(ValueError, match="全小写"):
        NodeDefinition(kind="demo", title="演示", category=None, icon=None, keywords=("Morph",))
    with pytest.raises(ValueError, match="重复"):
        NodeDefinition(kind="demo", title="演示", category=None, icon=None, keywords=("a", "a"))


def test_library_filter_finds_morphology_by_keyword(make_window):
    window = make_window()
    window.library_filter.setText("开闭")
    assert _visible_titles(window) == {"形态学运算"}
    window.library_filter.setText("morph")
    assert _visible_titles(window) == {"形态学运算"}
    window.library_filter.setText("形态学 腐蚀")
    assert _visible_titles(window) == {"形态学运算"}
    # 标题已含的词不进 keywords：搜「形态学」靠标题命中
    window.library_filter.setText("形态学")
    assert _visible_titles(window) == {"形态学运算"}
    window.library_filter.clear()
    # 默认全折叠（ADR-0191）：清空过滤后无可见按钮；点「全部展开」后为全部 69 个（68 节点 + 背景框）
    assert _visible_titles(window) == set()
    window.library_collapse_all_button.click()
    assert len(_visible_titles(window)) == 69
