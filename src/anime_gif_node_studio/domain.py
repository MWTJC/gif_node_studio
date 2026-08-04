from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Any


class MediaKind(str, Enum):
    VIDEO = "video"
    STATIC_SEQUENCE = "static_sequence"
    ANIMATED_IMAGE = "animated_image"


@dataclass(frozen=True)
class CropSpec:
    left: float = 0.0
    top: float = 0.0
    right: float = 1.0
    bottom: float = 1.0

    def __post_init__(self) -> None:
        if not (0 <= self.left < self.right <= 1 and 0 <= self.top < self.bottom <= 1):
            raise ValueError("crop bounds must be normalized and increasing")


@dataclass(frozen=True)
class MediaManifest:
    kind: MediaKind
    sources: tuple[str, ...]
    start: float | int | None = None
    end: float | int | None = None
    sample_fps: float = 12.0
    crop: CropSpec = CropSpec()
    scale_percent: int = 100
    range_mode: str = "time"

    def __post_init__(self) -> None:
        if not self.sources:
            raise ValueError("at least one source is required")
        if self.sample_fps <= 0:
            raise ValueError("sample_fps must be positive")
        if not 1 <= self.scale_percent <= 100:
            raise ValueError("scale_percent must be between 1 and 100")
        if self.start is not None and self.end is not None and self.end <= self.start:
            raise ValueError("end must be greater than start")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["kind"] = self.kind.value
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MediaManifest":
        values = dict(data)
        values["kind"] = MediaKind(values["kind"])
        values["sources"] = tuple(values["sources"])
        values["crop"] = CropSpec(**values.get("crop", {}))
        return cls(**values)


@dataclass(frozen=True)
class SequenceArtifact:
    frames: tuple[str, ...]
    fps: float
    width: int
    height: int
    has_alpha: bool
    cache_dir: str

    def validate_files(self) -> None:
        for frame in self.frames:
            if not Path(frame).is_file():
                raise FileNotFoundError(frame)
