from __future__ import annotations

from pathlib import Path
from typing import Any

import av
from PIL import Image, ImageSequence

from .domain import MediaManifest, SequenceArtifact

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


def probe_gif(path: str | Path) -> dict[str, Any]:
    path = Path(path)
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
