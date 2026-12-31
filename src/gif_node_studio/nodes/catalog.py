"""节点目录导出（机器可读）：给大模型 / 脚本生成「方案 JSON」用（ADR-0199）。

``build_node_catalog()`` 汇总注册表里每个节点的 ``type_`` / kind / 标题 / 分类 /
端口 / 参数（类型、默认值、范围、选项标签与机器键）/ 面板特征 / 帮助文本；
``catalog_json()`` 输出缩进 JSON 文本。CLI 经 ``--cli --catalog [PATH]`` 暴露
（不接 PATH 打印到 stdout，接 PATH 写入文件）。

与 ``ui.session.save_session_clean`` 写出的方案 JSON 配套：方案里
``nodes[id].type_`` 用本目录的键、``custom`` 里的参数名/取值按本目录的
``params``（choice 参数写显示标签，见 ``params[].choices``）。
"""

from __future__ import annotations

import json
from typing import Any

from .definitions import (
    BoolParam,
    ChoiceParam,
    ColorParam,
    FileParam,
    FloatParam,
    IntParam,
    TakeoverParam,
)
from .registry import NODE_CLASSES, node_definitions, node_help_by_kind

CATALOG_FORMAT = 1

# 给大模型看的方案 JSON 约定（与 docs/cli.md 同口径；单一来源在此，文档引用）。
SOLUTION_JSON_NOTES: dict[str, Any] = {
    "solution_file": "方案 JSON = NodeGraphQt 会话的最小可用形态：{nodes: {...}, connections: [...]}；graph 块与坐标/尺寸可省略（自动布局/默认尺寸）。",
    "nodes": "键 = 任意唯一字符串 id；值 = {type_: 本目录 nodes 的键（anime_gif.<类名>）, name: 节点显示名（可选）, custom: {参数名: 取值}}。",
    "connections": "数组，每项 {out: [源节点id, 输出端口名], in: [目标节点id, 输入端口名]}；端口名见本目录 inputs/outputs 的 name。",
    "params": "参数名与取值规则见本目录每个节点的 params：数值参数写数字、勾选框写 true/false、下拉参数写 choices 里的显示标签（不是机器键）、文件/目录参数写路径字符串。",
    "defaults": "缺失的参数回落节点默认值；未知参数键会被丢弃并在日志/输出记 warning；下拉取值不在 choices 内回落默认值。",
    "execution": "CLI 只触发「输出到路径」节点（kind=path_export），各自执行其祖先链（共享祖先只执行一次）；方案必须至少含一个 path_export 节点且 custom.output_path 必填。",
    "cli_usage": "--cli --cache DIR --solution A.json（--solutions 可给多个文件或文件夹）；--cache 下不得作为输出路径；单方案失败记 logs/cli.log 后继续下一个。",
    "node_catalog": "--cli --catalog 打印本目录 JSON（--catalog PATH 写入文件）。",
}


def _jsonable(value: Any) -> Any:
    """把参数默认值转成 JSON 可表示（tuple → list，枚举 → value，其余原样/字符串）。"""
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    return str(value)


def _port_entry(port) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "name": port.name,
        "type": port.type.value,
        "show_name": bool(port.show_name),
    }
    if getattr(port, "param", None):
        entry["param"] = port.param
    return entry


def _param_entry(param) -> dict[str, Any]:
    entry: dict[str, Any] = {"name": param.name, "label": param.label}
    if isinstance(param, TakeoverParam):
        # 接管型声明（无自身值/或由复合控件读写）：不写进 custom，列出它接管的参数名即可。
        entry["type"] = "takeover"
        entry["default"] = _jsonable(param.default)
        entry["owned"] = list(param.owned)
        entry["linked"] = list(param.linked)
        if param.data_source:
            entry["data_source"] = param.data_source
        return entry
    if isinstance(param, BoolParam):
        entry["type"] = "bool"
    elif isinstance(param, ChoiceParam):
        entry["type"] = "choice"
        entry["choices"] = list(param.choices)
        if param.options is not None:
            entry["options"] = [
                {"label": option.label, "key": option.key} for option in param.options.options
            ]
    elif isinstance(param, ColorParam):
        entry["type"] = "color"
    elif isinstance(param, FileParam):
        entry["type"] = "file"
        entry["dialog"] = param.dialog
        entry["filter"] = param.filter
    elif isinstance(param, IntParam):
        entry["type"] = "int"
        entry["minimum"] = param.minimum
        entry["maximum"] = param.maximum
        if param.widget:
            entry["widget"] = param.widget
    elif isinstance(param, FloatParam):
        entry["type"] = "float"
        entry["minimum"] = param.minimum
        entry["maximum"] = param.maximum
        entry["decimals"] = param.decimals
        if param.widget:
            entry["widget"] = param.widget
    else:
        entry["type"] = "unknown"
    entry["default"] = _jsonable(param.default)
    if param.enabled_when is not None:
        watch, allowed = param.enabled_when
        entry["enabled_when"] = {"param": watch, "allowed": list(allowed)}
    return entry


def _node_entry(node_class, definition) -> dict[str, Any]:
    type_identifier = f"{node_class.__identifier__}.{node_class.__name__}"
    panel = definition.panel
    return {
        "type_": type_identifier,
        "kind": definition.kind,
        "title": definition.title,
        "category": definition.category.value,
        "keywords": list(definition.keywords),
        "help": node_help_by_kind(definition.kind),
        "inputs": [_port_entry(port) for port in definition.inputs],
        "outputs": [_port_entry(port) for port in definition.outputs],
        "params": [_param_entry(param) for param in definition.params],
        "panel": {
            "scrub_frames": bool(panel.scrub_frames),
            "preview_1to1": bool(panel.preview_1to1),
            "no_preview": bool(panel.no_preview),
            "export_enabled": bool(panel.export_enabled),
        },
    }


def build_node_catalog() -> dict[str, Any]:
    """构建节点目录字典（需要已存在 QApplication：节点实例化会创建 qtawesome 图标）。"""
    from ..version_info import __version__

    definitions = node_definitions()
    nodes = {}
    for node_class, definition in zip(NODE_CLASSES, definitions):
        entry = _node_entry(node_class, definition)
        nodes[entry["type_"]] = entry
    return {
        "format": CATALOG_FORMAT,
        "generator": f"GIF Node Studio {__version__}",
        "notes": SOLUTION_JSON_NOTES,
        "nodes": nodes,
    }


def catalog_json() -> str:
    """节点目录的 JSON 文本（缩进 2、UTF-8 原样中文）。"""
    return json.dumps(build_node_catalog(), ensure_ascii=False, indent=2)
