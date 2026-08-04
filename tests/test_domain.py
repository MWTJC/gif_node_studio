from pathlib import Path

import pytest

from anime_gif_node_studio.domain import CropSpec, MediaKind, MediaManifest, SequenceArtifact


def test_manifest_round_trip_keeps_normalized_edit_plan(tmp_path: Path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"video")
    manifest = MediaManifest(
        kind=MediaKind.VIDEO,
        sources=(str(source),),
        start=1.25,
        end=3.5,
        sample_fps=12.0,
        crop=CropSpec(0.1, 0.2, 0.9, 0.8),
        scale_percent=75,
    )
    assert MediaManifest.from_dict(manifest.to_dict()) == manifest


def test_crop_rejects_inverted_or_out_of_range_bounds():
    with pytest.raises(ValueError):
        CropSpec(0.8, 0.0, 0.2, 1.0)
    with pytest.raises(ValueError):
        CropSpec(-0.1, 0.0, 1.0, 1.0)


def test_sequence_artifact_requires_existing_ordered_frames(tmp_path: Path):
    frame = tmp_path / "frame_000000.png"
    frame.write_bytes(b"png")
    artifact = SequenceArtifact((str(frame),), 10.0, 32, 24, True, str(tmp_path))
    artifact.validate_files()
    with pytest.raises(FileNotFoundError):
        SequenceArtifact((str(tmp_path / "missing.png"),), 10, 1, 1, True, str(tmp_path)).validate_files()
