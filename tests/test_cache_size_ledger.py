"""缓存大小增量账本（_CacheSizeLedger）回归测试。

背景（性能回归，见 _perf_probe/time_cache_scan.py 实测）：cache_size /
total_cache_size 原实现是 rglob("*") + 逐文件 stat 求和，在 GUI 线程执行。
缓存里文件一多（格式化节点物化 6000 帧/200MB），单次遍历约 0.5 s，设置
对话框打开时 + 每秒各跑一次 → 界面明显卡顿。本组测试锁定「读 O(1)」的契约：
账本就绪后 cache_size/total_cache_size 不应再走 rglob/stat。

覆盖：
- refresh_node_cache_size 后 cache_size 读账本（不 stat）【O(1) 契约】；
- total_cache_size 重建后就绪（不 stat）【O(1) 契约】；
- 多节点累计正确、clear_workspace / clear_cache 后对账一致；
- enforce_cache_limit 淘汰旧 job 后账本经 refresh_cache_ledger 重建一致，
  且每节点最新 job（保护对象）不被淘汰。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from gif_node_studio.media.backend import MediaBackend

FRAME_BYTES = 64

pytestmark = pytest.mark.decision("53")


def _write_job(node_ws, name: str, count: int, size: int = FRAME_BYTES) -> None:
    job = node_ws / f"{name}_abcdef1234"
    job.mkdir(parents=True, exist_ok=True)
    for i in range(count):
        (job / f"frame_{i:04d}.png").write_bytes(b"x" * size)


def _assert_walk_raises(monkeypatch) -> None:
    """把 _sum_path_bytes 变成「被调用就抛错」——证明读取没走目录遍历。"""

    def _boom(_path):
        raise AssertionError("cache_size/total_cache_size 不应逐文件 stat（O(1) 契约被破坏）")

    monkeypatch.setattr("gif_node_studio.media.backend_cache._sum_path_bytes", _boom)


def _make_backend(tmp_path) -> MediaBackend:
    root = tmp_path / "cache"
    root.mkdir()
    root_backend = MediaBackend(str(root), str(root))
    return root_backend, root_backend


def test_cache_size_is_o1_after_refresh(tmp_path, monkeypatch):
    backend, _ = _make_backend(tmp_path)
    node = backend.for_node("node_A")
    _write_job(node.workspace, "job", 3)
    node.refresh_node_cache_size()  # 账本含 node_A（工作线程语义）

    _assert_walk_raises(monkeypatch)
    assert backend.for_node("node_A").cache_size() == 3 * FRAME_BYTES  # O(1)


def test_total_cache_size_o1_after_rebuild(tmp_path, monkeypatch):
    backend, _ = _make_backend(tmp_path)
    na = backend.for_node("node_A")
    nb = backend.for_node("node_B")
    _write_job(na.workspace, "jobA", 2)
    _write_job(nb.workspace, "jobB", 4)
    backend.refresh_cache_ledger()  # 全量重建（工作线程语义）

    _assert_walk_raises(monkeypatch)
    assert backend.total_cache_size() == 6 * FRAME_BYTES  # O(1)


def test_cache_size_falls_back_to_walk_when_unmeasured(tmp_path):
    """无账本条目的节点（从未运行）回退一次单节点统计：语义不变，只是不 O(1)。"""
    backend, _ = _make_backend(tmp_path)
    node = backend.for_node("node_A")
    _write_job(node.workspace, "job", 2, 30)
    # 未 refresh → 账本无 node_A → cache_size 回退统计并记住。
    assert node.cache_size() == 2 * 30
    assert backend.for_node("node_A").cache_size() == 2 * 30  # 已记住 → 不再重复
    assert backend.for_node("node_B").cache_size() == 0  # 空工作区 → 0


def test_multi_node_and_clear_consistency(tmp_path):
    backend, _ = _make_backend(tmp_path)
    na = backend.for_node("node_A")
    nb = backend.for_node("node_B")
    _write_job(na.workspace, "jobA", 3, 20)
    _write_job(nb.workspace, "jobB", 5, 20)
    backend.refresh_cache_ledger()

    assert na.cache_size() == 3 * 20
    assert nb.cache_size() == 5 * 20
    assert backend.total_cache_size() == 8 * 20

    # 清空整个缓存（根）：账本应已知为 0。
    backend.clear_workspace()
    assert backend.total_cache_size() == 0
    assert na.cache_size() == 0

    # 再写入并只删单个节点工作区：该节点账本条目应被移除，其余保留。
    _write_job(na.workspace, "jobA", 2, 20)
    _write_job(nb.workspace, "jobB", 3, 20)
    backend.refresh_cache_ledger()
    nb.clear_cache()
    assert nb.cache_size() == 0
    # nb 已删 → 账本条目移除，total 只剩 node_A。
    assert backend.total_cache_size() == 2 * 20


def test_enforce_protects_latest_job_and_ledger_stays_consistent(tmp_path):
    backend, _ = _make_backend(tmp_path)
    node_a = backend.for_node("node_A")
    _write_job(node_a.workspace, "jobA", 100, 10)  # 1000 B；单节点唯一 job → 最新，受保护
    backend.refresh_cache_ledger()

    # 唯一 job 即便超出触发阈值也不该被删（保护规则）。
    freed, removed = backend.enforce_cache_limit(500)
    assert removed == 0
    assert freed == 0
    assert node_a.cache_size() == 1000

    # node_B：两个 job，旧的（可淘汰）+ 最新的（保留）。
    node_b = backend.for_node("node_B")
    old = node_b.workspace / "old_deadbeef01"
    old.mkdir(parents=True, exist_ok=True)
    (old / "frame_0000.png").write_bytes(b"x" * 500)  # 500 B（mtime 强制为旧）
    latest = node_b.workspace / "latest_abcdef1234"
    latest.mkdir(parents=True, exist_ok=True)
    (latest / "frame_0000.png").write_bytes(b"x" * 100)  # 100 B（最新，保留）
    os.utime(old, (1, 1))  # 让 old 明显更旧 → 成为可淘汰候选
    backend.refresh_cache_ledger()
    assert node_b.cache_size() == 600

    total_before = backend.total_cache_size()  # 1600
    freed, removed = backend.enforce_cache_limit(500)  # target=400；total>400
    assert removed == 1
    assert freed == 500
    backend.refresh_cache_ledger()  # 模拟 _execute_step 的淘汰后重建
    assert node_a.cache_size() == 1000  # 最新 job 未被动
    assert node_b.cache_size() == 100
    assert backend.total_cache_size() == 1100
    assert backend.total_cache_size() < total_before
