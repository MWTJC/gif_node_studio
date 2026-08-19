"""MediaBackend 解码/格式化 mixin：首帧提取、裁剪预览、流式格式化解码、并行 PNG 落盘。"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

import av
from PIL import Image

from ..core.domain import CropSpec, MediaKind, MediaManifest, SequenceArtifact
from .image_utils import (
    DEFAULT_SEQUENCE_FPS,
    PNG_CACHE_COMPRESS_LEVEL,
    PNG_EXPORT_WORKERS,
    _wand_rgba_bytes,
)
from .imagemagick import require_wand
from .media_info import gif_native_fps


class MediaBackendFormatMixin:
    """解码/格式化/预览提取（MediaBackend 的一部分）。"""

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
        """物化源窗口内全部帧为图片序列。

        序列产物**不携带帧率/帧速信息**（用户需求）：帧率只作为格式化解码
        内部的窗口换算依据（视频流帧率 / GIF 帧时间换算 / 静态序列默认 12），
        不写入产物；需要帧率的节点（GIF 合成、抽帧）由用户把帧速作为参数输入。
        """
        output = self._job_dir("format")
        if manifest.kind is MediaKind.STATIC_SEQUENCE:
            return self._format_static_sequence(manifest, output)
        if manifest.kind is MediaKind.ANIMATED_IMAGE:
            return self._format_animated_image(manifest, output)
        return self._format_video(manifest, output)

    @staticmethod


    def _in_range(manifest: MediaManifest, index: int, seconds: float) -> bool:
        """范围过滤：清单携带的合成窗口（time 按秒、frame 按帧号）单份生效。"""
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



    def _format_static_sequence(self, manifest: MediaManifest, output: Path) -> SequenceArtifact:
        total = len(manifest.sources)

        def process(index: int) -> Image.Image | None:
            path = manifest.sources[index]
            seconds = index / DEFAULT_SEQUENCE_FPS
            if not self._in_range(manifest, index, seconds):
                return None
            with Image.open(path) as image:
                return self._crop_scale(image.convert("RGBA"), manifest)

        written = self._parallel_pil_export(total, output, "处理静态序列", process)
        if not written:
            raise ValueError("selected range produced no frames")
        # 尺寸以首帧为准（产物帧尺寸一致）。
        with Image.open(written[0]) as image:
            width, height = image.size
        return SequenceArtifact(written, width, height, True, str(output))



    def _format_animated_image(self, manifest: MediaManifest, output: Path) -> SequenceArtifact:
        """GIF 输入：Wand 合并部分帧（coalesce）后逐帧导出，再走裁剪/缩放。

        注意：这里不再安装 MagickSetImageProgressMonitor 进度监视器——实测该
        监视器与 wand/ImageMagick 组合会产生随机性原生内存崩溃（access
        violation / illegal instruction，进程内偶发），导致解包失败；进度改为
        逐帧显式上报（``self._progress``），coalesce 阶段显示不确定进度。

        帧率仅用于窗口换算（帧号 → 秒，见 ``gif_native_fps``），不写入产物。
        """
        require_wand(self.imagemagick, "GIF 解码")
        from wand.image import Image as WandImage

        fps = gif_native_fps(manifest.sources[0])
        written: list[str] = []
        width = height = 0
        # 解码循环只做「原始 RGBA 字节直取 + 裁剪/缩放」，不再走
        # 「wand PNG 编码 → PIL 解码」的双重编码（实测主循环 40ms/帧 → 1.6ms/帧）；
        # 裁剪/缩放仍在 PIL 完成（与其它格式化路径同语义），PNG 编码交给
        # 有界线程池并行（内存上界 ≈ PNG_EXPORT_WORKERS×2 帧），解码流式不整段缓冲。
        save_sem = threading.BoundedSemaphore(PNG_EXPORT_WORKERS * 2)
        futures: list[Future] = []
        with WandImage(filename=manifest.sources[0]) as gif:
            gif.coalesce()
            total = len(gif.sequence)
            with ThreadPoolExecutor(max_workers=PNG_EXPORT_WORKERS) as pool:
                for index in range(total):
                    seconds = index / fps
                    if not self._in_range(manifest, index, seconds):
                        continue
                    frame = gif.sequence[index]
                    # 注意：不要强制 alpha_channel=True —— 实测会把整个帧的 alpha 清零
                    # （无 disposal 的 GIF 全部帧透明、disposal=2 的 GIF 首帧透明），
                    # 导致解包出的帧变成“看不见”的透明图。coalesce 后的帧已自带
                    # 正确的 alpha 掩码；_wand_rgba_bytes 只读像素，不做任何 alpha 操作。
                    raw, frame_width, frame_height = _wand_rgba_bytes(frame)
                    image = Image.frombytes("RGBA", (frame_width, frame_height), raw)
                    image = self._crop_scale(image, manifest)
                    width, height = image.size
                    target = output / f"frame_{len(written):06d}.png"
                    save_sem.acquire()
                    futures.append(pool.submit(self._parallel_pil_save_bounded, image, target, save_sem))
                    written.append(str(target))
                    self._progress((index + 1) / total, "解包 GIF")
                # 等待全部保存完成（异常在此重新抛出）。
                self._drain_save_futures(futures)
        if not written:
            raise ValueError("selected range produced no frames")
        return SequenceArtifact(tuple(written), width, height, True, str(output))



    def _format_video(self, manifest: MediaManifest, output: Path) -> SequenceArtifact:
        """视频流式解码：seek 到窗口起点、解码到窗口终点即停、逐帧写盘即弃。

        对比旧实现（整段视频全部解码并常驻内存后过滤），本方法把内存峰值
        从“全部帧 × RGBA”降到“单帧”；同时只解码 [start, end) 窗口内的帧。

        清单携带的截取窗口已是**逐级合成**后的单份绝对窗口（时间截取 + 帧位
        截取等任意链式组合在节点处折算为源坐标系，见 compose_trim）。窗口内
        的帧全部保留（改帧速请接「抽帧」节点，帧速由用户参数输入）。
        帧率仅用于窗口换算（秒↔帧号、进度预估），不写入产物。
        """
        written: list[str] = []
        width = height = 0
        time_mode = manifest.range_mode == "time"
        with av.open(manifest.sources[0]) as container:
            stream = container.streams.video[0]
            fps = float(stream.average_rate or stream.base_rate or DEFAULT_SEQUENCE_FPS)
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

            decoded = 0
            # 保存与解码解耦：解码循环只负责解出 PIL 帧，保存交给有界线程池并行
            # （内存上界 ≈ PNG_EXPORT_WORKERS×2 帧），解码流式不整段缓冲。
            save_sem = threading.BoundedSemaphore(PNG_EXPORT_WORKERS * 2)
            futures: list[Future] = []
            with ThreadPoolExecutor(max_workers=PNG_EXPORT_WORKERS) as pool:
                for frame in container.decode(stream):
                    seconds = float(frame.time) if frame.time is not None else decoded / fps
                    if seconds < window_start - 1e-9:
                        continue  # backward seek 会落在关键帧，先跳过窗口前的帧
                    if window_end is not None and seconds >= window_end:
                        break
                    decoded += 1
                    take = False
                    if time_mode:
                        take = True  # 时间窗内全部帧保留（不再按采样帧率抽样）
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
                        save_sem.acquire()
                        futures.append(pool.submit(self._parallel_pil_save_bounded, image, target, save_sem))
                        written.append(str(target))
                    if decoded % 10 == 0:
                        fraction = min(0.99, decoded / estimated) if estimated else None
                        self._progress(fraction, f"解码视频 {decoded} 帧")
                # 等待全部保存完成（异常在此重新抛出）。
                self._drain_save_futures(futures)
        if not written:
            raise ValueError("selected range produced no frames")
        return SequenceArtifact(tuple(written), width, height, True, str(output))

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
    # 序列逐帧 PNG 导出（并行）：PNG 编码是 CPU 密集操作，编码期间 GIL 释放
    # （Pillow zlib 段 / wand 经 ctypes 调 C 库），多线程可真实利用多核。
    # 实测（30 帧 1920×1080 RGBA）：wand 默认编码串行 ≈6.2s → 并行 ≈1.6s；
    # PIL 串行 ≈1.4s → 并行 ≈0.4s。克隆本身几乎免费（MagickCloneImage
    # 30 帧 ≈ 2ms），瓶颈在编码器。
    # ------------------------------------------------------------------



    def _parallel_pil_export(
        self,
        total: int,
        output: Path,
        label: str,
        process: Callable[[int], Image.Image | None],
        *,
        compress_level: int = PNG_CACHE_COMPRESS_LEVEL,
    ) -> tuple[str, ...]:
        """并行逐帧处理 + 保存 PNG（Pillow 路径）。

        ``process(index)`` 在 worker 线程内打开/处理第 index 帧并返回 PIL Image
        （返回 ``None`` 表示跳过该帧，如超出截取窗口）。worker 先保存到临时名，
        主线程按源顺序整理为 ``frame_{顺序号:06d}.png``（``os.replace`` 同目录
        重命名，原子且廉价），保证命名与旧实现一致。内存峰值 ≈ 并发 worker ×
        单帧（worker 内的图像随保存完成即释放，不整段缓冲）。
        """
        output = Path(output)
        tmp = [output / f".tmp_{index:06d}.png" for index in range(total)]

        def job(index: int):
            image = process(index)
            if image is None:
                return None
            image.save(tmp[index], "PNG", compress_level=compress_level)
            return index

        with ThreadPoolExecutor(max_workers=PNG_EXPORT_WORKERS) as pool:
            finished = set(pool.map(job, range(total)))
        written: list[str] = []
        for index in range(total):
            if index in finished:
                final = output / f"frame_{len(written):06d}.png"
                os.replace(tmp[index], final)
                written.append(str(final))
            self._progress((index + 1) / total, label)
        return tuple(written)



    def _parallel_pil_save_bounded(
        self, image: Image.Image, target: Path, semaphore: threading.BoundedSemaphore
    ) -> None:
        """有界并行保存单帧 PNG（供流式解码路径调用，worker 线程执行）。

        ``semaphore`` 限制在途未保存帧数（≈ 内存上界），保存完成后释放，
        使解码循环可以继续提交下一帧，不整段缓冲。
        """
        try:
            image.save(target, "PNG", compress_level=PNG_CACHE_COMPRESS_LEVEL)
        finally:
            semaphore.release()



    def _drain_save_futures(self, futures: list[Future]) -> None:
        """等待流式解码路径提交的全部保存任务完成；异常在此重新抛出。"""
        for future in futures:
            future.result()

    # ------------------------------------------------------------------
    # 序列变换与导出
    # ------------------------------------------------------------------
