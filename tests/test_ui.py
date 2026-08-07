from pathlib import Path

from PySide6 import QtCore, QtWidgets

from anime_gif_node_studio.ui import MainWindow, ParameterPanel, SliderSpinBox
from anime_gif_node_studio.nodes import DEFINITIONS_BY_KIND, NodeCategory


def test_window_constructs_and_all_node_types_can_be_created(qtbot, tmp_path: Path):
    window = MainWindow(tmp_path / "cache")
    qtbot.addWidget(window)
    window.show()
    node_types = [node_type for values in window.graph.node_factory.names.values() for node_type in values if node_type.startswith("anime_gif.")]
    for node_type in node_types:
        window.graph.create_node(node_type)
    assert len([node for node in window.graph.all_nodes() if node.type_.startswith("anime_gif.")]) == 13
    assert len(window.panels) == 13


def test_preset_round_trip_keeps_parameters_and_positions(qtbot, tmp_path: Path):
    first = MainWindow(tmp_path / "cache1")
    qtbot.addWidget(first)
    node = first.graph.create_node("anime_gif.VideoInputNode", pos=[120, 80])
    node.set_property("path", "C:/media/clip.mp4")
    preset = tmp_path / "preset.json"
    first.graph.save_session(str(preset))

    second = MainWindow(tmp_path / "cache2")
    qtbot.addWidget(second)
    second.graph.load_session(str(preset))
    loaded = second.graph.all_nodes()[0]
    assert loaded.get_property("path") == "C:/media/clip.mp4"


def test_bounded_numeric_parameters_use_synchronized_sliders(qtbot):
    panel = ParameterPanel(DEFINITIONS_BY_KIND["crop"])
    qtbot.addWidget(panel)
    assert all(isinstance(panel.widgets[name], SliderSpinBox) for name in ("left", "top", "right", "bottom"))
    panel.widgets["left"].slider.setValue(250)
    assert panel.values()["left"] == 25


def test_node_library_is_left_docked_and_grouped_by_category(qtbot, tmp_path: Path):
    window = MainWindow(tmp_path / "cache")
    qtbot.addWidget(window)
    assert window.dockWidgetArea(window.node_library_dock) == QtCore.Qt.DockWidgetArea.LeftDockWidgetArea
    assert set(window.node_category_groups) == set(NodeCategory)


def test_selected_nodes_and_connections_can_be_deleted(qtbot, tmp_path: Path):
    window = MainWindow(tmp_path / "cache")
    qtbot.addWidget(window)
    source = window.graph.create_node("anime_gif.VideoInputNode")
    target = window.graph.create_node("anime_gif.TrimNode")
    source.output(0).connect_to(target.input(0))
    source.set_selected(True)
    window.delete_selection()
    assert source not in window.graph.all_nodes()


def test_gif_preview_does_not_require_user_export_path(qtbot, tmp_path: Path):
    window = MainWindow(tmp_path / "cache")
    qtbot.addWidget(window)
    node = window.graph.create_node("anime_gif.GifExportNode")
    assert node.params["path"] == ""
    path = window.preview_path_for_node(node)
    assert path is None
    assert str(window.preview_export_path(node)).startswith(str(window.backend.workspace))


def test_embedded_panel_is_parented_into_node_scene(qtbot, tmp_path: Path):
    window = MainWindow(tmp_path / "cache")
    qtbot.addWidget(window)
    node = window.create_node("crop")
    assert node.embedded.parentItem() is node.view
    assert node.embedded.scene() is node.view.scene()
    assert node.view.boundingRect().width() <= 325


def test_library_creation_places_node_at_visible_viewport_center(qtbot, tmp_path: Path):
    window = MainWindow(tmp_path / "cache")
    qtbot.addWidget(window)
    window.show()
    window.graph.viewer().horizontalScrollBar().setValue(500)
    window.graph.viewer().verticalScrollBar().setValue(300)
    expected = window.graph.viewer().mapToScene(window.graph.viewer().viewport().rect().center())
    node = window.create_node("crop")
    rect = node.view.boundingRect()
    assert abs((node.pos()[0] + rect.width() / 2) - expected.x()) < 2
    assert abs((node.pos()[1] + rect.height() / 2) - expected.y()) < 2


