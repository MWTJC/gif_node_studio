from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from PIL import Image, ImageEnhance

from .backend import MediaBackend
from .domain import CropSpec, MediaKind, MediaManifest, SequenceArtifact
from .sequence import discover_numbered_sequence


def execute_node(kind: str, inputs: list[Any], params: dict[str, Any], backend: MediaBackend) -> Any:
    upstream = inputs[0] if inputs else None
    if kind in {"video_input", "gif_input", "image_sequence_input"}:
        path = params.get("path", "")
        if not path:
            raise ValueError("请选择输入文件")
        if kind == "image_sequence_input":
            sources = tuple(str(item) for item in discover_numbered_sequence(path))
            media_kind = MediaKind.STATIC_SEQUENCE
        else:
            sources = (str(Path(path)),)
            media_kind = MediaKind.VIDEO if kind == "video_input" else MediaKind.ANIMATED_IMAGE
        return MediaManifest(media_kind, sources)
    if upstream is None:
        raise ValueError("节点缺少输入连接")
    if kind == "trim":
        end = float(params["end"])
        return replace(upstream, range_mode=params["range_mode"], start=float(params["start"]), end=end or None, sample_fps=float(params["sample_fps"]))
    if kind == "crop":
        crop = CropSpec(*(float(params[name]) / 100 for name in ("left", "top", "right", "bottom")))
        return replace(upstream, crop=crop)
    if kind == "format":
        return backend.format_manifest(replace(upstream, scale_percent=int(params["scale_percent"])))
    if kind in {"brightness", "saturation", "hue"}:
        values = {kind: float(params["amount"])}
        return backend.adjust_color(upstream, **values)
    if kind == "color_balance":
        return _color_balance(backend, upstream, params)
    if kind == "ping_pong":
        return backend.ping_pong(upstream)
    if kind == "gif_export":
        if not params.get("path"):
            raise ValueError("请选择 GIF 输出路径")
        return backend.export_gif(upstream, params["path"], fps=float(params["fps"]), colors=int(params["colors"]), dither=params["dither"], optimize=bool(params["optimize"]), width_percent=int(params["size_percent"]))
    if kind == "png_export":
        if not params.get("path"):
            raise ValueError("请选择 PNG 输出文件夹")
        return backend.export_pngs(upstream, params["path"])
    raise KeyError(kind)


def _color_balance(backend: MediaBackend, artifact: SequenceArtifact, params: dict[str, Any]) -> SequenceArtifact:
    output = backend._job_dir("balance")
    paths = []
    factors = tuple(max(0, 1 + float(params[name]) / 100) for name in ("red", "green", "blue"))
    for index, source in enumerate(artifact.frames):
        image = Image.open(source).convert("RGBA")
        r, g, b, a = image.split()
        channels = [channel.point(lambda value, factor=factor: min(255, round(value * factor))) for channel, factor in zip((r, g, b), factors)]
        target = output / f"frame_{index:06d}.png"
        Image.merge("RGBA", (*channels, a)).save(target)
        paths.append(str(target))
    return SequenceArtifact(tuple(paths), artifact.fps, artifact.width, artifact.height, True, str(output))
