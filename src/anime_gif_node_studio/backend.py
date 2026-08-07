from __future__ import annotations

import ctypes
import io
import shutil
import time
import uuid
from collections.abc import Callable
from pathlib import Path

import av
from PIL import Image, ImageEnhance

from .domain import CropSpec, MediaKind, MediaManifest, SequenceArtifact
from .imagemagick import ImageMagickRuntime, configure_imagemagick, require_wand

ProgressReporter = Callable[[float | None, str], None]


def _wand_quantize_all(wand, number_colors: int, dither_index: int) -> None:
    """对整个图像序列做共享调色板量化（等价 CLI 的 `-colors`）。

    wand 高层 `Image.quantize` 只作用于当前帧；`MagickQuantizeImages` 才对
    列表内全部帧建立统一调色板，避免逐帧独立调色板导致的闪烁/偏色。
    """
    from wand.api import library

    library.MagickQuantizeImages.argtypes = [
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_int,
        ctypes.c_size_t,
        ctypes.c_int,
        ctypes.c_int,
    ]
    library.MagickQuantizeImages.restype = ctypes.c_int
    result = library.MagickQuantizeImages(
        ctypes.c_void_p(wand),
        number_colors,
        23,  # ColorspaceType.sRGB（wand COLORSPACE_TYPES 索引）
        0,  # treedepth：由 ImageMagick 自行确定
        dither_index,
        0,  # measure_error
    )
    if not result:
        raise RuntimeError("ImageMagick 共享调色板量化失败")


