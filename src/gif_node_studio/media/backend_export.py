"""MediaBackend 导出 mixin：ico 合成/写入、GIF 合成与 gifsicle 优化、PNG 序列导出。"""

from __future__ import annotations

import io
import os
import shutil
import struct
import subprocess
from pathlib import Path
from PIL import Image

from ..core.domain import MediaKind, MediaManifest, SequenceArtifact
from .gifsicle import (
    CREATE_NO_WINDOW_FLAG,
    GIFSICLE_TIMEOUT_S,
    build_gifsicle_args,
    configure_gifsicle,
    require_gifsicle,
)
from .image_utils import (
    ICON_SIZES,
    PNG_CACHE_COMPRESS_LEVEL,
    _bmp_dib_bytes,
    _save_wand_png,
    _wand_quantize_all,
)
from .imagemagick import require_wand


def _sequence_within_color_budget(frames, budget: int = 256) -> bool:
    """整条序列的**跨帧颜色并集**是否 ≤ budget（GIF 全局色表上限 256）。

    - 逐帧 PIL ``getcolors(budget)``：单帧颜色数 > budget 返回 None → False；
    - 并集用 Python set 累积（每帧 ≤ budget 项，内存有界），超过 budget 即
      短路返回 False；
    - RGBA 计数（含 Alpha）：对 GIF 1-bit 透明语义偏保守，安全；
    - 供 ``_assemble_gif`` 判定「已 ≤256 色 → 跳过二次量化」（ADR-0121）。
    """
    seen: set[tuple[int, int, int, int]] = set()
    for path in frames:
        with Image.open(path) as image:
            colors = image.convert("RGBA").getcolors(budget)
            if colors is None:
                return False
            for _count, color in colors:
                seen.add(color)
                if len(seen) > budget:
                    return False
    return True