def test_node_context_menu_contains_delete_command(qtbot, tmp_path: Path):
    window = MainWindow(tmp_path / "cache")
    qtbot.addWidget(window)
    assert "删除节点" in window.node_context_command_names


def test_window_clears_stale_workspace_when_opened(qtbot, tmp_path: Path):
    workspace = tmp_path / "cache"
    workspace.mkdir()
    stale = workspace / "stale.tmp"
    stale.write_bytes(b"old")

    window = MainWindow(workspace)
    qtbot.addWidget(window)

    assert not stale.exists()


def test_node_panel_shows_runtime_and_cache_information(qtbot, tmp_path: Path):
    window = MainWindow(tmp_path / "cache")
    qtbot.addWidget(window)
    node = window.graph.create_node("anime_gif.GifInputNode")

    node.panel.show_runtime_info(elapsed_seconds=0.125, cache_bytes=2048)

    assert "上次运行耗时：125 ms" in node.panel.node_info.text()
    assert "缓存大小：2.00 KiB" in node.panel.node_info.text()


def test_selected_node_metadata_is_displayed_in_right_panel(qtbot, tmp_path: Path):
    window = MainWindow(tmp_path / "cache")
    qtbot.addWidget(window)
    node = window.graph.create_node("anime_gif.GifInputNode")
    node.output_metadata = {"帧数": 4, "帧时间是否恒定": "否"}

    window._on_selected(node)

    assert "帧数：4" in window.help.metadata.text()
    assert "帧时间是否恒定：否" in window.help.metadata.text()


def test_deleting_node_removes_its_cache(qtbot, tmp_path: Path):
    window = MainWindow(tmp_path / "cache")
    qtbot.addWidget(window)
    node = window.graph.create_node("anime_gif.GifInputNode")
    cache_file = window.backend.for_node(node.id)._job_dir("probe") / "data.bin"
    cache_file.write_bytes(b"cache")
    node.set_selected(True)

    window.delete_selection()

    assert not cache_file.exists()


def test_clear_cache_releases_outputs_and_marks_nodes_dirty(qtbot, tmp_path: Path):
    window = MainWindow(tmp_path / "cache")
    qtbot.addWidget(window)
    node = window.graph.create_node("anime_gif.FormatNode")
    cache_file = window.backend.for_node(node.id)._job_dir("format") / "frame.png"
    cache_file.write_bytes(b"cache")
    node.output_data = object()
    node.preview_output = cache_file
    node.dirty = False

    window.clear_cache()

    assert node.output_data is None
    assert node.preview_output is None
    assert node.dirty
    assert node.panel.status.text().startswith("待运行")
    assert not cache_file.exists()


def test_delete_is_rejected_while_worker_is_busy(qtbot, tmp_path: Path):
    window = MainWindow(tmp_path / "cache")
    qtbot.addWidget(window)
    node = window.graph.create_node("anime_gif.GifInputNode")
    node.set_selected(True)
    window.worker._busy = True

    window.delete_selection()

    assert node in window.graph.all_nodes()
    assert "运行中" in window.statusBar().currentMessage()
    window.worker._busy = False


def test_loading_preset_cleans_old_node_cache(qtbot, tmp_path: Path, monkeypatch):
    window = MainWindow(tmp_path / "cache")
    qtbot.addWidget(window)
    old_node = window.graph.create_node("anime_gif.GifInputNode")
    old_cache = window.backend.for_node(old_node.id)._job_dir("probe") / "data.bin"
    old_cache.write_bytes(b"cache")
    preset = tmp_path / "empty.json"
    empty = MainWindow(tmp_path / "other-cache")
    qtbot.addWidget(empty)
    empty.graph.save_session(str(preset))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *args: (str(preset), ""))

    window.load_preset()

    assert not old_cache.exists()
    assert old_node.id not in window.panels