class MediaBackend:
    def __init__(
        self,
        workspace: str | Path,
        root_workspace: str | Path | None = None,
        imagemagick: ImageMagickRuntime | None = None,
        progress_callback: ProgressReporter | None = None,
    ):
        self.workspace = Path(workspace)
        self.root_workspace = Path(root_workspace) if root_workspace is not None else self.workspace
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.imagemagick = imagemagick or configure_imagemagick()
        self.progress_callback = progress_callback

    def for_node(self, node_id: str, progress_callback: ProgressReporter | None = None) -> "MediaBackend":
        safe_id = "".join(character if character.isalnum() or character in "-_" else "_" for character in node_id)
        return MediaBackend(
            self.root_workspace / "nodes" / safe_id,
            self.root_workspace,
            self.imagemagick,
            progress_callback if progress_callback is not None else self.progress_callback,
        )

    def _progress(self, fraction: float | None, label: str) -> None:
        if self.progress_callback:
            self.progress_callback(fraction, label)

    def _job_dir(self, prefix: str) -> Path:
        path = self.workspace / f"{prefix}_{uuid.uuid4().hex[:10]}"
        path.mkdir(parents=True)
        return path

    # ------------------------------------------------------------------
    # 预览
    # ------------------------------------------------------------------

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

    # ------------------------------------------------------------------
    # 截取起点帧预览（时间/帧位截取节点运行后，未格式化时显示）
    # ------------------------------------------------------------------

    def extract_start_frame(self, manifest: MediaManifest) -> str | None:
        """物化截取起点的帧作为预览图；尽力而为，失败返回 None 不中断运行。

        - time 模式：视频 PyAV seek 到起点秒解码；
        - frame 模式：静态序列直接引用源文件，GIF 用 PIL 定位帧号，
          视频按帧号换算秒后 seek 解码。
        """
        try:
            if manifest.range_mode == "time":
                if manifest.kind is not MediaKind.VIDEO:
                    return None
                seconds = float(manifest.start) if manifest.start is not None else 0.0
                return self._extract_video_frame(manifest.sources[0], seconds)
            index = int(manifest.start) if manifest.start is not None else 0
            if manifest.kind is MediaKind.STATIC_SEQUENCE:
                if not manifest.sources:
                    return None
                return manifest.sources[min(index, len(manifest.sources) - 1)]
            if manifest.kind is MediaKind.ANIMATED_IMAGE:
                with Image.open(manifest.sources[0]) as image:
                    image.seek(index)
                    target = self._job_dir("preview") / "frame.png"
                    image.convert("RGBA").save(target, "PNG")
                    return str(target)
            with av.open(manifest.sources[0]) as container:
                stream = container.streams.video[0]
                fps = float(stream.average_rate or stream.base_rate or 1.0)
                return self._extract_video_frame(container, index / fps)
        except Exception:
            return None

    def _extract_video_frame(self, container_or_path, seconds: float) -> str | None:
        """解码视频在 seconds 时刻的帧并物化为 PNG；失败返回 None。"""
        try:
            if isinstance(container_or_path, (str, Path)):
                with av.open(container_or_path) as container:
                    return self._extract_video_frame(container, seconds)
            container = container_or_path
            stream = container.streams.video[0]
            if seconds > 0 and stream.time_base is not None:
                offset = int(seconds * stream.time_base.denominator / stream.time_base.numerator)
                container.seek(offset, stream=stream, backward=True)
            for frame in container.decode(stream):
                current = float(frame.time) if frame.time is not None else 0.0
                if current < seconds - 1e-9:
                    continue  # backward seek 落在关键帧，跳过窗口前的帧
                target = self._job_dir("preview") / "frame.png"
                frame.to_image().convert("RGBA").save(target, "PNG")
                return str(target)
        except Exception:
            return None
        return None

    # ------------------------------------------------------------------
    # 格式化（三种源统一流式：逐帧处理、立即写盘，内存峰值 ≈ 单帧）
    # ------------------------------------------------------------------

    def format_manifest(self, manifest: MediaManifest) -> SequenceArtifact:
        output = self._job_dir("format")
        sample_fps = manifest.sample_fps if manifest.sample_fps else 12.0
        if manifest.kind is MediaKind.STATIC_SEQUENCE:
            return self._format_static_sequence(manifest, output, sample_fps)
        if manifest.kind is MediaKind.ANIMATED_IMAGE:
            return self._format_animated_image(manifest, output, sample_fps)
        return self._format_video(manifest, output, sample_fps)

    @staticmethod
    def _in_range(manifest: MediaManifest, index: int, seconds: float) -> bool:
        """范围过滤：time 模式按秒、frame 模式按帧号（与旧 format 循环一致）。"""
        if manifest.range_mode == "time":
            if manifest.start is not None and seconds + 1e-9 < float(manifest.start):
                return False
            if manifest.end is not None and seconds >= float(manifest.end):
                return False
        else:
            if manifest.start is not None and index < int(manifest.start):
                return False
            if manifest.end is not None and index >= int(manifest.end):
                return False
        return True

    def _format_static_sequence(
        self, manifest: MediaManifest, output: Path, sample_fps: float
    ) -> SequenceArtifact:
        written: list[str] = []
        width = height = 0
        total = len(manifest.sources)
        for index, path in enumerate(manifest.sources):
            seconds = index / sample_fps
            if not self._in_range(manifest, index, seconds):
                continue
            with Image.open(path) as image:
                image = self._crop_scale(image.convert("RGBA"), manifest)
            width, height = image.size
            target = output / f"frame_{len(written):06d}.png"
            image.save(target, "PNG")
            written.append(str(target))
            self._progress((index + 1) / total, "处理静态序列")
        if not written:
            raise ValueError("selected range produced no frames")
        return SequenceArtifact(tuple(written), sample_fps, width, height, True, str(output))

    def _format_animated_image(
        self, manifest: MediaManifest, output: Path, sample_fps: float
    ) -> SequenceArtifact:
        """GIF 输入：Wand 合并部分帧（coalesce）后逐帧导出，再走裁剪/缩放。

        注意：这里不再安装 MagickSetImageProgressMonitor 进度监视器——实测该
        监视器与 wand/ImageMagick 组合会产生随机性原生内存崩溃（access
        violation / illegal instruction，进程内偶发），导致解包失败；进度改为
        逐帧显式上报（``self._progress``），coalesce 阶段显示不确定进度。
        """
        require_wand(self.imagemagick, "GIF 解码")
        from wand.image import Image as WandImage

        written: list[str] = []
        width = height = 0
        with WandImage(filename=manifest.sources[0]) as gif:
            gif.coalesce()
            total = len(gif.sequence)
            for index in range(total):
                seconds = index / sample_fps
                if not self._in_range(manifest, index, seconds):
                    continue
                frame = gif.sequence[index]
                with WandImage(image=frame) as single:
                    # 注意：不要强制 alpha_channel=True —— 实测会把整个帧的 alpha 清零
                    # （无 disposal 的 GIF 全部帧透明、disposal=2 的 GIF 首帧透明），
                    # 导致解包出的帧变成“看不见”的透明图。coalesce 后的帧已自带
                    # 正确的 alpha 掩码，直接以 PNG 导出即可保留。
                    single.format = "png"
                    blob = single.make_blob()
                image = Image.open(io.BytesIO(blob)).convert("RGBA")
                image = self._crop_scale(image, manifest)
                width, height = image.size
                target = output / f"frame_{len(written):06d}.png"
                image.save(target, "PNG")
                written.append(str(target))
                self._progress((index + 1) / total, "解包 GIF")
        if not written:
            raise ValueError("selected range produced no frames")
        return SequenceArtifact(tuple(written), sample_fps, width, height, True, str(output))

    def _format_video(self, manifest: MediaManifest, output: Path, sample_fps: float) -> SequenceArtifact:
        """视频流式解码：seek 到窗口起点、解码到窗口终点即停、逐帧写盘即弃。

        对比旧实现（整段视频全部解码并常驻内存后过滤），本方法把内存峰值
        从“全部帧 × RGBA”降到“单帧”；同时只解码 [start, end) 窗口内的帧。
        """
        written: list[str] = []
        width = height = 0
        time_mode = manifest.range_mode == "time"
        with av.open(manifest.sources[0]) as container:
            stream = container.streams.video[0]
            fps = float(stream.average_rate or stream.base_rate or sample_fps)
            duration_s = (
                container.duration / 1_000_000 if getattr(container, "duration", None) else None
            )
            if time_mode:
                window_start = float(manifest.start) if manifest.start is not None else 0.0
                window_end = float(manifest.end) if manifest.end is not None else duration_s
                start_index = 0
                end_index = None
            else:
                start_index = int(manifest.start) if manifest.start is not None else 0
                end_index = int(manifest.end) if manifest.end is not None else None
                window_start = start_index / fps
                window_end = (end_index / fps) if end_index is not None else duration_s
            # 预估窗口帧数，用于进度条；未知时进度为不确定态。
            estimated = 0
            if window_end is not None:
                estimated = max(1, round((window_end - window_start) * fps))
            elif duration_s is not None:
                estimated = max(1, round(duration_s * fps))

            if window_start and window_start > 0 and stream.time_base is not None:
                offset = int(window_start * stream.time_base.denominator / stream.time_base.numerator)
                container.seek(offset, stream=stream, backward=True)

            next_sample = window_start
            decoded = 0
            for frame in container.decode(stream):
                seconds = float(frame.time) if frame.time is not None else decoded / fps
                if seconds < window_start - 1e-9:
                    continue  # backward seek 会落在关键帧，先跳过窗口前的帧
                if window_end is not None and seconds >= window_end:
                    break
                decoded += 1
                take = False
                if time_mode:
                    if seconds + 1e-9 >= next_sample:
                        take = True
                        next_sample += 1 / sample_fps
                else:
                    index = self._frame_index(frame, stream, fps)
                    if index is None:
                        index = start_index + decoded - 1
                    if start_index <= index and (end_index is None or index < end_index):
                        take = True
                if take:
                    image = self._frame_to_image(frame, manifest)
                    width, height = image.size
                    target = output / f"frame_{len(written):06d}.png"
                    image.save(target, "PNG")
                    written.append(str(target))
                if decoded % 10 == 0:
                    fraction = min(0.99, decoded / estimated) if estimated else None
                    self._progress(fraction, f"解码视频 {decoded} 帧")
        if not written:
            raise ValueError("selected range produced no frames")
        return SequenceArtifact(tuple(written), sample_fps, width, height, True, str(output))

    @staticmethod
    def _frame_index(frame: av.VideoFrame, stream: av.VideoStream, fps: float) -> int | None:
        """由 PTS 推算全局帧号；PTS 缺失时返回 None（调用方回退为计数）。"""
        pts = frame.pts
        if pts is None or stream.time_base is None:
            return None
        start_pts = getattr(stream, "start_time", None) or 0
        index = round((pts - start_pts) * float(stream.time_base) * fps)
        return max(0, index)

    @staticmethod
    def _frame_to_image(frame: av.VideoFrame, manifest: MediaManifest) -> Image.Image:
        """单帧处理：swscale 一步完成缩放+RGBA 转换（先缩放后裁剪，省内存）。"""
        scale = manifest.scale_percent / 100
        sw = max(1, round(frame.width * scale))
        sh = max(1, round(frame.height * scale))
        rgba = frame.reformat(width=sw, height=sh, format="rgba").to_image()
        c = manifest.crop
        w, h = rgba.size
        box = (round(c.left * w), round(c.top * h), round(c.right * w), round(c.bottom * h))
        return rgba.crop(box)

    @staticmethod
    def _crop_scale(image: Image.Image, manifest: MediaManifest) -> Image.Image:
        w, h = image.size
        c = manifest.crop
        box = (round(c.left * w), round(c.top * h), round(c.right * w), round(c.bottom * h))
        image = image.crop(box)
        if manifest.scale_percent != 100:
            scale = manifest.scale_percent / 100
            image = image.resize(
                (max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                Image.Resampling.LANCZOS,
            )
        return image

    # ------------------------------------------------------------------
    # 序列变换与导出
    # ------------------------------------------------------------------

    def adjust_color(
        self, artifact: SequenceArtifact, brightness: float = 0, saturation: float = 0, hue: float = 0
    ) -> SequenceArtifact:
        output = self._job_dir("color")
        paths: list[str] = []
        total = len(artifact.frames)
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
            self._progress((index + 1) / total, "色彩调整")
        return SequenceArtifact(tuple(paths), artifact.fps, artifact.width, artifact.height, True, str(output))

    def ping_pong(self, artifact: SequenceArtifact) -> SequenceArtifact:
        output = self._job_dir("pingpong")
        order = list(artifact.frames) + list(reversed(artifact.frames))
        paths: list[str] = []
        total = len(order)
        for index, source in enumerate(order):
            target = output / f"frame_{index:06d}.png"
            shutil.copy2(source, target)
            paths.append(str(target))
            self._progress((index + 1) / total, "序列往复")
        return SequenceArtifact(tuple(paths), artifact.fps, artifact.width, artifact.height, artifact.has_alpha, str(output))

    def export_pngs(self, artifact: SequenceArtifact, directory: str | Path) -> tuple[Path, ...]:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        written = []
        total = len(artifact.frames)
        for index, source in enumerate(artifact.frames):
            target = directory / f"frame_{index:06d}.png"
            shutil.copy2(source, target)
            written.append(target)
            self._progress((index + 1) / total, "导出 PNG")
        return tuple(written)

    def export_gif(
        self,
        artifact: SequenceArtifact,
        path: str | Path,
        fps: float | None = None,
        colors: int = 256,
        dither: str = "FloydSteinberg",
        optimize: bool = True,
        loop: int = 0,
        width_percent: int = 100,
    ) -> Path:
        """GIF 导出（Wand，无 CLI 子进程）。

        流程：逐帧载入（含缩放/dispose）→ MagickQuantizeImages 共享调色板量化
        → coalesce → optimize_layers 帧优化 → 重设帧延迟 → loop → 保存。
        与旧 CLI 命令 `-delay -dispose frames -resize -dither -colors -loop
        -coalesce -layers Optimize` 行为对齐。
        """
        require_wand(self.imagemagick, "GIF 导出")
        import wand.image as wand_image
        from wand.image import Image as WandImage

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        delay = max(1, round(100 / (fps or artifact.fps)))
        target_width = artifact.width
        target_height = artifact.height
        if width_percent != 100:
            target_width = max(1, round(target_width * width_percent / 100))
            target_height = max(1, round(target_height * width_percent / 100))
        dither_method = wand_image.DITHER_METHODS.index(
            {
                "FloydSteinberg": "floyd_steinberg",
                "Riemersma": "riemersma",
                "None": "no",
            }.get(dither, "no")
        )

        total = len(artifact.frames)
        with WandImage() as gif:
            for index, frame_path in enumerate(artifact.frames):
                with WandImage(filename=frame_path) as frame:
                    if width_percent != 100:
                        frame.resize(target_width, target_height)
                    frame.dispose = "background"
                    gif.sequence.append(frame)
                self._progress((index + 1) / total, "载入帧")

            # 说明：进度不再依赖 MagickSetImageProgressMonitor（与 wand 组合存在
            # 随机性原生崩溃，见 _format_animated_image 注释）；各阶段用显式
            # 进度上报，长操作（量化/优化）期间为不确定进度。
            _wand_quantize_all(gif.wand, max(2, min(256, colors)), dither_method)
            self._progress(1.0, "量化调色板")

            if optimize:
                gif.coalesce()
                gif.optimize_layers()
                self._progress(1.0, "优化帧")

            # 优化会重建帧，延迟需在 optimize 之后重设（wand 文档说明）。
            for frame in gif.sequence:
                frame.delay = delay
            gif.loop = loop

            gif.save(filename=str(path))
            self._progress(1.0, "导出完成")
        return path

    # ------------------------------------------------------------------
    # 缓存管理
    # ------------------------------------------------------------------

    def clear_workspace(self) -> None:
        self.workspace.mkdir(parents=True, exist_ok=True)
        for child in self.workspace.iterdir():
            self._remove_path(child)

    def clear_cache(self) -> None:
        if self.workspace == self.root_workspace:
            self.clear_workspace()
            return
        self._remove_path(self.workspace)

    def snapshot_workspace(self) -> list[Path]:
        """列出本节点工作区顶层的既有产物（上一次运行留下的缓存）。

        在节点重新运行前调用；执行成功后把这些条目交给
        :meth:`clear_previous_run` 删除。
        """
        if not self.workspace.exists():
            return []
        return list(self.workspace.iterdir())

    def clear_previous_run(self, snapshot: list[Path], keep: set[Path] | None = None) -> None:
        """删除节点重新运行前的旧缓存（尽力而为，失败不中断运行）。

        ``snapshot`` 须在本次运行开始前捕获；``keep`` 中的路径跳过
        （例如被本次运行原地覆盖的固定文件 gif_export 的 preview.gif）。
        """
        keep = keep or set()
        for path in snapshot:
            if path in keep:
                continue
            try:
                self._remove_path(path)
            except Exception:
                pass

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