class MediaBackendExportMixin:
    """导出（MediaBackend 的一部分）。"""

    def icon_compose(
        self,
        inputs: list[SequenceArtifact],
        auto_grade: bool = True,
    ) -> SequenceArtifact:
        """ico 合成（多路单帧序列 → 多尺寸图标序列）。

        - 至少一个输入序列；每个输入序列**必须为单帧**（长度 ≠ 1 抛清晰
          中文错误，用户需求）；
        - ``auto_grade``（自动分级）勾选：取分辨率最高的输入，按常见 icon
          分辨率阶梯（16/24/32/48/64/128/256/512/1024）逐级缩小
          （**只缩小**：目标尺寸 ≤ 源最小边；**最小保证 16×16**；源小于
          16×16 时无法分级 → 抛错）。每级按「适合」策略等比缩放并居中贴到
          该尺寸的方形透明画布（图标均为方形，非方形源不拉伸）；
        - 不勾选：按输入端口顺序原样输出各输入的单帧（用户手动提供各尺寸）。

        输出序列每帧 = 一个尺寸等级（升序）；``width/height`` = 最大帧尺寸。
        """
        artifacts = [value for value in inputs if value is not None]
        if not artifacts:
            raise ValueError("ico 合成：至少需要连接一个输入序列")
        for index, value in enumerate(artifacts):
            if not isinstance(value, SequenceArtifact):
                raise ValueError("ico 合成：输入必须是图片序列")
            if len(value.frames) != 1:
                raise ValueError(
                    f"ico 合成：输入序列长度必须为 1（单帧），"
                    f"第 {index + 1} 个输入为 {len(value.frames)} 帧"
                )
        output = self._job_dir("ico")
        if auto_grade:
            source = max(artifacts, key=lambda value: value.width * value.height)
            with Image.open(source.frames[0]) as image:
                rgba = image.convert("RGBA")
            src_w, src_h = rgba.size
            sizes = tuple(size for size in ICON_SIZES if size <= min(src_w, src_h))
            if not sizes:
                raise ValueError(
                    f"ico 合成：源分辨率 {src_w}×{src_h} 小于 16×16，无法自动分级"
                )
            resampler = Image.Resampling.LANCZOS
            frames: list[str] = []
            for index, size in enumerate(sizes):
                scaled = self._scale_to_canvas(rgba, size, size, "fit", resampler)
                target = output / f"frame_{index:06d}.png"
                scaled.save(target, "PNG", compress_level=PNG_CACHE_COMPRESS_LEVEL)
                frames.append(str(target))
                self._progress((index + 1) / len(sizes), "ico 合成")
            return SequenceArtifact(
                tuple(frames), sizes[-1], sizes[-1], True, str(output)
            )
        # 手动分级：按输入端口顺序复制各输入的单帧。
        frames = []
        max_w = max_h = 0
        for index, value in enumerate(artifacts):
            target = output / f"frame_{index:06d}.png"
            shutil.copy2(value.frames[0], target)
            frames.append(str(target))
            with Image.open(value.frames[0]) as image:
                max_w = max(max_w, image.width)
                max_h = max(max_h, image.height)
        return SequenceArtifact(
            tuple(frames), max_w, max_h, any(value.has_alpha for value in artifacts), str(output)
        )



    def write_ico(self, artifact: SequenceArtifact, path: str | Path) -> Path:
        """把多尺寸序列帧写入 .ico 容器，返回路径。

        ICO 容器（ICONDIR + ICONDIRENTRY×N + 图像数据）按 Vista 约定：
        尺寸 ≥256 的条目 width/height 字节写 0 且图像数据用 **PNG**
        （DIB 的 1 字节尺寸字段装不下 256+）；小尺寸用经典 **32bpp BMP DIB**
        （BITMAPINFOHEADER + 自底向上 BGRA + 全零 AND 掩码，alpha 由 DIB
        携带）。每帧一个条目，保持序列帧顺序（ico 合成输出即各分辨率升序）。
        """
        import io
        import struct

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        entries: list[tuple[int, int, bytes]] = []
        for source in artifact.frames:
            with Image.open(source) as image:
                rgba = image.convert("RGBA")
            width, height = rgba.size
            if max(width, height) >= 256:
                buffer = io.BytesIO()
                rgba.save(buffer, "PNG")
                data = buffer.getvalue()
            else:
                data = _bmp_dib_bytes(rgba)
            entries.append((width, height, data))
        count = len(entries)
        header_size = 6 + 16 * count
        with open(path, "wb") as file:
            file.write(struct.pack("<HHH", 0, 1, count))
            offset = header_size
            for width, height, data in entries:
                width_byte = 0 if width >= 256 else width
                height_byte = 0 if height >= 256 else height
                file.write(
                    struct.pack(
                        "<BBBBHHII", width_byte, height_byte, 0, 0, 1, 32, len(data), offset
                    )
                )
                offset += len(data)
            for _width, _height, data in entries:
                file.write(data)
        return path



    def export_pngs(self, artifact: SequenceArtifact, directory: str | Path, prefix: str = "frame_") -> tuple[Path, ...]:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        written = []
        total = len(artifact.frames)
        for index, source in enumerate(artifact.frames):
            target = directory / f"{prefix}{index:06d}.png"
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
        loop: int = 0,
        width_percent: int = 100,
    ) -> Path:
        """GIF 导出（Wand，无 CLI 子进程）。

        流程：逐帧载入（含缩放）→ MagickQuantizeImages 共享调色板量化
        → 重设帧延迟 → loop → 保存。

        按输入**原样合成**（见[关键 ADR-0077]）：不做帧优化/透明优化，
        帧间未变化区域全幅存储（旧版 optimize_layers/optimize_transparency
        参数及其内容包围盒裁剪已移除，优化交由后续「GIF 优化」节点/
        gifsicle 承担）。与旧 CLI 命令 `-delay -dispose frames -resize
        -dither -colors -loop` 行为对齐。
        """
        require_wand(self.imagemagick, "GIF 导出")
        import wand.image as wand_image

        # 帧速由调用方（GIF 合成节点的「帧速」参数）输入，序列产物不携带帧率
        # 信息，不再有产物帧率回退。
        if not fps or fps <= 0:
            raise ValueError("导出 GIF 需要帧速参数（请设置 GIF 合成节点的「帧速」）")
        delay = max(1, round(100 / fps))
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
        return self._assemble_gif(
            artifact, path, delay=delay,
            target_width=target_width, target_height=target_height,
            colors=colors, dither_index=dither_method,
            loop=loop,
        )



    def optimize_gif(
        self,
        manifest: MediaManifest,
        path: str | Path,
        *,
        optimize: str = "o3",
        lossy: int = 0,
        recolor: bool = False,
        colors: int = 128,
        color_method: str = "diversity",
        dither: str = "floyd-steinberg",
        colormap: str = "none",
        colormap_file: str | None = None,
        careful: bool = False,
    ) -> tuple[MediaManifest, int, int]:
        """gifsicle 后处理：GIF 文件级优化（文件进/文件出，一次有界子进程调用）。

        对应[关键 ADR-0078]的「GIF 优化」节点后端：输入为 GIF 文件清单
        （GIF 合成节点的「格式化清单」输出），输出为优化后的 GIF 文件——
        wand 管像素质量（合成），gifsicle 管文件体积（-O3 帧优化 /
        --lossy 有损压缩 / GIF 级再降色 / 固定色板），职责互补，不破坏
        wand 组装的共享调色板。

        参数（机器键，见 ``options.GIFSICLE_*`` 与 ``gifsicle.build_gifsicle_args``）：
        ``optimize`` = none/o1/o2/o3；``lossy`` = 0–200（0=不启用有损）；
        ``recolor`` 开启 GIF 级再降色后，``colors``（2–256）/``color_method``
        （diversity/blend-diversity/median-cut）/``dither``（none/…）/
        ``colormap``（none/web/gray/bw/file）与 ``colormap_file`` 生效；
        ``careful`` = --careful 兼容模式。

        返回 ``(新清单, 优化前字节数, 优化后字节数)``；输出先写临时文件
        再原子替换到 ``path``（失败不破坏旧缓存）。
        """
        runtime = configure_gifsicle()
        require_gifsicle(runtime, "GIF 优化")
        if manifest is None or not manifest.sources:
            raise ValueError("GIF 优化：节点无输入")
        source = Path(manifest.sources[0])
        if not source.is_file() or source.suffix.lower() != ".gif":
            raise ValueError(f"GIF 优化：输入清单必须指向 GIF 文件（{source}）")
        palette_path: Path | None = None
        if colormap == "file":
            if not colormap_file:
                raise ValueError("GIF 优化：固定色板选择「自定义文件」但未提供色板文件")
            palette_path = Path(colormap_file)
            if not palette_path.is_file():
                raise ValueError(f"GIF 优化：色板文件不存在：{palette_path}")

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f"{path.name}.tmp")
        args = build_gifsicle_args(
            source,
            temp,
            optimize=optimize,
            lossy=lossy,
            recolor=recolor,
            colors=colors,
            color_method=color_method,
            dither=dither,
            colormap=colormap,
            colormap_file=str(palette_path) if palette_path is not None else None,
            careful=careful,
        )
        before = source.stat().st_size
        # 单次子进程调用（gifsicle 无进度 API）；期间进度为不确定态，
        # 停止落在下一个检查点（与 wand 长调用的限制一致）。
        self._progress(None, "gifsicle 优化中")
        # stdin=subprocess.DEVNULL：双击启动（无控制台）下标准句柄无效，
        # subprocess._get_handles 处理 stdin 继承抛 WinError 6（Nuitka #3030）；
        # gifsicle 只读输入文件不读 stdin，显式 DEVNULL 绕开（与探测一致）。
        # creationflags：无控制台父进程启动控制台子进程会闪黑框，禁止新窗口。
        try:
            proc = subprocess.run(
                [str(runtime.exe), *args],
                capture_output=True,
                text=True,
                timeout=GIFSICLE_TIMEOUT_S,
                errors="replace",
                stdin=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW_FLAG,
            )
        except subprocess.TimeoutExpired:
            self._remove_path(temp)
            raise ValueError(
                f"gifsicle 优化超时（超过 {GIFSICLE_TIMEOUT_S} 秒），"
                "请降低优化级别或减小 GIF"
            ) from None
        if proc.returncode != 0:
            self._remove_path(temp)
            detail = (proc.stderr or proc.stdout or "").strip()
            raise ValueError(
                f"gifsicle 优化失败（exit {proc.returncode}）：{detail[:300]}"
            )
        if not temp.is_file() or temp.stat().st_size == 0:
            self._remove_path(temp)
            raise ValueError("gifsicle 优化失败：未生成输出文件")
        try:
            os.replace(temp, path)
        except OSError:
            self._remove_path(temp)
            raise
        after = path.stat().st_size
        self._progress(1.0, "优化完成")
        return MediaManifest(MediaKind.ANIMATED_IMAGE, (str(path),)), before, after



    def _assemble_gif(
        self,
        artifact: SequenceArtifact,
        path: str | Path,
        *,
        delay: int,
        target_width: int,
        target_height: int,
        colors: int,
        dither_index: int,
        loop: int,
    ) -> Path:
        """GIF 组装公共流程：逐帧载入（含缩放）→ 共享调色板量化（≤256 色时跳过）
        → 重设帧延迟 → loop → 保存。

        按输入**原样合成**（见[关键 ADR-0077]）：不做帧优化/透明优化，
        帧间未变化区域全幅存储（旧版内容包围盒裁剪及其 1px 背景色边距
        机制已移除，优化交由后续「GIF 优化」节点/gifsicle 承担）。

        量化步骤（见[关键 ADR-0121]）：整条序列的跨帧颜色并集 ≤256 且未发生
        缩放时**跳过二次量化**——上游「颜色量化」节点已确定调色板/仿色
        （ADR-0077 语义），导出不再用 256-FS 重新仿色（IM Floyd-Steinberg
        误差扩散对相同帧也输出不同图案，会破坏「帧差静止保持」的逐帧冻结
        并重新引入帧间闪烁）；>256 色或缩放插值出新颜色的场景保留
        256-FS 量化安全网。
        """
        require_wand(self.imagemagick, "GIF 导出")
        from wand.image import Image as WandImage

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        total = len(artifact.frames)
        resized = False
        with WandImage() as gif:
            for index, frame_path in enumerate(artifact.frames):
                with WandImage(filename=frame_path) as frame:
                    if frame.width != target_width or frame.height != target_height:
                        frame.resize(target_width, target_height)
                        resized = True
                    frame.dispose = "background"
                    gif.sequence.append(frame)
                self._progress((index + 1) / total, "载入帧")

            # 说明：进度不再依赖 MagickSetImageProgressMonitor（与 wand 组合存在
            # 随机性原生崩溃，见 _format_animated_image 注释）；各阶段用显式
            # 进度上报，长操作（量化）期间为不确定进度。
            skip_quantize = not resized and _sequence_within_color_budget(artifact.frames, 256)
            if not skip_quantize:
                self._progress(None, "量化调色板")
                _wand_quantize_all(gif.wand, max(2, min(256, colors)), dither_index)
                self._progress(1.0, "量化调色板")

            for frame in gif.sequence:
                frame.delay = delay
            gif.loop = loop

            gif.save(filename=str(path))
            self._progress(1.0, "导出完成")
        return path

    # ------------------------------------------------------------------
    # 缓存管理
    # ------------------------------------------------------------------
