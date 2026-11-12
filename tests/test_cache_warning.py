"""缓存超限状态栏警告（ADR-0130）测试。

- ``cache_usage_warning_text``：纯文本（无 emoji/特殊符号——用户需求：特殊
  字符会拖慢带该文本控件的软件初始化）且含用量/上限/建议；
- ``post_run_cache_message``：超过设定上限 → 警告优先于自动清理提示；
  未超限但发生过淘汰 → 清理提示；否则 None（不打扰，维持「节点运行完成」）。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from gif_node_studio.ui.ui import cache_usage_warning_text, post_run_cache_message

GIB = 1024 * 1024 * 1024
EVICTION_NOTE = "缓存超限，已自动清理 3 项（1.50 GiB）"
SPECIAL_CHARS = ("⚠", "❗", "😀", "🔴", "✅", "🚫")

pytestmark = pytest.mark.decision("130")


def test_warning_text_plain_and_informative():
    msg = cache_usage_warning_text(5 * GIB, 4 * GIB)
    assert "缓存用量" in msg
    assert "5.00 GiB" in msg
    assert "4.00 GiB" in msg
    assert "超过设定上限" in msg
    assert "请清理缓存或调高设置中的缓存上限" in msg
    for char in SPECIAL_CHARS:
        assert char not in msg  # 纯文本：不使用 emoji 等特殊符号


def test_warning_text_zero_safe():
    msg = cache_usage_warning_text(0, 0)
    assert "0 B" in msg


def test_post_run_over_limit_prefers_warning():
    msg = post_run_cache_message(EVICTION_NOTE, 5 * GIB, 4 * GIB)
    assert msg is not None
    assert "超过设定上限" in msg
    assert "已自动清理" not in msg  # 超限警告优先于清理提示


def test_post_run_under_limit_shows_note():
    assert post_run_cache_message(EVICTION_NOTE, 2 * GIB, 4 * GIB) == EVICTION_NOTE
    assert post_run_cache_message(None, 2 * GIB, 4 * GIB) is None


def test_post_run_no_limit_passthrough_note():
    # 未读到限额（运行前未设置）时不做超限判定，保留清理提示语义。
    assert post_run_cache_message(EVICTION_NOTE, None, None) == EVICTION_NOTE
    assert post_run_cache_message(None, 5 * GIB, None) is None
