"""命令行模式（--cli）测试（ADR-0190）。

覆盖：
- `--cli` 默认打印帮助退出 0；`--cli --version` 打印版本；`--cache` 配合方案必填（退出码 2）；
- `--solution` 执行成功：SEQUENCE → 目录写出 PNG 帧；GIF 成品清单 → 单文件写出；
- `--solutions` 目录展开（非递归、按文件名排序）与多文件；
- 单方案失败（坏 JSON / 缺「输出到路径」节点 / 输出路径在 --cache 下）写日志后
  继续下一个，退出码 1；`logs/cli.log` 留有失败记录；
- `--cache` 根目录已有内容不被清空；运行成功的工作区子目录被清理；
- 无头执行（offscreen QApplication），节点链与 GUI 同源（runner.plan）。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json

import pytest
from PIL import Image

from gif_node_studio.cli import cli_main, expand_solution_paths

pytestmark = pytest.mark.decision("189", "190")


def _build_solution(path, out_path: str, *, kind: str = "blank", wrap_names=None):
    """生成方案 JSON：空白序列 →（可选 GIF 合成）→ 输出到路径。"""
    from NodeGraphQt import NodeGraph

    from gif_node_studio.nodes.registry import NODE_CLASSES
    from gif_node_studio.ui.session import save_session_clean

    graph = NodeGraph()
    graph.register_nodes(NODE_CLASSES)
    blank = graph.create_node("anime_gif.BlankSequenceNode")
    blank.set_property("img_width", 16)
    blank.set_property("img_height", 12)
    blank.set_property("frames", 2)
    export = graph.create_node("anime_gif.PathExportNode")
    export.set_property("output_path", str(out_path))
    if kind == "gif":
        gif = graph.create_node("anime_gif.GifExportNode")
        gif.set_property("fps", 12.0)
        blank.outputs()["序列图片"].connect_to(gif.inputs()["序列图片"])
        gif.outputs()["格式化清单"].connect_to(export.inputs()["格式化清单"])
    else:
        blank.outputs()["序列图片"].connect_to(export.inputs()["序列图片"])
    save_session_clean(graph, path)
    return path


def _build_no_output_solution(path):
    from NodeGraphQt import NodeGraph

    from gif_node_studio.nodes.registry import NODE_CLASSES
    from gif_node_studio.ui.session import save_session_clean

    graph = NodeGraph()
    graph.register_nodes(NODE_CLASSES)
    blank = graph.create_node("anime_gif.BlankSequenceNode")
    gray = graph.create_node("anime_gif.GrayscaleNode")
    blank.outputs()["序列图片"].connect_to(gray.inputs()["序列图片"])
    save_session_clean(graph, path)
    return path


def test_cli_default_prints_help_and_exits_zero(capsys):
    assert cli_main(["--cli"]) == 0
    out = capsys.readouterr().out
    assert "--cache" in out and "--solution" in out and "--solutions" in out and "--version" in out


def test_cli_version(capsys):
    from gif_node_studio.version_info import __version__

    assert cli_main(["--cli", "--version"]) == 0
    out = capsys.readouterr().out
    assert "GIF Node Studio" in out
    assert __version__ in out


def test_cli_requires_cache(tmp_path, capsys):
    solution = tmp_path / "a.json"
    solution.write_text("{}", encoding="utf-8")
    assert cli_main(["--cli", "--solution", str(solution)]) == 2
    err = capsys.readouterr().err
    assert "--cache" in err


def test_expand_solution_paths_sorts_directory_json(tmp_path):
    (tmp_path / "b.json").write_text("{}", encoding="utf-8")
    (tmp_path / "a.json").write_text("{}", encoding="utf-8")
    (tmp_path / "c.txt").write_text("{}", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "d.json").write_text("{}", encoding="utf-8")
    paths = expand_solution_paths([str(tmp_path)])
    assert [path.name for path in paths] == ["a.json", "b.json"]


def test_cli_solution_writes_sequence_directory(tmp_path, qt_app, capsys):
    out_dir = tmp_path / "out" / "nested" / "seq"
    solution = _build_solution(tmp_path / "sol.json", str(out_dir))
    cache = tmp_path / "cache_root"
    cache.mkdir()
    keep = cache / "keep.txt"
    keep.write_text("keep", encoding="utf-8")
    code = cli_main(["--cli", "--cache", str(cache), "--solution", str(solution)])
    assert code == 0
    captured = capsys.readouterr().out
    assert "[成功]" in captured
    assert sorted(path.name for path in out_dir.glob("*.png")) == [
        "frame_000000.png",
        "frame_000001.png",
    ]
    assert keep.exists(), "--cache 根已有内容不得被清空"
    assert list(cache.glob("cli_*")) == [], "成功方案的工作区子目录应被清理"


def test_cli_gif_manifest_single_file_output(tmp_path, qt_app, capsys):
    out_file = tmp_path / "out" / "result.gif"
    solution = _build_solution(tmp_path / "gif.json", str(out_file), kind="gif")
    code = cli_main(["--cli", "--cache", str(tmp_path / "cache"), "--solution", str(solution)])
    assert code == 0
    assert out_file.is_file()
    with Image.open(out_file) as image:
        assert image.size == (16, 12)


def test_cli_failure_logs_and_continues(tmp_path, qt_app, capsys):
    from gif_node_studio.core.logging_setup import logs_dir

    bad = tmp_path / "bad.json"
    bad.write_text("{not valid json", encoding="utf-8")
    out_dir = tmp_path / "good_out"
    good = _build_solution(tmp_path / "good.json", str(out_dir))
    code = cli_main(
        ["--cli", "--cache", str(tmp_path / "cache"), "--solutions", str(bad), str(good)]
    )
    assert code == 1
    captured = capsys.readouterr()
    assert "[失败]" in captured.out and "bad.json" in captured.out
    assert "[成功]" in captured.out and "good.json" in captured.out
    assert (out_dir / "frame_000000.png").is_file()
    log_text = (logs_dir() / "cli.log").read_text(encoding="utf-8", errors="replace")
    assert "bad.json" in log_text and "方案执行失败" in log_text


def test_cli_missing_output_node_fails(tmp_path, qt_app, capsys):
    solution = _build_no_output_solution(tmp_path / "no_output.json")
    code = cli_main(["--cli", "--cache", str(tmp_path / "cache"), "--solution", str(solution)])
    assert code == 1
    out = capsys.readouterr().out
    assert "输出到路径" in out


def test_cli_solutions_directory_runs_in_name_order(tmp_path, qt_app, capsys):
    folder = tmp_path / "solutions"
    folder.mkdir()
    _build_solution(folder / "02_b.json", str(tmp_path / "out_b"))
    _build_solution(folder / "01_a.json", str(tmp_path / "out_a"))
    code = cli_main(["--cli", "--cache", str(tmp_path / "cache"), "--solutions", str(folder)])
    assert code == 0
    out = capsys.readouterr().out
    assert out.index("01_a.json") < out.index("02_b.json")
    assert (tmp_path / "out_a" / "frame_000000.png").is_file()
    assert (tmp_path / "out_b" / "frame_000000.png").is_file()


def test_cli_rejects_output_path_under_cache(tmp_path, qt_app, capsys):
    cache = tmp_path / "cache_root"
    solution = _build_solution(tmp_path / "inside.json", str(cache / "out"))
    code = cli_main(["--cli", "--cache", str(cache), "--solution", str(solution)])
    assert code == 1
    out = capsys.readouterr().out
    assert "不得位于 --cache" in out


def test_cli_solution_json_must_be_object(tmp_path, qt_app, capsys):
    solution = tmp_path / "list.json"
    solution.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
    code = cli_main(["--cli", "--cache", str(tmp_path / "cache"), "--solution", str(solution)])
    assert code == 1
    assert "方案 JSON 必须是对象" in capsys.readouterr().out
