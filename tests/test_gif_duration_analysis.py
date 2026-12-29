"""GIF 合成时长一致性 + gif优化分析 自有缓存副本/时长诊断元数据 测试。

覆盖：
- wand「GIF 合成」与 FFmpeg「GIF 合成(FFmpeg)」对同一条序列产出**逐帧一致**
  的帧延迟与总时长（累积舍入，含 30fps 漂移场景与 16fps 半值舍入场景）；
- gif优化分析：先把源 GIF 复制进本节点工作区（source.gif 自有缓存副本）再
  解码，结果帧全部位于本节点工作区，不引用上游节点文件；
- gif优化分析：时长诊断元数据——总时长/全局帧率/帧时间（均匀 30ms →
  实际 33.333 fps；漂移补偿 30/40ms 交替 → 实际 30 fps，直接暴露
  「合成帧速 ≠ 参数帧速」的漂移）。

背景：FFmpeg gif muxer 的帧延迟按**累积舍入**（delay_i = round((i+1)*100/fps)
- round(i*100/fps)，总时长精确等于 帧数×100/fps）；旧版 wand 统一
round(100/fps) 会让总时长漂移（30fps 时短 11%），两节点产出的 GIF 时长
不一致。修复后 wand 与 FFmpeg 逐帧一致（见 ADR-0121）。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest

from PIL import Image, ImageDraw

from gif_node_studio.core.domain import MediaKind, MediaManifest, SequenceArtifact
from gif_node_studio.media.backend import MediaBackend
from gif_node_studio.media.backend_export import export_gif
from gif_node_studio.media.ffmpeg_gif import encode_gif_frames
from gif_node_studio.media.imagemagick import configure_imagemagick
from gif_node_studio.media.media_info import _gif_parse

pytestmark = pytest.mark.decision("121")


def _make_frames(tmp_path, count: int = 60, size: int = 48) -> list[str]:
    out = tmp_path / "frames"
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(count):
        image = Image.new("RGBA", (size, size), (20, 20, 30, 255))
        ImageDraw.Draw(image).rectangle(
            [(index * 3) % size, 0, (index * 3) % size + 10, size],
            fill=(200, 60, 60, 255),
        )
        path = out / f"f_{index:03d}.png"
        image.save(path)
        paths.append(str(path))
    return paths


def _durations(path: Path) -> list[int]:
    parsed = _gif_parse(path)
    assert parsed is not None, f"无法解析 GIF：{path}"
    return parsed["durations_ms"]


@pytest.mark.slow
def test_export_gif_duration_matches_ffmpeg(tmp_path):
    """wand 与 FFmpeg 合成同一条序列：逐帧延迟与总时长完全一致（ADR-0121）。"""
    frames = _make_frames(tmp_path, count=60)
    artifact = SequenceArtifact(tuple(frames), 48, 48, True, str(tmp_path / "cache"))

    for fps in (30.0, 16.0):
        wand_path = tmp_path / f"wand_{int(fps)}.gif"
        ffmpeg_path = tmp_path / f"ffmpeg_{int(fps)}.gif"
        export_gif(configure_imagemagick(), None, artifact, wand_path, fps=fps)
        encode_gif_frames(frames, ffmpeg_path, fps=fps, max_colors=256, diff_mode=False)

        wand_durations = _durations(wand_path)
        ffmpeg_durations = _durations(ffmpeg_path)
        # 逐帧一致（含半值舍入场景：16fps 时 (i+1)*100/fps 会命中 x.5）……
        assert wand_durations == ffmpeg_durations, (
            f"fps={fps} 帧延迟不一致：\nwand={wand_durations[:10]}\nffmpeg={ffmpeg_durations[:10]}"
        )
        # ……且总时长精确等于 帧数×1000/fps 毫秒（30fps：60 帧 = 2000ms，旧版 wand 会短 11%）。
        expected = round(60 * 1000.0 / fps)
        assert sum(wand_durations) == expected, (
            f"fps={fps} 总时长 {sum(wand_durations)}ms ≠ 期望 {expected}ms"
        )
        assert len(set(wand_durations)) > 1, (
            f"fps={fps} 帧延迟应非恒定（漂移补偿），实得 {set(wand_durations)}"
        )


def test_analysis_gif_frames_uses_own_cache_copy(tmp_path):
    """gif优化分析：源 GIF 复制进本节点工作区再解码，结果不引用上游文件。"""
    frames = _make_frames(tmp_path, count=5)
    artifact = SequenceArtifact(tuple(frames), 48, 48, True, str(tmp_path / "cache"))
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    source_gif = upstream / "preview.gif"
    export_gif(configure_imagemagick(), None, artifact, source_gif, fps=30.0)
    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(source_gif),))

    ana_ws = tmp_path / "ana_ws"
    backend = MediaBackend(ana_ws)
    path, frames_out, _meta = backend.analysis_gif_frames(manifest, mode="stored")

    # 分析节点工作区持有源 GIF 的副本（source.gif）……
    copies = list(ana_ws.rglob("source.gif"))
    assert len(copies) == 1
    assert copies[0].read_bytes() == source_gif.read_bytes()
    # ……解码结果帧全部位于本节点工作区（不引用上游 preview.gif）。
    assert all(str(frame).startswith(str(ana_ws)) for frame in frames_out)
    assert str(path).startswith(str(ana_ws))
    assert source_gif.is_file()  # 上游文件保持不动


@pytest.mark.slow
def test_analysis_gif_frames_metadata_duration_diagnosis(tmp_path):
    """时长诊断元数据：总时长/全局帧率/帧时间暴露「实际帧速 ≠ 参数帧速」。"""
    frames = _make_frames(tmp_path, count=30)
    artifact = SequenceArtifact(tuple(frames), 48, 48, True, str(tmp_path / "cache"))

    # 1) 漂移补偿（wand 新行为）：30fps → 30/40ms 交替，实际 30 fps。
    drift_gif = tmp_path / "drift.gif"
    export_gif(configure_imagemagick(), None, artifact, drift_gif, fps=30.0)
    _, _f, drift_meta = MediaBackend(tmp_path / "ana1").analysis_gif_frames(
        MediaManifest(MediaKind.ANIMATED_IMAGE, (str(drift_gif),)), mode="stored"
    )
    assert drift_meta["总时长"] == "1000 ms"
    assert drift_meta["全局帧率"] == "30 fps"
    assert drift_meta["帧时间"] == "30 ms、40 ms"

    # 2) 均匀 30ms（老式/第三方 GIF）：实际 33.333 fps，总时长短 11%。
    imgs = [Image.open(frame).convert("RGBA") for frame in frames]
    uniform_gif = tmp_path / "uniform.gif"
    imgs[0].save(
        uniform_gif, save_all=True, append_images=imgs[1:], duration=30, loop=0
    )
    _, _f2, uniform_meta = MediaBackend(tmp_path / "ana2").analysis_gif_frames(
        MediaManifest(MediaKind.ANIMATED_IMAGE, (str(uniform_gif),)), mode="stored"
    )
    assert uniform_meta["总时长"] == "900 ms"
    assert uniform_meta["全局帧率"] == "33.333 fps"
    assert uniform_meta["帧时间"] == "30 ms"
