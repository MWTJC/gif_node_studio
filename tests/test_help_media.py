"""节点说明配图（ADR-0207）：按节点 kind 自动拾取 data/help/<kind>.png|.gif。

- core.help_media.help_media_for：命名规则（主图 png/gif + 追加图 _2/_3…）、非法 kind 与缺失目录安全返回空；
- ui.widgets.HelpWidget：有配图即显示、换节点换图、无配图 / 默认文案清空；
- 配图缩放「只缩不放」+ 设备像素比换算（175% 屏上 512 宽源图按物理宽绘制）；
- 资产对账：data/help 下每个文件都对应一个注册节点 kind（拼错文件名会被这条抓出来）；
- 目录位置在 data/ 之下（随 Nuitka 的 --include-data-dir data/ 进发行包，无需新指令）。
"""

from __future__ import annotations

import os
import re

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtGui

from gif_node_studio.core import paths
from gif_node_studio.core.help_media import help_media_for

pytestmark = pytest.mark.decision("207")


def test_help_media_for_resolves_by_kind(tmp_path):
    (tmp_path / "alpha.png").write_bytes(b"x")
    (tmp_path / "alpha_2.png").write_bytes(b"x")
    (tmp_path / "alpha_10.png").write_bytes(b"x")
    (tmp_path / "beta.gif").write_bytes(b"x")
    (tmp_path / "beta.png").write_bytes(b"x")

    assert [p.name for p in help_media_for("alpha", base=tmp_path)] == [
        "alpha.png",
        "alpha_2.png",
        "alpha_10.png",
    ]
    # 主图两种格式都在：PNG 在前、GIF 在后
    assert [p.name for p in help_media_for("beta", base=tmp_path)] == ["beta.png", "beta.gif"]
    # 无配图 / 目录不存在 / 非法 kind（路径穿越）→ 空列表，不抛异常
    assert help_media_for("gamma", base=tmp_path) == []
    assert help_media_for("alpha", base=tmp_path / "missing") == []
    assert help_media_for("../alpha", base=tmp_path) == []
    assert help_media_for("", base=tmp_path) == []


def test_help_widget_shows_and_clears_media(qt_app):
    from gif_node_studio.nodes.registry import definition_by_kind, node_help_by_kind
    from gif_node_studio.ui.widgets import HelpWidget

    widget = HelpWidget()
    # 走真实资产目录：unsharp_mask 有配图；video_input 不属配图族（无图）
    widget.show_definition(definition_by_kind("unsharp_mask"), node_help_by_kind("unsharp_mask"))
    assert [p.name for p in widget.current_media_paths()] == ["unsharp_mask.png"]
    assert len(widget._media_widgets) == 1

    widget.show_definition(definition_by_kind("video_input"), node_help_by_kind("video_input"))
    assert widget.current_media_paths() == []
    assert widget._media_widgets == []

    widget.show_definition(definition_by_kind("unsharp_mask"), node_help_by_kind("unsharp_mask"))
    widget.show_default()
    assert widget.current_media_paths() == []
    assert widget._media_widgets == []


def test_help_media_repeated_refresh_same_kind_reuses_widgets(qt_app):
    """同一 kind 重复刷新不拆不建配图控件（否则反复点同一节点时帮助栏闪烁，ADR-0210）。"""
    from gif_node_studio.nodes.registry import definition_by_kind, node_help_by_kind
    from gif_node_studio.ui.widgets import HelpWidget

    widget = HelpWidget()
    widget.show()
    widget.show_definition(definition_by_kind("high_pass"), node_help_by_kind("high_pass"))
    qt_app.processEvents()
    first = widget._media_widgets[0]

    widget.show_definition(definition_by_kind("high_pass"), node_help_by_kind("high_pass"))
    qt_app.processEvents()
    assert widget._media_widgets[0] is first, "同一 kind 重复刷新应复用配图控件（不重建）"

    widget.show_default()
    assert widget.current_media_paths() == []
    widget.show_definition(definition_by_kind("high_pass"), node_help_by_kind("high_pass"))
    qt_app.processEvents()
    assert widget._media_widgets and widget._media_widgets[0] is not first


