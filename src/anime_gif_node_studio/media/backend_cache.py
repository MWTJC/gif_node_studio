"""MediaBackend 缓存管理 mixin：工作区清理、缓存统计与超限淘汰。"""

from __future__ import annotations

import re
import shutil
import time
from pathlib import Path


class MediaBackendCacheMixin:
    """缓存/工作区管理（MediaBackend 的一部分）。"""

    def clear_workspace(self) -> None:
        self.workspace.mkdir(parents=True, exist_ok=True)
        for child in self.workspace.iterdir():
            self._remove_path(child)



    def clear_cache(self) -> None:
        if self.workspace == self.root_workspace:
            self.clear_workspace()
            return
        self._remove_path(self.workspace)



    def snapshot_workspace(self) -> list[Path]:
        """列出本节点工作区顶层的既有产物（上一次运行留下的缓存）。

        在节点重新运行前调用；执行成功后把这些条目交给
        :meth:`clear_previous_run` 删除。
        """
        if not self.workspace.exists():
            return []
        return list(self.workspace.iterdir())



    def clear_previous_run(self, snapshot: list[Path], keep: set[Path] | None = None) -> None:
        """删除节点重新运行前的旧缓存（尽力而为，失败不中断运行）。

        ``snapshot`` 须在本次运行开始前捕获；``keep`` 中的路径跳过
        （例如被本次运行原地覆盖的固定文件 gif_export 的 preview.gif）。
        """
        keep = keep or set()
        for path in snapshot:
            if path in keep:
                continue
            try:
                self._remove_path(path)
            except Exception:
                pass

    @staticmethod


    def _remove_path(path: Path, attempts: int = 5) -> None:
        """Remove a cache path, tolerating short Windows handle-release races."""
        for attempt in range(attempts):
            try:
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink(missing_ok=True)
                return
            except FileNotFoundError:
                return
            except PermissionError:
                if attempt == attempts - 1:
                    raise
                time.sleep(0.05 * (attempt + 1))



    def cache_size(self) -> int:
        if not self.workspace.exists():
            return 0
        return sum(path.stat().st_size for path in self.workspace.rglob("*") if path.is_file())

    # ------------------------------------------------------------------
    # 缓存总量限制（用户需求：缓存总大小上限，超限自动淘汰最旧中间缓存）
    # ------------------------------------------------------------------

    # job 目录命名：_job_dir 生成 ``<prefix>_<uuid4().hex[:10]>``，末尾为
    # 10 位十六进制。固定缓存（preview.gif / preview_frames 等）不含该后缀，
    # 天然区分「可淘汰的中间产物」与「必须保留的固定缓存」。
    _JOB_DIR_RE = re.compile(r"^.+_[0-9a-f]{10}$")



    def total_cache_size(self) -> int:
        """整个缓存根（root_workspace）下所有文件的字节总和。"""
        if not self.root_workspace.exists():
            return 0
        return sum(path.stat().st_size for path in self.root_workspace.rglob("*") if path.is_file())



    def _collect_evictable_jobs(self) -> tuple[list[Path], int]:
        """收集可淘汰的 job 目录与当前总大小（供 enforce_cache_limit 与测试用）。

        保护规则（不进入淘汰候选）：
        - 每个节点工作区（``root/nodes/<id>/``）下**最新**（mtime 最大）的
          job 目录——预览/帧滑条依赖它；
        - 非 job 条目（名字不含 ``<prefix>_<10位hex>`` 的目录/文件，即
          导出固定缓存 preview.gif / preview_frames 等）。
        返回 ``(候选 job 目录列表, 当前总字节数)``；候选按 mtime 从旧到新排序。
        """
        total = self.total_cache_size()
        candidates: list[Path] = []
        nodes_dir = self.root_workspace / "nodes"
        if not nodes_dir.is_dir():
            return candidates, total
        for node_dir in nodes_dir.iterdir():
            if not node_dir.is_dir():
                continue
            jobs = [
                path
                for path in node_dir.iterdir()
                if path.is_dir() and self._JOB_DIR_RE.match(path.name)
            ]
            if not jobs:
                continue
            latest = max(jobs, key=lambda path: path.stat().st_mtime)
            candidates.extend(job for job in jobs if job is not latest)
        candidates.sort(key=lambda path: path.stat().st_mtime)
        return candidates, total



    def enforce_cache_limit(self, limit_bytes: int, *, keep_fraction: float = 0.8) -> tuple[int, int]:
        """缓存总大小超限时淘汰最旧中间缓存，返回 ``(已清理字节, 已清理条目数)``。

        - 只有总量 > ``limit_bytes × keep_fraction`` 才动手（回退系数避免
          临界抖动）；保留规则见 ``_collect_evictable_jobs``（每节点最新
          job + 固定缓存不淘汰）；
        - 逐个按 mtime 从旧到新删除 job 目录，删除尽力而为
          （``_remove_path`` 容忍 Windows 句柄竞争），失败跳过不中断；
        - 未超限时零开销（只做一次 rglob 统计，不扫描节点目录）。
        """
        limit_bytes = max(0, int(limit_bytes))
        target = limit_bytes * max(0.0, min(1.0, keep_fraction))
        candidates, total = self._collect_evictable_jobs()
        if total <= target or not candidates:
            return (0, 0)
        freed = 0
        removed = 0
        for job in candidates:
            if total - freed <= target:
                break
            size = sum(path.stat().st_size for path in job.rglob("*") if path.is_file())
            try:
                self._remove_path(job)
            except Exception:
                continue  # 文件占用等删除失败：跳过该条目，不中断淘汰
            freed += size
            removed += 1
        return (freed, removed)
