from pathlib import Path

from PIL import Image

from anime_gif_node_studio.backend import MediaBackend
from anime_gif_node_studio.executors import execute_node


def test_end_to_end_static_sequence_through_node_executors(tmp_path: Path):
    for index, color in enumerate(((255, 0, 0, 255), (0, 255, 0, 128), (0, 0, 255, 255)), 1):
        Image.new("RGBA", (16, 12), color).save(tmp_path / f"anime_{index:04d}.png")
    backend = MediaBackend(tmp_path / "cache")
    manifest = execute_node("image_sequence_input", [], {"path": str(tmp_path / "anime_0001.png")}, backend)
    manifest = execute_node("trim", [manifest], {"range_mode": "frame", "start": 0, "end": 3, "sample_fps": 8}, backend)
    manifest = execute_node("crop", [manifest], {"left": 25, "top": 0, "right": 75, "bottom": 100}, backend)
    sequence = execute_node("format", [manifest], {"scale_percent": 100}, backend)
    sequence = execute_node("brightness", [sequence], {"amount": 10}, backend)
    sequence = execute_node("ping_pong", [sequence], {}, backend)
    output = execute_node("gif_export", [sequence], {"path": str(tmp_path / "result.gif"), "fps": 8,
                          "size_percent": 100, "colors": 64, "dither": "None", "optimize": True}, backend)
    with Image.open(output) as gif:
        assert gif.n_frames == 6
        assert gif.size == (8, 12)