def test_help_media_switch_does_not_create_top_level_windows(qt_app):
    """换配图时旧配图控件不得变成顶层窗口。

    回归：``_clear_media`` 曾对已显示的配图控件 ``setParent(None)``，它会立刻变成
    顶层窗口并在删除前的间隙被画到屏幕左上角——在节点库里滚动换悬停项时表现为
    「左上角反复闪现独立小窗口」。正确做法是先 hide 再 deleteLater（保持父子关系）。
    """
    from gif_node_studio.nodes.registry import definition_by_kind, node_help_by_kind
    from gif_node_studio.ui.widgets import HelpWidget

    widget = HelpWidget()
    widget.show()
    widget.show_definition(definition_by_kind("high_pass"), node_help_by_kind("high_pass"))
    qt_app.processEvents()
    first = widget._media_widgets[0]

    widget.show_definition(definition_by_kind("contrast"), node_help_by_kind("contrast"))
    qt_app.processEvents()
    assert not first.isWindow(), "旧配图控件变成了顶层窗口（会在屏幕左上角闪现）"
    assert not first.isVisible()


def test_help_image_scales_down_only_and_respects_dpr(qt_app):
    from gif_node_studio.ui.widgets import _HelpImage

    source = QtGui.QPixmap(512, 256)
    source.fill(QtGui.QColor("#336699"))
    view = _HelpImage(source)
    view.show()

    # 面板可用宽 238 逻辑 px：按 DPR 换成物理目标宽（<= 源图宽）再缩放
    view.resize(238, 119)
    qt_app.processEvents()
    shown = view.pixmap()
    ratio = view.devicePixelRatioF() or 1.0
    expected = min(512, int(round(238 * ratio)))
    assert abs(shown.width() - expected) <= 1
    assert abs(shown.deviceIndependentSize().width() - 238 * min(1.0, 512 / expected)) <= 1.5

    # 可用宽大于源图：不放大（仍为源尺寸）
    view.resize(1200, 600)
    qt_app.processEvents()
    assert view.pixmap().width() == 512 and view.pixmap().height() == 256


def test_help_widget_plays_gif_and_stops_it(qt_app, tmp_path, monkeypatch):
    from PIL import Image

    from gif_node_studio.core import paths as paths_module
    from gif_node_studio.nodes.registry import definition_by_kind
    from gif_node_studio.ui import widgets as widgets_module
    from gif_node_studio.ui.widgets import HelpWidget

    # 两张纯色帧写成 <kind>.gif，注入临时配图目录
    frames = [Image.new("RGBA", (64, 32), color) for color in ("#ff0000", "#0000ff")]
    frames[0].save(tmp_path / "invert.gif", save_all=True, append_images=frames[1:], duration=60, loop=0)
    monkeypatch.setattr(paths_module, "help_images_dir", lambda: tmp_path)

    widget = HelpWidget()
    widget.show_definition(definition_by_kind("invert"), "动图节点说明")
    assert [p.name for p in widget.current_media_paths()] == ["invert.gif"]
    movie_widget = widget._media_widgets[0]
    assert isinstance(movie_widget, widgets_module._HelpMovie)
    assert movie_widget._movie.isValid()

    # 切到无配图节点 → QMovie 停止并从布局摘除
    widget.show_definition(definition_by_kind("unsharp_mask"), "无配图")
    assert widget.current_media_paths() == []
    assert not movie_widget._movie.state() == movie_widget._movie.MovieState.Running


@pytest.mark.decision("209")
def test_illustration_specs_kinds_are_registered_and_rendered():
    """配图母本的 specs.json：每个 kind 都是已注册节点，且已产出 data/help/<kind>.png。"""
    import json
    from pathlib import Path

    from gif_node_studio.nodes.registry import node_definitions

    repo = Path(__file__).resolve().parent.parent
    specs = json.loads((repo / "build_src" / "help_illustration" / "specs.json").read_text(encoding="utf-8"))
    kinds = {definition.kind for definition in node_definitions()}
    folder = paths.help_images_dir()
    for spec_kind in (key for key in specs if not key.startswith("_")):
        assert spec_kind in kinds, f"specs.json 里的 {spec_kind} 不是已注册节点 kind"
        assert (folder / f"{spec_kind}.png").is_file(), f"specs.json 有 {spec_kind} 但 data/help 缺图（重跑 render_help_illustrations.py）"


