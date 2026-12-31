#!/usr/bin/env python3
"""节点说明配图渲染：build_src/help_illustration/ 的下源 → data/help/<kind>.png。

两类来源（同一目录，都是 git 里的设计源）：

1. **单图处理族**（ADR-0209）：母本 `单图处理.json`（「左原图 → 绿箭头 → 右效果」参数化版式，
   单倍高度 256，效果分支上是占位的「锐化（USM）」）+ `specs.json`（kind → 演示参数）。
   本脚本按 specs 替换占位效果节点并套参数；
2. **整图族**（ADR-0211）：`<kind>.json` —— 每个节点一份完整方案（通道分离 / 通道合并 /
   A 通道分离 / A 通道合并 / 格式化 …），文件名 stem 即节点 kind，原样渲染
   （只改写「输出到路径」到临时目录）。

两类都经 `--cli` 跑真实执行链；产物 `frame_000000.png` 复制为目标目录的 `<kind>.png`。

用法（在仓库根执行）::

    uv run python scripts/render_help_illustrations.py                 # 渲染全部 kind
    uv run python scripts/render_help_illustrations.py brightness format   # 只渲染指定 kind
    uv run python scripts/render_help_illustrations.py --out DIR       # 输出目录（默认 src/gif_node_studio/data/help）
    uv run python scripts/render_help_illustrations.py --keep DIR      # 保留中间方案与运行目录（排查用）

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
EFFECT_NODE_TYPE = "anime_gif.UnsharpNode"  # 单图处理母本里的占位效果节点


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
    """单图处理族：把母本里的占位效果节点换成目标节点，并改写输出路径。"""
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


def set_output_path(solution: dict, output_dir: Path) -> None:
    """整图族：只把「输出到路径」改写到本次临时目录。"""
    for node in solution["nodes"].values():
        if node["type_"].endswith("PathExportNode"):
            node["custom"]["output_path"] = str(output_dir)
            node["custom"]["node_parameters"]["output_path"] = str(output_dir)


def render_solution_json(kind: str, solution: dict, out_dir: Path, keep: Path | None) -> Path:
    """写临时方案 → 调 CLI 渲染 → 复制 frame_000000.png 为 <out>/<kind>.png。"""
    work = keep if keep is not None else Path(tempfile.mkdtemp(prefix=f"help_illu_{kind}_"))
    work.mkdir(parents=True, exist_ok=True)
    frames_dir = work / "frames"
    frames_dir.mkdir(exist_ok=True)
    set_output_path(solution, frames_dir)
    solution_path = work / f"{kind}.json"
    solution_path.write_text(json.dumps(solution, ensure_ascii=False, indent=1), encoding="utf-8")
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


def complete_solutions() -> dict[str, Path]:
    """整图族：目录里除母本/specs 之外的 <kind>.json。"""
    excluded = {TEMPLATE_PATH.name, SPECS_PATH.name}
    return {p.stem: p for p in sorted(ILLUSTRATION_DIR.glob("*.json")) if p.name not in excluded}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="节点说明配图渲染（build_src/help_illustration → data/help/<kind>.png）")
    parser.add_argument("kinds", nargs="*", help="只渲染这些 kind（缺省 = specs.json 与整图族里的全部）")
    parser.add_argument("--out", default=str(DEFAULT_OUT_DIR), help="输出目录")
    parser.add_argument("--keep", default=None, help="保留中间方案/运行目录到此路径（排查用）")
    args = parser.parse_args(argv)

    mother = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
    specs = json.loads(SPECS_PATH.read_text(encoding="utf-8"))
    specs = {k: v for k, v in specs.items() if not k.startswith("_")}
    solutions = complete_solutions()
    types = kind_type_map()
    from gif_node_studio.nodes.registry import node_definitions

    titles = {definition.kind: definition.title for definition in node_definitions()}

    kinds = args.kinds or [*specs, *solutions]
    out_dir = Path(args.out)
    keep = Path(args.keep) if args.keep else None
    failures: list[str] = []
    for kind in kinds:
        if kind not in types:
            failures.append(f"{kind}: 不是已注册节点 kind")
            print(f"[失败] {kind}: 不是已注册节点 kind")
            continue
        try:
            if kind in specs:
                solution = build_solution(mother, types[kind], titles.get(kind, kind), specs[kind], out_dir)
            elif kind in solutions:
                solution = json.loads(solutions[kind].read_text(encoding="utf-8"))
            else:
                raise ValueError("既不在 specs.json 里，也没有 <kind>.json 完整方案")
            target = render_solution_json(kind, solution, out_dir, keep)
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
