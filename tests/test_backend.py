from pathlib import Path

import av
from PIL import Image

from anime_gif_node_studio.backend import MediaBackend
from anime_gif_node_studio.domain import CropSpec, MediaKind, MediaManifest


def make_rgba_gif(path: Path) -> None:
    frames = []
    for x in (1, 3):
        im = Image.new("RGBA", (8, 6), (0, 0, 0, 0))
        im.putpixel((x, 2), (255, 0, 0, 255))
        frames.append(im)
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=100, loop=0, disposal=2, transparency=0)


def make_video(path: Path) -> None:
    container = av.open(str(path), "w")
    stream = container.add_stream("mpeg4", rate=10)
    stream.width, stream.height, stream.pix_fmt = 8, 6, "yuv420p"
    for color in ((255, 0, 0), (0, 255, 0), (0, 0, 255)):
        frame = av.VideoFrame.from_image(Image.new("RGB", (8, 6), color))
        for packet in stream.encode(frame):
            container.mux(packet)
    for packet in stream.encode():
        container.mux(packet)
    container.close()


def test_formats_animated_gif_to_rgba_pngs(tmp_path: Path):
    source = tmp_path / "alpha.gif"
    make_rgba_gif(source)
    artifact = MediaBackend(tmp_path / "cache").format_manifest(
        MediaManifest(MediaKind.ANIMATED_IMAGE, (str(source),), sample_fps=10)
    )
    assert len(artifact.frames) == 2
    assert artifact.has_alpha
    assert Image.open(artifact.frames[0]).mode == "RGBA"


def test_video_trim_crop_scale_and_png_export(tmp_path: Path):
    source = tmp_path / "clip.mp4"
    make_video(source)
    artifact = MediaBackend(tmp_path / "cache").format_manifest(
        MediaManifest(MediaKind.VIDEO, (str(source),), start=0, end=0.21, sample_fps=10,
                      crop=CropSpec(0.25, 0, 0.75, 1), scale_percent=50)
    )
    assert len(artifact.frames) >= 2
    assert (artifact.width, artifact.height) == (2, 3)
    output = tmp_path / "pngs"
    written = MediaBackend(tmp_path / "cache").export_pngs(artifact, output)
    assert len(written) == len(artifact.frames)


def test_color_pingpong_and_gif_export_are_real(tmp_path: Path):
    source = tmp_path / "alpha.gif"
    make_rgba_gif(source)
    backend = MediaBackend(tmp_path / "cache")
    artifact = backend.format_manifest(MediaManifest(MediaKind.ANIMATED_IMAGE, (str(source),), sample_fps=10))
    adjusted = backend.adjust_color(artifact, brightness=15, saturation=10, hue=5)
    bounced = backend.ping_pong(adjusted)
    out = backend.export_gif(bounced, tmp_path / "out.gif", fps=10, colors=64, dither="None", optimize=True)
    assert out.read_bytes()[:6] in (b"GIF87a", b"GIF89a")
    with Image.open(out) as gif:
        assert gif.n_frames == 4
        assert gif.size == (8, 6)