@pytest.mark.decision("211")
def test_complete_solution_illustrations_are_registered_and_rendered():
    """整图族（build_src/help_illustration/<kind>.json 完整方案，ADR-0211）。"""
    import json
    from pathlib import Path

    from gif_node_studio.nodes.registry import node_definitions

    repo = Path(__file__).resolve().parent.parent
    folder = repo / "build_src" / "help_illustration"
    kinds = {definition.kind for definition in node_definitions()}
    excluded = {"单图处理.json", "specs.json"}
    stems = {p.stem for p in folder.glob("*.json") if p.name not in excluded}
    assert stems, "整图族至少要有一份完整方案"
    for kind in sorted(stems):
        assert kind in kinds, f"整图族方案 {kind}.json 的 stem 不是已注册节点 kind"
        assert (paths.help_images_dir() / f"{kind}.png").is_file(), f"整图族 {kind} 缺 data/help/{kind}.png"
        data = json.loads((folder / f"{kind}.json").read_text(encoding="utf-8"))
        for node in data["nodes"].values():
            if node["type_"].endswith("ImageSequenceInputNode"):
                assert node["custom"]["path"].startswith("build_src/help_illustration/"), (
                    f"{kind}.json 的素材应引用同目录相对路径：{node['custom']['path']}"
                )


def test_help_media_missing_or_corrupt_assets_degrade_silently(qt_app, tmp_path, monkeypatch):
    """配图缺失 / 损坏的降级（ADR-0207 修订 2）：只不影响配图，不抛异常、文字照常。

    - 配图目录整个不存在（例如 data/help 被删、旧版安装目录没这个子目录）→ 无配图；
    - `<kind>.png` 是坏文件 → QPixmap 为空，warning 记录后跳过；
    - `<kind>.gif` 文件头合法但解不出帧 → _HelpMovie 抛 ValueError，被 _set_media 兜住跳过。
    """
    from gif_node_studio.core import paths as paths_module
    from gif_node_studio.nodes.registry import definition_by_kind, node_help_by_kind
    from gif_node_studio.ui.widgets import HelpWidget

    widget = HelpWidget()
    widget.show()

    # 1) 目录不存在
    monkeypatch.setattr(paths_module, "help_images_dir", lambda: tmp_path / "missing")
    widget.show_definition(definition_by_kind("high_pass"), node_help_by_kind("high_pass"))
    qt_app.processEvents()
    assert widget._media_widgets == []
    assert widget.title.text() == definition_by_kind("high_pass").title
    assert widget.text.text()

    # 2) png 损坏
    (tmp_path / "high_pass.png").write_bytes(b"not a png at all")
    monkeypatch.setattr(paths_module, "help_images_dir", lambda: tmp_path)
    widget.show_definition(definition_by_kind("contrast"), node_help_by_kind("contrast"))
    widget.show_definition(definition_by_kind("high_pass"), node_help_by_kind("high_pass"))
    qt_app.processEvents()
    assert widget._media_widgets == []
    assert widget.current_media_paths() == []
    assert widget.text.text()

    # 3) gif 损坏（GIF 文件头能过校验但解不出帧）
    (tmp_path / "invert.gif").write_bytes(b"GIF89a-garbage")
    widget.show_definition(definition_by_kind("invert"), node_help_by_kind("invert"))
    qt_app.processEvents()
    assert widget._media_widgets == []
    assert widget.text.text()


def test_help_assets_match_registered_kinds():
    """资产对账：data/help 下的每个文件都必须对应一个已注册节点 kind（防文件名拼错）。"""
    from gif_node_studio.nodes.registry import node_definitions

    kinds = {definition.kind for definition in node_definitions()}
    folder = paths.help_images_dir()
    assert folder.parent == paths.im_data_dir(), "配图目录必须在 data/ 之下才随包进发行包"
    for asset in folder.iterdir() if folder.is_dir() else []:
        assert asset.is_file(), f"配图目录不应有子目录：{asset}"
        assert asset.suffix.lower() in {".png", ".gif"}, f"只接受 png / gif：{asset.name}"
        kind = re.sub(r"_\d+$", "", asset.stem)  # 追加图 <kind>_2.png → <kind>
        assert kind in kinds, f"配图文件名不是已注册节点 kind：{asset.name}（解析出 {kind}）"
