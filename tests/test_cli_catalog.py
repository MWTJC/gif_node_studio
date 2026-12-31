"""CLI 节点目录导出（--catalog）与方案 JSON 约定（ADR-0199）。

- 目录由注册表实时生成：含全部节点、端口、参数（类型/默认值/选项标签/数值范围/
  接管声明）与 notes 约定；
- `--cli --catalog` 打印 JSON 到 stdout；`--catalog PATH` 写文件；
- 只用目录信息就能拼出可执行的方案 JSON（空白序列 → 反相 → 输出到路径），
  `--cli --cache ... --solution ...` 退出码 0 并写出帧文件。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json

import pytest

from gif_node_studio.cli import cli_main
from gif_node_studio.nodes.catalog import SOLUTION_JSON_NOTES, build_node_catalog
from gif_node_studio.nodes.registry import NODE_CLASSES

pytestmark = pytest.mark.decision("199")


def test_catalog_covers_every_registered_node(qt_app):
    catalog = build_node_catalog()
    assert catalog["format"] == 1
    assert catalog["notes"] is SOLUTION_JSON_NOTES
    assert {"solution_file", "nodes", "connections", "params", "execution", "node_catalog"} <= set(
        catalog["notes"]
    )
    nodes = catalog["nodes"]
    expected = {f"{cls.__identifier__}.{cls.__name__}" for cls in NODE_CLASSES}
    assert set(nodes) == expected
    for type_identifier, entry in nodes.items():
        assert entry["type_"] == type_identifier
        assert entry["kind"] and entry["title"] and entry["category"]
        assert isinstance(entry["inputs"], list)
        assert isinstance(entry["outputs"], list)
        assert isinstance(entry["params"], list)
        assert isinstance(entry["help"], str)
        for port in entry["inputs"] + entry["outputs"]:
            assert port["name"] and port["type"] in ("manifest", "sequence", "number")
        for param in entry["params"]:
            assert param["name"] and param["label"] and param["type"]
            if param["type"] == "choice":
                assert param["default"] in param["choices"]
                if "options" in param:
                    assert {"label", "key"} <= set(param["options"][0])

    blank = nodes["anime_gif.BlankSequenceNode"]
    blank_params = {p["name"]: p for p in blank["params"]}
    assert {"img_width", "img_height", "frames", "key_color"} <= set(blank_params)
    assert blank_params["img_width"]["type"] == "int" and blank_params["img_width"]["default"] == 256

    overlay = nodes["anime_gif.SequenceOverlayNode"]
    overlay_params = {p["name"]: p for p in overlay["params"]}
    assert overlay_params["strategy"]["choices"] == ["拉伸", "填充", "适合", "不缩放"]
    assert overlay_params["strategy"]["default"] == "适合"
    assert overlay_params["offset_x"]["type"] == "float"
    assert overlay_params["position"]["type"] == "takeover"
    assert overlay_params["position"]["owned"] == ["offset_x", "offset_y"]

    assert any(entry["kind"] == "path_export" for entry in nodes.values())


def test_cli_catalog_stdout_and_file(tmp_path, qt_app, capsys):
    assert cli_main(["--cli", "--catalog"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["format"] == 1
    assert len(data["nodes"]) == len(NODE_CLASSES)

    target = tmp_path / "sub" / "catalog.json"
    assert cli_main(["--cli", "--catalog", str(target)]) == 0
    assert target.is_file()
    written = json.loads(target.read_text(encoding="utf-8"))
    assert written["nodes"]["anime_gif.InvertNode"]["kind"] == "invert"


def test_catalog_driven_solution_executes(tmp_path, qt_app, capsys):
    nodes = build_node_catalog()["nodes"]
    blank = nodes["anime_gif.BlankSequenceNode"]
    invert = nodes["anime_gif.InvertNode"]
    export = nodes["anime_gif.PathExportNode"]

    def custom(entry, **overrides):
        values = {
            param["name"]: param["default"]
            for param in entry["params"]
            if param["type"] != "takeover"
        }
        values.update(overrides)
        return values

    def port(ports, kind):
        return next(port["name"] for port in ports if port["type"] == kind)

    out_dir = tmp_path / "out"
    solution = {
        "nodes": {
            "frames": {
                "type_": blank["type_"],
                "name": blank["title"],
                "custom": {**custom(blank), "img_width": 32, "img_height": 16, "frames": 2},
            },
            "invert": {
                "type_": invert["type_"],
                "name": invert["title"],
                "custom": custom(invert),
            },
            "out": {
                "type_": export["type_"],
                "name": export["title"],
                "custom": custom(export, output_path=str(out_dir)),
            },
        },
        "connections": [
            {
                "out": ["frames", port(blank["outputs"], "sequence")],
                "in": ["invert", port(invert["inputs"], "sequence")],
            },
            {
                "out": ["invert", port(invert["outputs"], "sequence")],
                "in": ["out", port(export["inputs"], "sequence")],
            },
        ],
    }
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(solution, ensure_ascii=False), encoding="utf-8")
    code = cli_main(["--cli", "--cache", str(tmp_path / "cache"), "--solution", str(path)])
    assert code == 0, capsys.readouterr().out
    assert sorted(item.name for item in out_dir.glob("*.png")) == [
        "frame_000000.png",
        "frame_000001.png",
    ]
