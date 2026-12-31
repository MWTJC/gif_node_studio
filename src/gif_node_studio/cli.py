"""命令行模式（``--cli``）：按方案 JSON 批量执行「输出到路径」节点（ADR-0190）。

用法（打包后：``GIF Node Studio.exe --cli ...``；开发态需 ``PYTHONPATH=src``）::

    --cli                                打印命令行帮助后退出
    --cli --version                      打印版本后退出
    --cli --catalog [PATH]               导出节点目录 JSON（不接 PATH 打印到 stdout）后退出
    --cli --cache DIR --solution A.json  执行单个方案
    --cli --cache DIR --solutions A.json B.json 某文件夹

约定：

- ``--cache`` 必填（配合方案使用时）：本次运行的缓存**根**，CLI 在其下新建
  ``cli_<时间戳>_<pid>/`` 子目录作为运行区，**不清空**根目录已有内容，与打开
  的 GUI 缓存互不干扰；单个方案成功即删其工作区，失败保留并在日志写明路径。
- 每个方案刚性要求含「输出到路径」节点（kind ``path_export``），只触发这些
  节点（各自跑其祖先链，共享祖先只执行一次）。
- 单个方案失败（坏 JSON / 缺输出节点 / 执行抛错）→ 写日志（``logs/cli.log``，
  loguru 轮转）后继续下一个方案；全部成功退出码 0，有失败 1，用法错误 2。
- 无头执行：设置 ``QT_QPA_PLATFORM=offscreen``（打包保留 offscreen 插件），
  节点定义/图/执行与 GUI 同一条链（NodeGraphQt 反序列化 + runner.plan 计划）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from loguru import logger

# 与 nodes/export_nodes.py 的 PathExportNode.kind 一致（CLI 触发目标）。
PATH_EXPORT_KIND = "path_export"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2


def _version_text() -> str:
    from .version_info import __git_hash__, __version__

    text = f"GIF Node Studio {__version__}"
    if __git_hash__:
        text += f" ({__git_hash__})"
    return text


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gif_node_studio --cli",
        description=(
            "GIF Node Studio 命令行模式：按方案 JSON 批量执行「输出到路径」节点。\n"
            "不带方案参数时打印本帮助并退出；失败方案写入 logs/cli.log 后继续执行下一个。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--cli", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--version", action="store_true", help="打印版本后退出")
    parser.add_argument(
        "--catalog",
        nargs="?",
        const="",
        metavar="PATH",
        help="导出节点目录 JSON（给大模型/脚本生成方案 JSON 用）：不接 PATH 或 PATH 为 - 打印到标准输出，给 PATH 写入文件；完成后退出（不执行方案）",
    )
    parser.add_argument(
        "--cache",
        metavar="DIR",
        help="本次运行的缓存根目录（配合方案使用时必填；CLI 在其下自建运行子目录，不清空已有内容）",
    )
    parser.add_argument(
        "--solution",
        action="append",
        default=[],
        metavar="JSON",
        help="执行单个方案 JSON（可重复指定）",
    )
    parser.add_argument(
        "--solutions",
        nargs="+",
        action="extend",
        default=[],
        metavar="PATH",
        help="执行多个方案 JSON 或装有 JSON 方案的文件夹（文件夹非递归、按文件名排序取 *.json）",
    )
    return parser


def expand_solution_paths(entries: list[str]) -> list[Path]:
    """把 --solution/--solutions 条目展开为方案路径列表：目录 → 其中 *.json（按名排序）。"""
    paths: list[Path] = []
    for raw in entries:
        candidate = Path(raw).expanduser()
        if candidate.is_dir():
            paths.extend(
                sorted(
                    (
                        item
                        for item in candidate.iterdir()
                        if item.is_file() and item.suffix.lower() == ".json"
                    ),
                    key=lambda item: item.name,
                )
            )
        else:
            paths.append(candidate)
    return paths


def _workspace_name(index: int, path: Path) -> str:
    stem = re.sub(r"[^0-9A-Za-z_-]+", "_", path.stem).strip("_")[:40] or "solution"
    return f"{index:03d}_{stem}"


def _run_solution(graph, path: Path, workspace: Path, cache_root: Path) -> None:
    """执行单个方案（失败抛异常，由调用方记日志并继续）。"""
    if not path.is_file():
        raise ValueError(f"方案文件不存在：{path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"无法读取方案 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("方案 JSON 必须是对象（含 graph / nodes / connections）")

    from .nodes.node_base import StudioNode
    from .runner.plan import ancestor_order, build_execution_plan, resolve_step_inputs
    from .ui.session import sanitize_session_data

    report = sanitize_session_data(data, graph.node_factory)
    if report.unknown_types:
        titles = "、".join(title for _type_, title in report.unknown_types[:5])
        more = "…" if len(report.unknown_types) > 5 else ""
        raise ValueError(f"方案包含当前不存在的节点类型：{titles}{more}")
    for message in (*report.illegal_connections, *report.remapped_connections):
        logger.warning("方案 {} 读取调整：{}", path, message)
    for title, type_, keys in report.dropped_params:
        logger.warning("方案 {} 读取调整：「{}」({}) 丢弃过时参数 {}", path, title, type_, ", ".join(keys))
    for title, type_, keys in report.hoisted_params:
        logger.warning("方案 {} 读取调整：「{}」({}) 参数取自 custom.node_parameters（提升到 custom 顶层）: {}", path, title, type_, ", ".join(keys))
    for title, param, old in report.reset_choices:
        logger.warning("方案 {} 读取调整：「{}」参数「{}」取值 {} 已不存在，恢复默认值", path, title, param, old)

    try:
        graph.deserialize_session(data, clear_session=True, clear_undo_stack=True)
    except Exception as exc:
        raise ValueError(f"方案反序列化失败：{exc}") from exc

    nodes = [node for node in graph.all_nodes() if isinstance(node, StudioNode)]
    for node in nodes:
        # CLI 没有面板 set_values 路径：从模型属性同步参数字典（与 GUI 读档同口径）。
        node.params = {key: node.get_property(key) for key in node.params}

    targets = sorted(
        (node for node in nodes if node.definition.kind == PATH_EXPORT_KIND),
        key=lambda node: str(node.id),
    )
    if not targets:
        raise ValueError("方案内没有「输出到路径」节点（kind=path_export）")

    cache_resolved = cache_root.resolve()
    for target_node in targets:
        raw = str(target_node.params.get("output_path") or "").strip()
        if raw:
            output = Path(raw).expanduser().resolve()
            if output == cache_resolved or cache_resolved in output.parents:
                raise ValueError(f"输出路径不得位于 --cache 目录之下：{output}")

    from .media.backend import MediaBackend

    backend = MediaBackend(workspace)
    produced: dict[str, Any] = {}
    for target_node in targets:
        plan = build_execution_plan(ancestor_order(target_node))
        for step in plan:
            node_id, node_class, _params, _upstream = step
            if node_id in produced:
                continue
            inputs, params = resolve_step_inputs(step, produced)
            label = getattr(node_class, "NODE_NAME", None) or node_class.__name__
            logger.info("执行节点 [{}] {} params={}", node_id, label, params)
            produced[node_id] = node_class.execute(inputs, params, backend.for_node(node_id))
            logger.info("节点完成 [{}] {}", node_id, label)
    logger.info("方案执行成功：{}（输出节点 {} 个）", path, len(targets))


def cli_main(argv: list[str] | None = None) -> int:
    """CLI 入口：解析参数 → 初始化 → 逐个方案执行（失败记日志继续）→ 汇总退出码。"""
    argv = list(sys.argv if argv is None else argv)
    parser = _build_parser()
    try:
        args = parser.parse_args(argv[1:])
    except SystemExit as exc:
        return int(exc.code or 0)

    if args.version:
        print(_version_text())
        return EXIT_OK

    if args.catalog is not None:
        # 节点目录导出（ADR-0199）：需 QApplication（节点实例化创建图标），不跑方案。
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6 import QtWidgets

        if QtWidgets.QApplication.instance() is None:
            QtWidgets.QApplication(["gif-node-studio", "--cli"])
        from .nodes.catalog import catalog_json

        text = catalog_json()
        if args.catalog in ("", "-"):
            print(text)
            return EXIT_OK
        target = Path(args.catalog).expanduser()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        except OSError as exc:
            print(f"错误：无法写入节点目录 {target}：{exc}", file=sys.stderr)
            return EXIT_USAGE
        print(f"节点目录已写入：{target}")
        return EXIT_OK

    entries = [*args.solution, *args.solutions]
    if not entries:
        parser.print_help()
        return EXIT_OK
    if not args.cache:
        print(parser.format_usage().strip(), file=sys.stderr)
        print("错误：使用 --solution / --solutions 时必须指定 --cache <DIR>", file=sys.stderr)
        return EXIT_USAGE

    cache_root = Path(args.cache).expanduser()
    if cache_root.exists() and not cache_root.is_dir():
        print(f"错误：--cache 指向的不是目录：{cache_root}", file=sys.stderr)
        return EXIT_USAGE
    try:
        cache_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"错误：无法创建缓存目录 {cache_root}：{exc}", file=sys.stderr)
        return EXIT_USAGE

    paths = expand_solution_paths(entries)
    if not paths:
        print("错误：没有找到任何方案 JSON 文件", file=sys.stderr)
        return EXIT_FAILED

    # 无头 Qt（打包保留 offscreen 插件；开发态也避免弹窗口）。
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets

    if QtWidgets.QApplication.instance() is None:
        QtWidgets.QApplication(["gif-node-studio", "--cli"])

    from .core.logging_setup import logs_dir, setup_logging

    setup_logging()
    cli_log_path = logs_dir() / "cli.log"
    sink_id = logger.add(
        cli_log_path,
        rotation="2 MB",
        retention=1,
        encoding="utf-8",
        level="INFO",
        format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {message}",
    )

    try:
        from .media.gifsicle import configure_gifsicle
        from .media.imagemagick import configure_imagemagick

        runtime_im = configure_imagemagick()
        runtime_sicle = configure_gifsicle()
        if not runtime_im.wand_available or not runtime_sicle.available:
            missing = []
            if not runtime_im.wand_available:
                missing.append("ImageMagick")
            if not runtime_sicle.available:
                missing.append("gifsicle")
            message = f"运行时不可用：缺少 {'、'.join(missing)}"
            logger.error(message)
            print(f"错误：{message}", file=sys.stderr)
            return EXIT_FAILED

        from NodeGraphQt import NodeGraph

        from .nodes.backdrop import EditableBackdropNode
        from .nodes.registry import NODE_CLASSES

        graph = NodeGraph()
        factory = graph.node_factory
        factory.clear_registered_nodes()
        graph.register_node(EditableBackdropNode, alias="Backdrop")
        graph.register_nodes(NODE_CLASSES)

        run_root = cache_root / f"cli_{time.strftime('%Y%m%d_%H%M%S')}_{os.getpid()}"
        run_root.mkdir(parents=True, exist_ok=True)

        ok_count = 0
        fail_count = 0
        for index, path in enumerate(paths, start=1):
            workspace = run_root / _workspace_name(index, path)
            try:
                _run_solution(graph, path, workspace, cache_root)
            except Exception as exc:  # noqa: BLE001 - 单方案失败记日志后继续下一个
                fail_count += 1
                logger.exception("方案执行失败 [{}]：{}", path, exc)
                kept = f"（缓存保留于 {workspace}）" if workspace.exists() else ""
                print(f"[失败] {path}：{exc}{kept}", flush=True)
            else:
                ok_count += 1
                shutil.rmtree(workspace, ignore_errors=True)
                print(f"[成功] {path}", flush=True)

        try:
            if run_root.is_dir() and not any(run_root.iterdir()):
                run_root.rmdir()
        except OSError:
            pass
        print(
            f"完成：成功 {ok_count}，失败 {fail_count}（日志：{cli_log_path}）",
            flush=True,
        )
        return EXIT_OK if fail_count == 0 else EXIT_FAILED
    finally:
        logger.remove(sink_id)
