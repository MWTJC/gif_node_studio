from pathlib import Path

from PIL import Image

from anime_gif_node_studio.sequence import discover_numbered_sequence


def test_discovers_only_matching_numeric_suffix_and_preserves_gaps(tmp_path: Path):
    for name in ("shot_0001.png", "shot_0003.png", "shot_other.png", "other_0002.png"):
        Image.new("RGBA", (2, 2)).save(tmp_path / name)
    paths = discover_numbered_sequence(tmp_path / "shot_0001.png")
    assert [p.name for p in paths] == ["shot_0001.png", "shot_0003.png"]
