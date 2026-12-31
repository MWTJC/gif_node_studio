#!/usr/bin/env python3
"""节点说明配图批量渲染（ADR-0207 配图 / ADR-0209 单图处理族）：母本 JSON → data/help/<kind>.png。

版式母本：`build_src/help_illustration/单图处理.json`
  「左原图 → 绿箭头 → 右效果」的全参数化方案：「单倍高度」= 256 带动画布 512×256、
  两张素材的缩放百分比与箭头缩放系数；效果分支上的「锐化（USM）」是占位效果节点。

本脚本按 `build_src/help_illustration/specs.json`（kind → 演示参数，下拉写显示标签）
把占位效果节点换成目标节点，套上演示参数，写临时方案 → 调 CLI 渲染 → 复制产物为
`data/help/<kind>.png`。母本与 specs 都在 git 里：改 json / 改参数即可重新出图。

用法（在仓库根执行）::

    uv run python scripts/render_help_illustrations.py              # 渲染 specs.json 里的全部 kind
    uv run python scripts/render_help_illustrations.py brightness invert   # 只渲染指定 kind
    uv run python scripts/render_help_illustrations.py --out DIR    # 输出目录（默认 src/gif_node_studio/data/help）
    uv run python scripts/render_help_illustrations.py --keep DIR   # 保留中间方案与运行目录（排查用）

退出码：全部成功 0；有 kind 失败 1（逐条打印失败原因）。
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ILLUSTRATION_DIR = REPO / "build_src" / "help_illustration"
TEMPLATE_PATH = ILLUSTRATION_DIR / "单图处理.json"
SPECS_PATH = ILLUSTRATION_DIR / "specs.json"
DEFAULT_OUT_DIR = REPO / "src" / "gif_node_studio" / "data" / "help"
EFFECT_NODE_TYPE = "anime_gif.UnsharpNode"  # 母本里的占位效果节点


def kind_type_map() -> dict[str, str]:
    """kind → type_（anime_gif.<类名>），来自注册表（唯一事实源，不手抄类名）。"""
    sys.path.insert(0, str(REPO / "src"))
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets

    if QtWidgets.QApplication.instance() is None:
        QtWidgets.QApplication(["render-help-illustration"])
    from gif_node_studio.nodes.registry import NODE_CLASSES

    mapping: dict[str, str] = {}
    for node_class in NODE_CLASSES:
        definition = node_class().definition
        mapping[definition.kind] = f"{node_class.__identifier__}.{node_class.__name__}"
    return mapping


def build_solution(mother: dict, type_: str, title: str, params: dict, output_dir: Path) -> dict:
    """把母本里的占位效果节点换成目标节点，并改写输出路径。"""
    solution = copy.deepcopy(mother)
    placeholders = 0
    for node in solution["nodes"].values():
        if node["type_"] == EFFECT_NODE_TYPE:
            node["type_"] = type_
            node["name"] = title
            node["custom"] = {**params, "node_parameters": dict(params)}
            placeholders += 1
        if node["type_"].endswith("PathExportNode"):
            node["custom"]["output_path"] = str(output_dir)
            node["custom"]["node_parameters"]["output_path"] = str(output_dir)
    if placeholders != 1:
        raise ValueError(f"母本里应有且只有 1 个占位效果节点，实有 {placeholders} 个")
    return solution


def render_one(kind: str, type_: str, title: str, params: dict, mother: dict, out_dir: Path, keep: Path | None) -> Path:
    work = keep if keep is not None else Path(tempfile.mkdtemp(prefix=f"help_illu_{kind}_"))
    work.mkdir(parents=True, exist_ok=True)
    frames_dir = work / "frames"
    frames_dir.mkdir(exist_ok=True)
    solution_path = work / f"{kind}.json"
    solution_path.write_text(
        json.dumps(build_solution(mother, type_, title, params, frames_dir), ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    cache_root = work / "cli_cache"
    env = dict(os.environ, PYTHONPATH=str(REPO / "src"), QT_QPA_PLATFORM="offscreen")
    result = subprocess.run(
        [sys.executable, "-m", "gif_node_studio", "--cli", "--cache", str(cache_root), "--solution", str(solution_path)],
        cwd=str(REPO), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(f"CLI 失败（退出码 {result.returncode}）：{(result.stdout + result.stderr)[-600:]}")
    frame = frames_dir / "frame_000000.png"
    if not frame.is_file():
        raise RuntimeError(f"未产出 frame_000000.png：{frames_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{kind}.png"
    shutil.copyfile(frame, target)
    if keep is None:
        shutil.rmtree(work, ignore_errors=True)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="节点说明配图批量渲染（母本 JSON → data/help/<kind>.png）")
    parser.add_argument("kinds", nargs="*", help="只渲染这些 kind（缺省 = specs.json 里全部）")
    parser.add_argument("--out", default=str(DEFAULT_OUT_DIR), help="输出目录")
    parser.add_argument("--keep", default=None, help="保留中间方案/运行目录到此路径（排查用）")
    args = parser.parse_args(argv)

    mother = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
    specs = json.loads(SPECS_PATH.read_text(encoding="utf-8"))
    specs = {k: v for k, v in specs.items() if not k.startswith("_")}
    types = kind_type_map()
    from gif_node_studio.nodes.registry import node_definitions

    titles = {definition.kind: definition.title for definition in node_definitions()}

    kinds = args.kinds or list(specs)
    out_dir = Path(args.out)
    keep = Path(args.keep) if args.keep else None
    failures: list[str] = []
    for kind in kinds:
        if kind not in specs:
            failures.append(f"{kind}: specs.json 里没有这个 kind")
            continue
        if kind not in types:
            failures.append(f"{kind}: 不是已注册节点 kind")
            continue
        try:
            target = render_one(kind, types[kind], titles.get(kind, kind), specs[kind], mother, out_dir, keep)
            print(f"[成功] {kind} → {target}")
        except Exception as exc:  # 逐条报错，不中断整批
            failures.append(f"{kind}: {exc}")
            print(f"[失败] {kind}: {exc}")
    if failures:
        print(f"完成：成功 {len(kinds) - len(failures)}，失败 {len(failures)}")
        return 1
    print(f"完成：成功 {len(kinds)}，失败 0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
