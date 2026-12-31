"""外部文件拖放 → 输入节点路径参数的识别规则（ADR-0205）。纯函数，无 Qt。

从资源管理器拖入媒体文件到「视频输入 / 静态图片序列输入 / GIF 输入 / ICO 输入」
节点的标题栏（画布视图层）或节点面板任意位置（面板层）时，按**目标节点类型**
校验扩展名并给出要写入 ``path`` 参数的值：

- 不自动改节点类型（拖到不匹配的输入节点 → 返回拒绝原因，由调用方状态栏提示）；
- 图片序列输入允许多张图片：取按目录/文件名排序的第一张作为「序列首图」
  （节点自身按首图自动发现同目录编号序列）；
- 文件夹不支持（输入节点的 path 都是文件路径），返回拒绝原因；
- 拒绝原因用中文可读文本，直接显示在状态栏。
"""

from __future__ import annotations

from pathlib import Path

VIDEO_EXTS = frozenset({".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".wmv", ".flv"})
IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"})
GIF_EXTS = frozenset({".gif"})
ICO_EXTS = frozenset({".ico"})

#: 接受文件拖放的输入节点 kind → (参数名, 允许扩展名, 是否允许多文件, 中文标签)。
INPUT_DROP_TARGETS: dict[str, tuple[str, frozenset[str], bool, str]] = {
    "video_input": ("path", VIDEO_EXTS, False, "视频输入"),
    "image_sequence_input": ("path", IMAGE_EXTS, True, "静态图片序列输入"),
    "gif_input": ("path", GIF_EXTS, False, "GIF 输入"),
    "ico_input": ("path", ICO_EXTS, False, "ICO 输入"),
}


#: 方案 JSON（NodeGraphQt 会话文件）——拖到画布 = 「读取方案」，不是输入节点路径。
SOLUTION_EXTS = frozenset({".json"})


def is_file_drop_target(kind: str) -> bool:
    """该节点 kind 是否接受外部媒体文件拖放。"""
    return kind in INPUT_DROP_TARGETS


def resolve_solution_drop(paths: list[str]) -> tuple[str | None, str | None]:
    """拖入的本地文件是否是「方案 JSON」→ ``(方案路径, 拒绝原因)``。

    纯媒体文件返回 ``(None, None)`` = 不是方案拖放（交给输入节点路径逻辑）。
    命中 = 恰好一个 ``*.json`` 且没有混入其它文件；否则给中文拒绝原因。
    """
    if not paths:
        return None, None
    jsons = [raw for raw in paths if Path(raw).suffix.lower() in SOLUTION_EXTS]
    if not jsons:
        return None, None
    others = [raw for raw in paths if Path(raw).suffix.lower() not in SOLUTION_EXTS]
    if others:
        return None, f"拖入方案 JSON 时不能同时包含其它文件（{Path(others[0]).name}）"
    if len(jsons) > 1:
        return None, f"一次只能拖入 1 个方案 JSON（收到 {len(jsons)} 个）"
    return str(Path(jsons[0])), None


def param_name_for(kind: str) -> str:
    """该输入节点存放路径的参数名（表里都是「path」）。"""
    return INPUT_DROP_TARGETS[kind][0]


def resolve_dropped_path(kind: str, paths: list[str]) -> tuple[str | None, str | None]:
    """按目标节点类型校验拖入文件并给出要写入 path 的值。

    Returns:
        ``(path 值, 拒绝原因)``；成功时原因为 None，失败时 path 为 None。
    """
    spec = INPUT_DROP_TARGETS.get(kind)
    if spec is None:
        return None, "该节点不接受文件拖入"
    _param_name, extensions, multi, label = spec
    if not paths:
        return None, "没有可用的本地文件"
    for raw in paths:
        if Path(raw).is_dir():
            return None, f"不支持拖入文件夹（请拖入文件）：{Path(raw).name}"
    wrong = [raw for raw in paths if Path(raw).suffix.lower() not in extensions]
    if wrong:
        exts_text = "、".join(sorted(extensions))
        return None, f"「{label}」只接受 {exts_text} 文件（收到 {Path(wrong[0]).name}）"
    if not multi and len(paths) > 1:
        return None, f"「{label}」只接受 1 个文件（收到 {len(paths)} 个）"
    if multi:
        chosen = sorted(
            paths,
            key=lambda p: (str(Path(p).parent).lower(), Path(p).stem.lower(), Path(p).suffix.lower()),
        )[0]
    else:
        chosen = paths[0]
    # 归一化路径分隔符（toLocalFile() 在 Windows 给正斜杠，与手填路径统一为原生分隔符）
    return str(Path(chosen)), None
