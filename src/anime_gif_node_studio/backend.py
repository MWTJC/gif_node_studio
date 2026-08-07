from __future__ import annotations

import shutil
import subprocess
import time
import uuid
from pathlib import Path

import av
from PIL import Image, ImageEnhance

from .domain import CropSpec, MediaKind, MediaManifest, SequenceArtifact
from .imagemagick import configure_imagemagick


class MediaBackend:
    def __init__(self, workspace: str | Path, root_workspace: str | Path | None = None, imagemagick=None):
        self.workspace = Path(workspace)
        self.root_workspace = Path(root_workspace) if root_workspace is not None else self.workspace
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.imagemagick = imagemagick or configure_imagemagick()

    def for_node(self, node_id: str) -> "MediaBackend":
        safe_id = "".join(character if character.isalnum() or character in "-_" else "_" for character in node_id)
        return MediaBackend(self.root_workspace / "nodes" / safe_id, self.root_workspace, self.imagemagick)

    def _job_dir(self, prefix: str) -> Path:
        path = self.workspace / f"{prefix}_{uuid.uuid4().hex[:10]}"
        path.mkdir(parents=True)
        return path

    def extract_first_frame(self, manifest: MediaManifest) -> str:
        """Return a representative first-frame image path for the manifest.

        Static sequences already contain images, so their first source is used
        directly; video and animated images get one frame materialized as PNG
        into this backend's workspace.
        """
        if manifest.kind is MediaKind.STATIC_SEQUENCE:
            return manifest.sources[0]
        output = self._job_dir("preview")
        target = output / "frame_000000.png"
        if manifest.kind is MediaKind.ANIMATED_IMAGE:
            with Image.open(manifest.sources[0]) as image:
                image.seek(0)
                image.convert("RGBA").save(target, "PNG")
            return str(target)
        with av.open(manifest.sources[0]) as container:
            stream = container.streams.video[0]
            for frame in container.decode(stream):
                frame.to_image().convert("RGBA").save(target, "PNG")
                return str(target)
        raise ValueError("无法提取视频首帧")

    def crop_preview(self, manifest: MediaManifest, crop: CropSpec) -> str:
        """Apply the crop to the manifest's preview frame and materialize it.

        Uses the preview image carried by the manifest when present, otherwise
        falls back to extracting the first frame from the sources.
        """
        source = manifest.preview or self.extract_first_frame(manifest)
        with Image.open(source) as image:
            rgba = image.convert("RGBA")
            width, height = rgba.size
            box = (
                round(crop.left * width),
                round(crop.top * height),
                round(crop.right * width),
                round(crop.bottom * height),
            )
            cropped = rgba.crop(box)
            target = self._job_dir("crop_preview") / "preview.png"
            cropped.save(target, "PNG")
            return str(target)

    def format_manifest(self, manifest: MediaManifest) -> SequenceArtifact:
        output = self._job_dir("format")
        sample_fps = manifest.sample_fps if manifest.sample_fps else 12.0
        if manifest.kind is MediaKind.STATIC_SEQUENCE:
            source_frames = [(Image.open(path).convert("RGBA"), i / sample_fps) for i, path in enumerate(manifest.sources)]
        elif manifest.kind is MediaKind.ANIMATED_IMAGE:
            source_frames = self._decode_gif_imagemagick(manifest, output / "decoded", sample_fps)
        else:
            source_frames = self._decode_av(manifest, sample_fps)
        written: list[str] = []
        width = height = 0
        for index, (image, seconds) in enumerate(source_frames):
            if manifest.range_mode == "time":
                if manifest.start is not None and seconds + 1e-9 < float(manifest.start):
                    continue
                if manifest.end is not None and seconds >= float(manifest.end):
                    continue
            else:
                if manifest.start is not None and index < int(manifest.start):
                    continue
                if manifest.end is not None and index >= int(manifest.end):
                    continue
            image = self._crop_scale(image.convert("RGBA"), manifest)
            width, height = image.size
            target = output / f"frame_{len(written):06d}.png"
            image.save(target, "PNG")
            written.append(str(target))
        if not written:
            raise ValueError("selected range produced no frames")
        return SequenceArtifact(tuple(written), sample_fps, width, height, True, str(output))

    def _decode_gif_imagemagick(self, manifest: MediaManifest, output: Path, sample_fps: float) -> list[tuple[Image.Image, float]]:
        """Coalesce every GIF frame with ImageMagick, retaining partial-frame animations."""
        output.mkdir(parents=True, exist_ok=True)
        source = manifest.sources[0]
        pattern = output / "frame_%06d.png"
        command = [
            str(self.imagemagick.magick_executable),
            str(source),
            "-coalesce",
            "-define", "png:color-type=6",
            str(pattern),
        ]
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if completed.returncode:
            raise RuntimeError(completed.stderr.strip() or "ImageMagick GIF unpack failed")
        paths = sorted(output.glob("frame_*.png"))
        if not paths:
            raise RuntimeError("ImageMagick GIF unpack produced no frames")

        frames: list[tuple[Image.Image, float]] = []
        for index, path in enumerate(paths):
            with Image.open(path) as image:
                frames.append((image.convert("RGBA").copy(), index / sample_fps))
        return frames

    def _decode_av(self, manifest: MediaManifest, sample_fps: float) -> list[tuple[Image.Image, float]]:
        frames: list[tuple[Image.Image, float]] = []
        with av.open(manifest.sources[0]) as container:
            stream = container.streams.video[0]
            decoded: list[tuple[Image.Image, float]] = []
            for idx, frame in enumerate(container.decode(stream)):
                seconds = float(frame.time) if frame.time is not None else idx / float(stream.average_rate or sample_fps)
                decoded.append((frame.to_image().convert("RGBA"), seconds))
            if not decoded:
                return []
            start = float(manifest.start or 0) if manifest.range_mode == "time" else 0
            end = float(manifest.end) if manifest.range_mode == "time" and manifest.end is not None else decoded[-1][1] + 1 / sample_fps
            next_sample = start
            for image, seconds in decoded:
                if seconds + 1e-9 >= next_sample and seconds < end:
                    frames.append((image, seconds))
                    next_sample += 1 / sample_fps
        return frames

    @staticmethod
    def _crop_scale(image: Image.Image, manifest: MediaManifest) -> Image.Image:
        w, h = image.size
        c = manifest.crop
        box = (round(c.left * w), round(c.top * h), round(c.right * w), round(c.bottom * h))
        image = image.crop(box)
        if manifest.scale_percent != 100:
            scale = manifest.scale_percent / 100
            image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.Resampling.LANCZOS)
        return image

    def adjust_color(self, artifact: SequenceArtifact, brightness: float = 0, saturation: float = 0, hue: float = 0) -> SequenceArtifact:
        output = self._job_dir("color")
        paths: list[str] = []
        for index, source in enumerate(artifact.frames):
            image = Image.open(source).convert("RGBA")
            alpha = image.getchannel("A")
            rgb = image.convert("RGB")
            rgb = ImageEnhance.Brightness(rgb).enhance(max(0, 1 + brightness / 100))
            rgb = ImageEnhance.Color(rgb).enhance(max(0, 1 + saturation / 100))
            if hue:
                hsv = rgb.convert("HSV")
                h, s, v = hsv.split()
                h = h.point(lambda value: (value + round(hue / 360 * 255)) % 256)
                rgb = Image.merge("HSV", (h, s, v)).convert("RGB")
            rgba = rgb.convert("RGBA")
            rgba.putalpha(alpha)
            target = output / f"frame_{index:06d}.png"
            rgba.save(target)
            paths.append(str(target))
        return SequenceArtifact(tuple(paths), artifact.fps, artifact.width, artifact.height, True, str(output))

    def ping_pong(self, artifact: SequenceArtifact) -> SequenceArtifact:
        output = self._job_dir("pingpong")
        order = list(artifact.frames) + list(reversed(artifact.frames))
        paths: list[str] = []
        for index, source in enumerate(order):
            target = output / f"frame_{index:06d}.png"
            shutil.copy2(source, target)
            paths.append(str(target))
        return SequenceArtifact(tuple(paths), artifact.fps, artifact.width, artifact.height, artifact.has_alpha, str(output))

    def export_pngs(self, artifact: SequenceArtifact, directory: str | Path) -> tuple[Path, ...]:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        written = []
        for index, source in enumerate(artifact.frames):
            target = directory / f"frame_{index:06d}.png"
            shutil.copy2(source, target)
            written.append(target)
        return tuple(written)

    def export_gif(self, artifact: SequenceArtifact, path: str | Path, fps: float | None = None,
                   colors: int = 256, dither: str = "FloydSteinberg", optimize: bool = True,
                   loop: int = 0, width_percent: int = 100) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        delay = max(1, round(100 / (fps or artifact.fps)))
        command = [str(self.imagemagick.magick_executable), "-delay", str(delay), "-dispose", "background", *artifact.frames]
        if width_percent != 100:
            command += ["-resize", f"{width_percent}%"]
        if dither == "None":
            command += ["+dither"]
        else:
            command += ["-dither", dither]
        command += ["-colors", str(max(2, min(256, colors))), "-loop", str(loop)]
        if optimize:
            command += ["-coalesce", "-layers", "Optimize"]
        command += ["+set", "comment", str(path)]
        completed = subprocess.run(command, capture_output=True, text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if completed.returncode:
            raise RuntimeError(completed.stderr.strip() or "ImageMagick GIF export failed")
        return path

    def clear_workspace(self) -> None:
        self.workspace.mkdir(parents=True, exist_ok=True)
        for child in self.workspace.iterdir():
            self._remove_path(child)

    def clear_cache(self) -> None:
        if self.workspace == self.root_workspace:
            self.clear_workspace()
            return
        self._remove_path(self.workspace)

    @staticmethod
    def _remove_path(path: Path, attempts: int = 5) -> None:
        """Remove a cache path, tolerating short Windows handle-release races."""
        for attempt in range(attempts):
            try:
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink(missing_ok=True)
                return
            except FileNotFoundError:
                return
            except PermissionError:
                if attempt == attempts - 1:
                    raise
                time.sleep(0.05 * (attempt + 1))

    def cache_size(self) -> int:
        if not self.workspace.exists():
            return 0
        return sum(path.stat().st_size for path in self.workspace.rglob("*") if path.is_file())
