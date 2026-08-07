from __future__ import annotations

from pathlib import Path
from typing import Any

import av
from PIL import Image, ImageSequence

from .domain import MediaKind, MediaManifest, SequenceArtifact

VIDEO_EXTENSIONS = {
    ".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".flv",
    ".wmv", ".ts", ".mts", ".m2ts", ".mpg", ".mpeg", ".3gp",
}


def format_bytes(size: int) -> str:
    value = float(max(0, size))
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{int(value)} B" if unit == "B" else f"{value:.2f} {unit}"
        value /= 1024
    return f"{value:.2f} TiB"


def _format_duration(seconds: float) -> str:
    seconds = max(0.0, seconds)
    if seconds >= 3600:
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        remainder = seconds % 60
        return f"{hours}:{minutes:02d}:{remainder:05.2f}"
    if seconds >= 60:
        minutes = int(seconds // 60)
        remainder = seconds % 60
        return f"{minutes}:{remainder:05.2f}"
    return f"{seconds:.2f} s"


def probe_video(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    info: dict[str, Any] = {"文件名": path.name, "文件大小": path.stat().st_size}
    try:
        with av.open(path) as container:
            duration = getattr(container, "duration", None)
            fps: float | None = None
            if container.streams.video:
                rate = container.streams.video[0].average_rate or container.streams.video[0].base_rate
                if rate is not None and float(rate) > 0:
                    fps = float(rate)
            info["总时长"] = _format_duration(duration / 1_000_000) if duration else "未知"
            info["帧率"] = f"{fps:g} fps" if fps else "未知"
    except Exception:
        pass
    return info


def _gif_parse(path: str | Path) -> dict[str, Any] | None:
    """轻量解析 GIF 文件结构，统计帧数与每帧延迟（不解码像素）。

    返回 ``{"width", "height", "frame_count", "durations_ms", "loop"}``；
    文件损坏/无法解析时返回 None（调用方回退 PIL 逐帧迭代）。

    大 GIF 的 PIL 迭代需要解码全部帧（帧数越多越慢），UI 会因此卡死；
    本解析只扫描块结构（GCE 延迟、图像描述符计数），耗时与像素无关。
    """
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    if len(data) < 13 or data[:6] not in (b"GIF87a", b"GIF89a"):
        return None
    width = data[6] + data[7] * 256
    height = data[8] + data[9] * 256
    pos = 6 + 7
    packed = data[10]  # 逻辑屏幕描述符第 4 字节（偏移 10），bit7=全局颜色表标志
    if packed & 0x80:  # 全局颜色表
        pos += 3 * (1 << ((packed & 0x07) + 1))
    size = len(data)
    frame_count = 0
    durations: list[int] = []
    pending_delay: int | None = None  # 最近一个 GCE 的延迟（毫秒），作用于下一个图像
    loop: int | None = None
    while pos < size:
        block = data[pos]
        if block == 0x3B:  # trailer
            break
        if block == 0x2C:  # 图像描述符 → 一帧
            frame_count += 1
            durations.append(pending_delay if pending_delay is not None else 0)
            pending_delay = None
            if pos + 10 > size:
                return None
            image_packed = data[pos + 9]
            pos += 10
            if image_packed & 0x80:  # 局部颜色表
                pos += 3 * (1 << ((image_packed & 0x07) + 1))
            if pos >= size:
                return None
            pos += 1  # LZW 最小码长
            while pos < size:
                sub_size = data[pos]
                pos += 1
                if sub_size == 0:
                    break
                pos += sub_size
            continue
        if block == 0x21:  # 扩展块
            pos += 1
            if pos >= size:
                return None
            label = data[pos]
            pos += 1
            if label == 0xF9:  # 图形控制扩展：size=4, packed, delay_lo, delay_hi, transparent, 0x00
                if pos + 6 > size:
                    return None
                sub_size = data[pos]
                if sub_size == 4:
                    pending_delay = (data[pos + 2] + data[pos + 3] * 256) * 10
                pos += sub_size + 2  # 数据 + 终结字节 0x00
                continue
            if label == 0xFF:  # 应用扩展（NETSCAPE2.0 循环次数）
                if pos < size:
                    sub_size = data[pos]
                    pos += 1
                    if (
                        sub_size == 11
                        and pos + sub_size <= size
                        and data[pos : pos + sub_size] == b"NETSCAPE2.0"
                    ):
                        pos += sub_size
                        if pos + 4 <= size and data[pos] == 0x03 and data[pos + 1] == 0x01:
                            loop = data[pos + 2] + data[pos + 3] * 256
                            pos += 4
                        while pos < size:
                            s = data[pos]
                            pos += 1
                            if s == 0:
                                break
                            pos += s
                        continue
                    pos -= 1  # 非 NETSCAPE：回退，按通用子块读取
            while pos < size:
                sub_size = data[pos]
                pos += 1
                if sub_size == 0:
                    break
                pos += sub_size
            continue
        return None  # 未知块：放弃解析
    if not frame_count:
        return None
    return {
        "width": width,
        "height": height,
        "frame_count": frame_count,
        "durations_ms": durations,
        "loop": loop,
    }


def probe_gif(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    parsed = _gif_parse(path)
    if parsed is not None:
        durations = parsed["durations_ms"]
        frame_count = parsed["frame_count"]
        constant = len(set(durations)) <= 1
        duration_text = f"{durations[0]} ms" if constant and durations else "多个值"
        return {
            "文件名": path.name,
            "文件大小": path.stat().st_size,
            "尺寸": f"{parsed['width']} × {parsed['height']}",
            "帧数": frame_count,
            "总时长": f"{sum(durations)} ms",
            "帧时间是否恒定": "是" if constant else "否",
            "帧时间": duration_text,
            "循环次数": parsed["loop"] if parsed["loop"] is not None else "未指定",
        }
    with Image.open(path) as image:
        durations = [int(frame.info.get("duration", image.info.get("duration", 0)) or 0) for frame in ImageSequence.Iterator(image)]
        frame_count = len(durations)
        constant = len(set(durations)) <= 1
        duration_text = (
            f"{durations[0]} ms" if constant and durations
            else "多个值"
        )
        return {
            "文件名": path.name,
            "文件大小": path.stat().st_size,
            "尺寸": f"{image.width} × {image.height}",
            "帧数": frame_count,
            "总时长": f"{sum(durations)} ms",
            "帧时间是否恒定": "是" if constant else "否",
            "帧时间": duration_text,
            "循环次数": image.info.get("loop", "未指定"),
        }


def video_duration_seconds(path: str | Path) -> float | None:
    """返回视频总时长（秒）；无法探测时返回 None。"""
    try:
        with av.open(Path(path)) as container:
            duration = getattr(container, "duration", None)
            if duration:
                return duration / 1_000_000
    except Exception:
        return None
    return None


def source_frame_count(manifest: MediaManifest) -> int | None:
    """返回源媒体的总帧数：序列=帧文件数，GIF=帧数，视频=流帧数或 时长×帧率；未知返回 None。"""
    if manifest.kind is MediaKind.STATIC_SEQUENCE:
        return len(manifest.sources)
    first = Path(manifest.sources[0])
    try:
        if manifest.kind is MediaKind.ANIMATED_IMAGE:
            parsed = _gif_parse(first)
            if parsed is not None:
                return parsed["frame_count"]
            with Image.open(first) as image:
                return sum(1 for _ in ImageSequence.Iterator(image))
        with av.open(str(first)) as container:
            stream = container.streams.video[0]
            if getattr(stream, "frames", None):
                return int(stream.frames)
            duration = getattr(container, "duration", None)
            rate = stream.average_rate or stream.base_rate
            if duration and rate and float(rate) > 0:
                return max(1, round(duration / 1_000_000 * float(rate)))
    except Exception:
        return None
    return None


def describe_output(output: Any) -> dict[str, Any]:
    if isinstance(output, MediaManifest):
        info: dict[str, Any] = {
            "媒体类型": output.kind.value,
            "源文件数": len(output.sources),
        }
        # 采样帧率只在清单中明确携带时才显示（默认不再必填）。
        if output.sample_fps is not None:
            info["采样帧率"] = f"{output.sample_fps:g} fps"
        first = Path(output.sources[0])
        if first.suffix.lower() == ".gif" and first.is_file():
            info.update(probe_gif(first))
        elif first.suffix.lower() in VIDEO_EXTENSIONS and first.is_file():
            info.update(probe_video(first))
        elif first.is_file():
            info.update({"文件名": first.name, "文件大小": first.stat().st_size})
        return info
    if isinstance(output, SequenceArtifact):
        return {
            "帧数": len(output.frames),
            "帧率": f"{output.fps:g} fps",
            "尺寸": f"{output.width} × {output.height}",
            "包含透明通道": "是" if output.has_alpha else "否",
        }
    if isinstance(output, Path) and output.is_file():
        if output.suffix.lower() == ".gif":
            return probe_gif(output)
        return {"文件名": output.name, "文件大小": output.stat().st_size}
    if isinstance(output, (tuple, list)) and output:
        files = [Path(item) for item in output if isinstance(item, (str, Path))]
        return {"输出文件数": len(files), "输出总大小": sum(path.stat().st_size for path in files if path.is_file())}
    return {}


def display_metadata(metadata: dict[str, Any]) -> str:
    lines = []
    for label, value in metadata.items():
        if label in {"文件大小", "输出总大小"} and isinstance(value, int):
            value = format_bytes(value)
        lines.append(f"{label}：{value}")
    return "\n".join(lines) if lines else "运行节点后将在此显示输出元数据。"
