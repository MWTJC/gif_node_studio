"""MediaBackend 区段 3：序列结构处理（纯函数模块，ADR-0120 拆出）。

与 ADR-0082 同名 mixin 无继承关系；无实例状态，依赖显式注入。"""

from __future__ import annotations

from ..core.domain import CropSpec
from ..core.domain import SequenceArtifact
from ..core.options import BLEND_MODE
from ..core.options import EDGE_SMOOTH_ALGORITHM
from ..core.options import HALFTONE_ANGLE
from ..core.options import HALFTONE_SHAPE
from ..core.options import MEDIAN_FILTER_ALGORITHM
from ..core.options import MEDIAN_SIZE
from ..core.options import MORPH_MODE
from ..core.options import MORPH_SHAPE
from ..core.options import PAN_DIRECTION
from ..core.options import PAN_INTERPOLATION
from ..core.options import PIXEL_UPSCALE_FACTOR
from ..core.options import PIXEL_UPSCALE_FILTER
from ..core.options import RESAMPLE
from ..core.options import SCALE_STRATEGY
from ..core.options import SPEED_CURVE
from .image_utils import PNG_CACHE_COMPRESS_LEVEL
from .image_utils import PNG_EXPORT_WORKERS
from .image_utils import _sample_source_indices
from .image_utils import _save_wand_png
from .imagemagick import require_wand
from PIL import Image
from PIL import ImageColor
from collections.abc import Callable
from concurrent.futures import Future
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path
from uuid import uuid4
import math
import numpy as np
import shutil
import threading
ProgressReporter = Callable[[float | None, str], None]
from .backend_format import _drain_save_futures
from .backend_format import _parallel_pil_export
from .backend_format import _parallel_pil_save_bounded


def align_length(workspace, progress, a: SequenceArtifact, b: SequenceArtifact, method: str='loop'):
    """序列长度统一（序列A/序列B → 序列B）：按 A 的长度统一 B 的帧数。

    - 目标长度 = len(A)；
    - ``method``：B 短于 A 时的延长方式——
      - ``"loop"``（循环复制）：把 B 的帧**循环复制**延长到 A 的长度
        （周期重复，如 B=[f0,f1,f2]、A 长 5 → [f0,f1,f2,f0,f1]）——
        用户实测需求，不再报错；
      - ``"sample"``（均匀采样）：重复帧**均匀分布**到整个序列
        （整数倍时每帧均等复制，如 B=[f0,f1,f2,f3]、A 长 8 →
        [f0,f0,f1,f1,f2,f2,f3,f3]；非整数倍时均匀插入，如 A 长 6 →
        [f0,f1,f1,f2,f3,f3]）；
    - B 长于/等于 A：两种方式均保留前 len(A) 帧（对齐 0 帧截取）；
    - 分辨率不变（输出尺寸 = B 的尺寸）。供通道合并前对齐各通道长度使用。
    """
    if not a.frames:
        raise ValueError("序列A为空，无法统一长度")
    if not b.frames:
        raise ValueError("序列B为空，无法统一长度")
    target = len(a.frames)
    total = len(b.frames)
    if method == "loop":
        # 循环延长：短于 A 时重复帧；长于 A 时取前 target 帧。
        selected = [b.frames[index % total] for index in range(target)]
    elif method == "sample":
        selected = [b.frames[index] for index in _sample_source_indices(total, target)]
    else:
        raise ValueError(f"未知的序列长度统一方式：{method!r}（可选：loop/sample）")
    output = _job_dir(workspace, "len_align")
    paths: list[str] = []
    for index, source in enumerate(selected):
        target_path = output / f"frame_{index:06d}.png"
        shutil.copy2(source, target_path)
        paths.append(str(target_path))
        _progress(progress, (index + 1) / target, "序列长度统一")
    return SequenceArtifact(tuple(paths), b.width, b.height, b.has_alpha, str(output))

def align_resolution(workspace, progress, a: SequenceArtifact, b: SequenceArtifact, *, resample: str='lanczos', strategy: str='fit'):
    """分辨率统一（序列A/序列B → 序列B）：以 A 分辨率为基准，把 B 缩放到 A 的尺寸。

    缩放算法/策略与「序列相加」完全一致（``options.RESAMPLE`` /
    ``options.SCALE_STRATEGY``，语义见 ``concat_sequences``）：stretch 拉伸
    铺满 / fill 填充（cover，居中裁剪）/ fit 适合（contain，未填满区域
    全透明黑）。B 的帧数不变，输出分辨率 = A 的分辨率。供通道合并前
    对齐各通道分辨率使用。
    """
    if strategy not in SCALE_STRATEGY.key_set:
        raise ValueError(f"未知缩放策略：{strategy}")
    if resample not in RESAMPLE.key_set:
        raise ValueError(f"未知缩放算法：{resample}")
    if not a.frames:
        raise ValueError("序列A为空，无法统一分辨率")
    if not b.frames:
        raise ValueError("序列B为空，无法统一分辨率")
    output = _job_dir(workspace, "res_align")
    target_w, target_h = a.width, a.height
    resampler = RESAMPLE.value_for_key(resample)

    def process(index: int) -> Image.Image:
        with Image.open(b.frames[index]) as image:
            rgba = image.convert("RGBA")
        return _scale_to_canvas(rgba, target_w, target_h, strategy, resampler)

    # 逐帧缩放互不依赖：并行处理+保存（实测 24 帧 1080p：0.88s → 0.38s，2.3×，
    # 日志真实工作流 3.7–4.0s 场景同构）。
    paths = _parallel_pil_export(progress, len(b.frames), output, "分辨率统一", process)
    return SequenceArtifact(paths, target_w, target_h, True, str(output))

def blank_sequence(workspace, progress, width: int, height: int, frames: int, color: str):
    """空白序列（无输入 → 序列）：生成纯白不透明 RGBA 序列。

    ``width``/``height`` 分辨率与 ``frames`` 帧数均为正整数；每帧
    rgba(255,255,255,255) 纯白不透明。供「序列相加」「分辨率统一」等
    多输入节点作对齐基准/背景（如配合最近邻缩放实现像素画风倍数放大）。
    """
    width, height, frames = int(width), int(height), int(frames)
    if width <= 0 or height <= 0:
        raise ValueError(f"空白序列分辨率必须为正整数（当前 {width}×{height}）")
    if frames <= 0:
        raise ValueError(f"空白序列帧数必须为正整数（当前 {frames}）")
    output = _job_dir(workspace, "blank")

    def process(index: int) -> Image.Image:
        return Image.new("RGB", (width, height), color)

    paths = _parallel_pil_export(progress, frames, output, "生成空白序列", process)
    return SequenceArtifact(paths, width, height, False, str(output))

def concat_sequences(workspace, progress, a: SequenceArtifact, b: SequenceArtifact, *, resample: str='lanczos', strategy: str='fit'):
    """序列相加（序列 → 序列）：以 A 序列分辨率为基准，缩放 B 后追加到 A 末尾。

    - ``resample``（缩放算法，机器键）：nearest / bilinear / bicubic / lanczos
      （选项唯一源头 ``options.RESAMPLE``，此处经 ``RESAMPLE.value_for_key``
      取 PIL ``Image.resize`` 的重采样算法）；
    - ``strategy``（缩放策略，机器键）：
      * ``stretch``（拉伸）：不保纵横比，直接铺满 A 画布；
      * ``fill``（填充）：保纵横比放大到**铺满**画布（cover），溢出部分
        居中裁剪——保证画面填满；
      * ``fit``（适合）：保纵横比缩小到**完整容纳**（contain），居中贴在
        透明画布上，未填满区域为全透明黑 rgba(0,0,0,0)——保证画面无裁剪；
      * ``none``（不缩放）：保持 B 帧原尺寸——单轴超出 A 画布时该轴居中
        裁剪到画布大小，未超出轴保持原尺寸居中摆放，未覆盖区域透明。

    A 的帧原样复制（已处于目标分辨率，像素不变）；B 的每帧按策略缩放后
    追加。**快路径**：B 分辨率与 A 相同时（``B.width == A.width`` 且
    ``B.height == A.height``）各策略的缩放/合成均为恒等变换，直接复制
    文件不重新编码（与 A 帧同路径），提高效率。输出分辨率 = A 的分辨率，
    ``has_alpha`` 恒为 True（适合策略会产生透明边缘，B 自身也可能带透明）。
    """
    if strategy not in SCALE_STRATEGY.key_set:
        raise ValueError(f"未知缩放策略：{strategy}")
    if resample not in RESAMPLE.key_set:
        raise ValueError(f"未知缩放算法：{resample}")
    if not a.frames:
        raise ValueError("序列A为空，无法相加")
    if not b.frames:
        raise ValueError("序列B为空，无法相加")
    output = _job_dir(workspace, "concat")
    target_w, target_h = a.width, a.height
    paths: list[str] = []
    # 1) A 序列帧原样复制（分辨率基准，像素不变）。
    for index, source in enumerate(a.frames):
        target = output / f"frame_{index:06d}.png"
        shutil.copy2(source, target)
        paths.append(str(target))
    # 2) B 序列帧追加。分辨率与 A 相同时直接复制（缩放 = 恒等变换，各策略
    #    输出像素一致），跳过打开/转换/缩放/合成；否则按策略并行缩放。
    same_size = b.width == target_w and b.height == target_h
    if same_size:
        for index, source in enumerate(b.frames):
            target = output / f"frame_{len(a.frames) + index:06d}.png"
            shutil.copy2(source, target)
            paths.append(str(target))
            _progress(progress, (index + 1) / len(b.frames), "序列相加")
    else:
        resampler = RESAMPLE.value_for_key(resample)

        def job(index: int) -> str:
            with Image.open(b.frames[index]) as image:
                rgba = image.convert("RGBA")
            scaled = _scale_to_canvas(rgba, target_w, target_h, strategy, resampler)
            target = output / f"frame_{len(a.frames) + index:06d}.png"
            scaled.save(target, "PNG", compress_level=PNG_CACHE_COMPRESS_LEVEL)
            return str(target)

        # 逐帧缩放互不依赖：并行处理+保存（pool.map 保持帧序）。
        with ThreadPoolExecutor(max_workers=PNG_EXPORT_WORKERS) as pool:
            for index, target in enumerate(pool.map(job, range(len(b.frames)))):
                paths.append(target)
                _progress(progress, (index + 1) / len(b.frames), "序列相加")
    return SequenceArtifact(tuple(paths), target_w, target_h, True, str(output))

def crop_sequence(workspace, progress, artifact: SequenceArtifact, crop: CropSpec):
    """画面裁剪（序列 → 序列）：按归一化裁剪规格裁剪每一帧。

    与旧「清单级裁剪」（``manifest.crop``，仅能在格式化解码前生效）不同，
    本方法直接裁剪已格式化的图片序列，节点可放在处理链任意位置。裁剪框
    与 overlay 交互预览的换算一致（``CropOverlayWidget.crop_rect`` 同款
    取整与最小 1px 防呆），保证「预览框所见 = 产物」；Alpha 通道原样
    保留（裁剪不引入透明）。
    """
    if not artifact.frames:
        raise ValueError("输入序列为空，无法裁剪")
    width, height = artifact.width, artifact.height
    left = max(0, min(width, round(crop.left * width)))
    top = max(0, min(height, round(crop.top * height)))
    right = max(0, min(width, round(crop.right * width)))
    bottom = max(0, min(height, round(crop.bottom * height)))
    if right <= left:
        right = min(width, left + 1)
    if bottom <= top:
        bottom = min(height, top + 1)
    box = (left, top, right, bottom)
    output = _job_dir(workspace, "crop")

    def process(index: int) -> Image.Image:
        with Image.open(artifact.frames[index]) as image:
            return image.convert("RGBA").crop(box)

    paths = _parallel_pil_export(progress, len(artifact.frames), output, "画面裁剪", process)
    return SequenceArtifact(
        paths,
        max(1, right - left),
        max(1, bottom - top),
        artifact.has_alpha,
        str(output),
    )

def edge_smooth_sequence(workspace, imagemagick, progress, artifact: SequenceArtifact, *, radius: int=2, algorithm: str='kuwahara'):
    """保边平滑（序列 → 序列）：去噪的同时不糊边（源侧振铃白边/软边清理，ADR-0136）。

    面向「录屏转出的 GIF」：源里带振铃白边（色块交界处的过冲亮线）与编码
    软边时，先做一次保边平滑再量化，比直接在颜色域调参有效得多（实证见
    [源侧伪影调查](../docs/research/gif-source-artifacts-and-node-candidates.md)）。

    - ``algorithm``（机器键，选项唯一源头 ``options.EDGE_SMOOTH_ALGORITHM``）：
      - ``kuwahara``（默认）：IM ``-kuwahara``——调查里**唯一「去噪 + 边缘
        变锐」双赢**的算子（722×720 × 39 帧：过冲 6.38 → 1.10 级、有过冲
        边缘 50.3% → 8.3%、边缘过渡 3.0 → 2.0 px、平坦区噪声 1.22 → 0.02，
        约 9.4 s）；
      - ``bilateral``：IM ``-bilateral-blur``（邻域宽高 = ``radius``，颜色
        距离影响强度/坐标距离权重由 IM 按邻域派生）。⚠️ 本类素材实测去噪
        极弱（过冲 6.38 → 6.30）且**成倍增加唯一色数**（第 0 帧 254 → 3505
        色 @radius 2），对下游 GIF 调色板不友好——作为备选保留，不是首选；
    - ``radius``（1–6，默认 2）：滤波窗口半径，越大清理越强（kuwahara 3 会
      把过冲回升到 2.24 级，实测最佳档是 2）。

    Alpha 通道**逐像素原样保留**（见 ``_wand_alpha_safe_filter``）；帧数、
    尺寸不变。
    """
    radius = int(radius)
    if radius < 1:
        raise ValueError(f"保边平滑：半径必须 ≥ 1（当前 {radius}）")
    if algorithm not in EDGE_SMOOTH_ALGORITHM.key_set:
        raise ValueError(
            f"保边平滑：未知算法 {algorithm!r}（可选：{sorted(EDGE_SMOOTH_ALGORITHM.key_set)}）"
        )
    if algorithm == "kuwahara":
        return _wand_alpha_safe_filter(
            workspace, imagemagick, progress, artifact,
            prefix="edge_smooth", operation="保边平滑",
            apply_frame=lambda frame: frame.kuwahara(radius),
        )
    return _wand_alpha_safe_filter(
        workspace, imagemagick, progress, artifact,
        prefix="edge_smooth", operation="保边平滑",
        apply_frame=lambda frame: frame.bilateral_blur(radius, radius),
    )

def median_filter_sequence(workspace, imagemagick, progress, artifact: SequenceArtifact, *, size: int=3, algorithm: str='median'):
    """中值去斑（序列 → 序列）：用邻域中值替换像素，抹掉孤立杂点/抖动斑点（ADR-0137）。

    - ``algorithm``（``options.MEDIAN_FILTER_ALGORITHM``）：
      - ``median``（默认）：IM ``-statistic median WxH``，窗口由 ``size`` 决定
        ——候选算子里较稳的一档（实测 3×3：过冲 6.38 → 1.34 级、有过冲边缘
        50.3% → 18.7%、平坦区噪声 1.22 → 0.44；5×5：1.73 / 8.8% / 0.13）；
      - ``despeckle``：IM ``-despeckle``（自适应斑点判定，**不取窗口**）——
        过冲压得更狠（6.38 → 0.58）但平坦区噪声回升（1.22 → 0.37）；
    - ``size``（3/5/7，默认 3）：中值窗口边长，仅 ``median`` 生效；必须为奇数
      （节点侧已收成 3×3 / 5×5 / 7×7 下拉，非法偶数从源头不可达）。

    窗口越大越干净，但细线/小字会被一起抹平——「尽量保细节」优先选 3×3 或
    换「保边平滑」。Alpha 原样保留；帧数、尺寸不变。
    """
    size = int(size)
    allowed_sizes = tuple(option.value for option in MEDIAN_SIZE.options)
    if size not in allowed_sizes:
        allowed_text = "、".join(str(value) for value in allowed_sizes)
        raise ValueError(f"中值去斑：窗口大小必须是 {allowed_text}（当前 {size}）")
    if algorithm not in MEDIAN_FILTER_ALGORITHM.key_set:
        raise ValueError(
            f"中值去斑：未知算法 {algorithm!r}（可选：{sorted(MEDIAN_FILTER_ALGORITHM.key_set)}）"
        )
    if algorithm == "despeckle":
        return _wand_alpha_safe_filter(
            workspace, imagemagick, progress, artifact,
            prefix="median_filter", operation="中值去斑",
            apply_frame=lambda frame: frame.despeckle(),
        )
    return _wand_alpha_safe_filter(
        workspace, imagemagick, progress, artifact,
        prefix="median_filter", operation="中值去斑",
        apply_frame=lambda frame: frame.statistic("median", size, size),
    )

def morphology_sequence(workspace, imagemagick, progress, artifact: SequenceArtifact, *, mode: str='lulu', radius: int=1, shape: str='diamond'):
    """形态学运算（序列 → 序列）：按结构元对亮/暗细节做形态学运算（ADR-0138、ADR-0179）。

    ⚠️ **方向必须选对**——这是本节点最容易用错的一处（下表为同源序列实测，
    基线振铃过冲 6.38 级、平坦区噪声 1.22，ADR-0138）：

    - ``open``（先腐蚀后膨胀）：**去亮边（白边）最有效**——过冲 → ≈0 级；
    - ``close``（先膨胀后腐蚀）：**反向加重白边**——过冲 → 8.93 级（close 把
      亮侧过冲像素膨胀成块，GIF 上表现为白边更脏）；
    - ``lulu``（先开后闭，默认）：两者串联——过冲 → 1.72 级且平坦区噪声最低
      （1.22 → 0.02），最均衡的一档。

    - ``mode``（机器键，``options.MORPH_MODE``）：
      ``open`` / ``close`` / ``lulu``（ADR-0138）；
      新增 ``erode`` / ``dilate``（腐蚀 / 膨胀）、``close_open``（先闭后开，与 lulu 对偶）、
      ``gradient``（形态学梯度，IM ``edge`` = 膨胀 − 腐蚀）、``tophat``（白顶帽，
      原图 − 开）、``blackhat``（黑顶帽，IM ``bottom_hat`` = 闭 − 原图）——后三项是
      **提取类**：输出黑底蒙版，不是清理画面（ADR-0179）；
    - ``radius``（1–3，默认 1）：结构元（核）半径——IM `-morphology <method> <Kernel>:<radius>`
      （iterations=1）；越大作用越强、细节损失越多。半径写进核名而不是靠 iterations：
      三种核形状的半径语义因此一致（Octagon 不带半径时 IM 默认半径是 2）；
      对 Diamond 与旧公式（Diamond + iterations=radius）逐像素等价（实测 0 差）。
    - ``shape``（机器键，``options.MORPH_SHAPE``）：结构元形状
      ``diamond``（默认，旧行为）/ ``square`` / ``octagon`` → IM 核名
      ``Diamond`` / ``Square`` / ``Octagon``（Octagon 半径 1 与 Diamond 同形，IM 文档）。

    wand 的 morphology method **必须小写**（"Open"/"Close" 会抛
    ``ValueError: tuple.index(x): x not in tuple``，实测）；核名大写走 IM 自带解析
    （wand 的 ``KERNEL_INFO_TYPES`` 全小写，"Diamond" 不在其中，由 AcquireKernelInfo 解析，
    ADR-0138 起一直如此）。

    Alpha 原样保留（``_wand_alpha_safe_filter``）；帧数、尺寸不变。
    """
    radius = int(radius)
    if radius < 1:
        raise ValueError(f"形态学运算：半径必须 ≥ 1（当前 {radius}）")
    if mode not in MORPH_MODE.key_set:
        raise ValueError(f"形态学运算：未知算法 {mode!r}（可选：{sorted(MORPH_MODE.key_set)}）")
    if shape not in MORPH_SHAPE.key_set:
        raise ValueError(f"形态学运算：未知结构元形状 {shape!r}（可选：{sorted(MORPH_SHAPE.key_set)}）")
    # 核半径写进核名（``<Kernel>:<radius>``）+ iterations=1：半径语义对三种形状
    # 一致（Octagon 不写半径时 IM 默认半径是 2，会与 Diamond/Square 的 1 错位）；
    # 对 Diamond 与旧公式（Diamond + iterations=radius）逐像素等价（实测 radius 2/3 ×
    # open/close/lulu/erode/dilate 全 0 差），旧存档结果零变化。
    kernel = f"{MORPH_SHAPE.value_for_key(shape)}:{radius}"

    def open_then_close(frame) -> None:
        frame.morphology(method="open", kernel=kernel, iterations=1)
        frame.morphology(method="close", kernel=kernel, iterations=1)

    def close_then_open(frame) -> None:
        frame.morphology(method="close", kernel=kernel, iterations=1)
        frame.morphology(method="open", kernel=kernel, iterations=1)

    # wand 的 morphology method **必须小写**（"Open"/"Close" 会抛
    # ValueError: tuple.index(x): x not in tuple，实测）。
    appliers: dict[str, Callable[[object], None]] = {
        "open": lambda frame: frame.morphology(method="open", kernel=kernel, iterations=1),
        "close": lambda frame: frame.morphology(method="close", kernel=kernel, iterations=1),
        "lulu": open_then_close,
        "erode": lambda frame: frame.morphology(method="erode", kernel=kernel, iterations=1),
        "dilate": lambda frame: frame.morphology(method="dilate", kernel=kernel, iterations=1),
        "close_open": close_then_open,
        "gradient": lambda frame: frame.morphology(method="edge", kernel=kernel, iterations=1),
        "tophat": lambda frame: frame.morphology(method="tophat", kernel=kernel, iterations=1),
        "blackhat": lambda frame: frame.morphology(method="bottom_hat", kernel=kernel, iterations=1),
    }
    return _wand_alpha_safe_filter(
        workspace, imagemagick, progress, artifact,
        prefix="morph_clean", operation="形态学运算",
        apply_frame=appliers[mode],
    )

def freeze_sequence(workspace, progress, artifact: SequenceArtifact, *, end: str='first', count: int=1):
    """帧冻结（序列 → 序列）：把首帧/末帧的静态内容定格延长若干帧。

    - ``end``（机器键）：``first`` = 在序列**开头**插入 ``count`` 份首帧
      副本（首帧定格在开头）；``last`` = 在序列**末尾**追加 ``count`` 份
      末帧副本（末帧定格在结尾）；
    - ``count``（0 起）：插入/追加的静态帧数；0 = 原样输出（不冻结）；
    - 冻结帧为边界帧的**逐像素副本**（``shutil.copy2`` 直接复制文件，
      不重新编码、不做插值/过渡），输出总帧数 = ``len(frames) + count``。
    """
    if end not in ("first", "last"):
        raise ValueError(f"未知冻结位置 {end!r}（可选：first/last）")
    count = int(count)
    if count < 0:
        raise ValueError(f"冻结延长帧数不能为负数（当前 {count}）")
    if not artifact.frames:
        raise ValueError("输入序列为空，无法帧冻结")
    boundary = artifact.frames[0] if end == "first" else artifact.frames[-1]
    if end == "first":
        order = [boundary] * count + list(artifact.frames)
    else:
        order = list(artifact.frames) + [boundary] * count
    output = _job_dir(workspace, "freeze")
    paths: list[str] = []
    total = len(order)
    for index, source in enumerate(order):
        target = output / f"frame_{index:06d}.png"
        shutil.copy2(source, target)
        paths.append(str(target))
        _progress(progress, (index + 1) / total, "帧冻结")
    return SequenceArtifact(
        tuple(paths), artifact.width, artifact.height, artifact.has_alpha, str(output),
    )

def gradient_sequence(workspace, progress, width: int, height: int, frames: int, start_color: str, end_color: str, angle: float=0.0):
    """渐变序列（无输入 → 序列）：生成线性渐变的不透明 RGB 序列。

    ``width``/``height`` 分辨率与 ``frames`` 帧数均为正整数；``angle`` 为渐变
    方向（度），0° 从左到右、逆时针为正（90° 自下而上）。每帧内容相同，可作
    「序列相加」「分辨率统一」等多输入节点的对齐基准/背景或渐变蒙版素材。
    """
    width, height, frames = int(width), int(height), int(frames)
    if width <= 0 or height <= 0:
        raise ValueError(f"渐变序列分辨率必须为正整数（当前 {width}×{height}）")
    if frames <= 0:
        raise ValueError(f"渐变序列帧数必须为正整数（当前 {frames}）")

    c0 = np.asarray(ImageColor.getrgb(start_color)[:3], dtype=np.float32)
    c1 = np.asarray(ImageColor.getrgb(end_color)[:3], dtype=np.float32)

    # 屏幕坐标 y 轴向下，取负号让正角度表现为逆时针（数学习惯）。
    rad = math.radians(float(angle))
    dx, dy = math.cos(rad), -math.sin(rad)
    xs = np.arange(width, dtype=np.float32) - (width - 1) / 2.0
    ys = np.arange(height, dtype=np.float32) - (height - 1) / 2.0
    proj = xs[None, :] * dx + ys[:, None] * dy

    span = float(proj.max() - proj.min())
    if span <= 1e-6:  # 1×1 之类的退化尺寸
        ratio = np.zeros((height, width), dtype=np.float32)
    else:
        ratio = (proj - proj.min()) / span

    rgb = c0 + ratio[..., None] * (c1 - c0)
    base = Image.fromarray(np.clip(rgb + 0.5, 0, 255).astype(np.uint8), "RGB")

    output = _job_dir(workspace, "gradient")

    def process(index: int) -> Image.Image:
        # 每帧内容一致，复制一份避免多线程共享同一 PIL 对象。
        return base.copy()

    paths = _parallel_pil_export(progress, frames, output, "生成渐变序列", process)
    return SequenceArtifact(paths, width, height, False, str(output))

def _halftone_solid_blend(coverage, area_radius, full_radius: float, knee: float):
    """把「单点面积口径」的点尺寸在墨量高位线性补正到铺满整格的 ``full_radius``。

    点大到互相重叠后，单点面积口径会低估实际墨量（重叠部分被重复计入）；而调幅网点
    接近实底时本就该连成一片——不补正的话 ``C = 1``（纯黑输入）会留下规律白针孔，
    丝印/铜层这类「实底必须实底」的图稿直接受影响。``knee`` = 单点尺寸到达半格的墨量，
    其后按线性补到满格半径（``C = 1`` 时正好铺满）。
    """
    blend = np.clip((coverage - knee) / (1.0 - knee), 0.0, 1.0)
    return area_radius + (full_radius - area_radius) * blend

def halftone_sequence(workspace, progress, artifact: SequenceArtifact, *, cell: int=8, shape: str='circle', angle: int=0):
    """半调网点（序列 → 序列）：把明暗转成网点格子，输出只有纯黑/纯白。

    模拟印刷/丝印的调幅网点：画面切成 ``cell`` × ``cell`` 的网点格子，每格取**格心
    亮度** ``L``，画一个**覆盖面积 = 墨量 × 格面积**的点（墨量 ``C = 1 − L``——暗 →
    点大、亮 → 点小、纯白 → 无点；这正是印刷网点的墨量语义）：

    - ``circle``（默认）：``r = cell × √(C/π)``，格心距离 ≤ r 的像素为黑；
    - ``square``：半边长 ``cell × √C / 2``（切比雪夫距离）；
    - ``diamond``：``|du| + |dv| ≤ cell × √(C/2)``（曼哈顿距离）。

    三种形状面积口径相同——整幅黑度 ≈ 原图平均墨量，只差轮廓；点互相重叠后单点面积
    口径会低估墨量，故接近实底时向「铺满整格」线性补正（``_halftone_solid_blend``），
    保证纯黑输入不留规律白针孔（方格天然密铺、无需补正）。

    ``angle``（0/15/30/45/75°）只旋转网点格子（45° 是印刷黑版经典网角），不改分辨率
    与网点间距。光栅化直接按**输出像素**做距离判定：输出即二值、无抗锯齿、不插值造
    新色；墨量不足 1 个像素的点自然消失（要避免这种低于工艺极限的极浅小点，先接
    「色阶」把两端吸白/吸黑）。

    网点间距以**像素**计，换算物理尺寸：间距(mm) = 像素 ÷ 该图 px/mm，其中
    ``px/mm = 图宽像素 ÷ 板宽 mm``（例：60 mm 宽出 2400 px → 40 px/mm，8 px ≈
    0.2 mm；板厂最小可分辨细节通常 0.15–0.25 mm，据此挑间距）。

    Alpha 原样保留（网点只按 RGB 亮度判定，透明像素的 RGB 照常参与）；帧数、尺寸不变。
    """
    cell = int(cell)
    if not 2 <= cell <= 512:
        raise ValueError(f"半调网点：网点间距必须是 2–512 像素（当前 {cell}）")
    if shape not in HALFTONE_SHAPE.key_set:
        raise ValueError(f"半调网点：未知网点形状 {shape!r}（可选：{sorted(HALFTONE_SHAPE.key_set)}）")
    angle = int(angle)
    allowed_angles = tuple(option.value for option in HALFTONE_ANGLE.options)
    if angle not in allowed_angles:
        allowed_text = "、".join(str(value) for value in allowed_angles)
        raise ValueError(f"半调网点：网点角度必须是 {allowed_text} 度之一（当前 {angle}）")

    theta = math.radians(angle)
    cos_t, sin_t = math.cos(theta), math.sin(theta)
    output = _job_dir(workspace, "halftone")
    total = len(artifact.frames)
    # 行分块推进：旋转坐标与距离场是逐像素临时数组，整帧一次算在 4K 素材上要几百 MB
    # （并行导出 8 worker 更甚）；分块后临时内存与画幅无关，结果与整帧计算逐像素相同。
    block_rows = 128

    def screen_frame(index: int) -> Image.Image:
        with Image.open(artifact.frames[index]) as image:
            rgba = np.asarray(image.convert("RGBA"))
            gray = np.asarray(image.convert("L"), dtype=np.float32) / 255.0
        height, width = gray.shape
        # 像素中心坐标（+0.5）：偶数格子的格心正好落在两像素之间，点因此左右对称。
        xs = np.arange(width, dtype=np.float32) + 0.5 - width / 2.0
        ink = np.empty((height, width), dtype=bool)
        for y0 in range(0, height, block_rows):
            y1 = min(height, y0 + block_rows)
            ys = (np.arange(y0, y1, dtype=np.float32) + 0.5 - height / 2.0)[:, None]
            u = xs[None, :] * cos_t + ys * sin_t
            v = -xs[None, :] * sin_t + ys * cos_t
            cell_u = np.floor(u / cell)
            cell_v = np.floor(v / cell)
            center_u = (cell_u + 0.5) * cell
            center_v = (cell_v + 0.5) * cell
            du = u - center_u
            dv = v - center_v
            # 格心旋回图像坐标取亮度（格心可能落在本块之外，照读整幅 gray）。
            center_x = center_u * cos_t - center_v * sin_t + width / 2.0
            center_y = center_u * sin_t + center_v * cos_t + height / 2.0
            light = gray[
                np.clip(np.floor(center_y).astype(np.int32), 0, height - 1),
                np.clip(np.floor(center_x).astype(np.int32), 0, width - 1),
            ]
            coverage = 1.0 - light  # 墨量：暗 → 点大
            if shape == "circle":
                radius = _halftone_solid_blend(
                    coverage, cell * np.sqrt(coverage / math.pi),
                    cell * math.sqrt(0.5), math.pi / 4,
                )
                ink[y0:y1] = np.hypot(du, dv) <= radius
            elif shape == "square":
                # 方格天然密铺：边长按面积口径取，C = 1 时正好铺满整格，无需实底补正。
                half = cell * np.sqrt(coverage) / 2.0
                ink[y0:y1] = np.maximum(np.abs(du), np.abs(dv)) <= half
            else:  # diamond：|du| + |dv| ≤ d
                reach = _halftone_solid_blend(
                    coverage, cell * np.sqrt(coverage / 2.0), cell, 0.5,
                )
                ink[y0:y1] = np.abs(du) + np.abs(dv) <= reach
        ink_value = np.where(ink, np.uint8(0), np.uint8(255))
        out = rgba.copy()
        out[..., 0] = ink_value
        out[..., 1] = ink_value
        out[..., 2] = ink_value
        return Image.fromarray(out, "RGBA")

    paths = _parallel_pil_export(progress, total, output, "半调网点", screen_frame)
    return SequenceArtifact(paths, artifact.width, artifact.height, artifact.has_alpha, str(output))

def merge_alpha(workspace, progress, rgb: SequenceArtifact | None, alpha: SequenceArtifact | None):
    """A通道合并（RGB 序列 + alpha 灰度序列 → RGBA 序列，与 split_alpha 互逆）。

    - ``rgb`` 必填：每帧取 RGB 通道（保留颜色，不转灰度）；
    - ``alpha`` 可空：未连接/为空按不透明处理（alpha=255）；非空时取
      灰度值（与 split_alpha 输出一致）；
    - **透明度通道长度自动对齐（用户实测需求，不再报长度不一致）**：
      短于 RGB → 循环复制延长到 RGB 长度；长于 RGB → 保留前 len(RGB)
      帧（帧路径引用，不额外复制文件）；
    - 帧尺寸不一致 → 抛清晰中文错误（与 RGBA 通道合并一致）。
    """
    if rgb is None or not rgb.frames:
        raise ValueError("A通道合并：RGB序列未连接或为空")
    total = len(rgb.frames)
    # 透明度通道长度对齐：短 → 循环延长；长 → 截取。空/未连接 → 不透明。
    alpha_frames: list[str] = []
    if alpha is not None and alpha.frames:
        alpha_frames = [
            alpha.frames[index % len(alpha.frames)]
            for index in range(total)
        ]
    sizes: dict[str, tuple[int, int]] = {}
    with Image.open(rgb.frames[0]) as image:
        sizes["RGB序列"] = image.size
    if alpha is not None:
        with Image.open(alpha.frames[0]) as image:
            sizes["透明度通道"] = image.size
    if len(set(sizes.values())) != 1:
        detail = "、".join(f"{name}={w}×{h}" for name, (w, h) in sizes.items())
        raise ValueError(f"A通道合并：RGB序列与透明度通道帧尺寸不一致（{detail}）")
    width, height = sizes["RGB序列"]
    output = _job_dir(workspace, "alpha_merge")

    def process(index: int) -> Image.Image:
        with Image.open(rgb.frames[index]) as image:
            red, green, blue, _alpha = image.convert("RGBA").split()
        if alpha_frames:
            with Image.open(alpha_frames[index]) as image:
                alpha_band = image.convert("L")
        else:
            alpha_band = Image.new("L", (width, height), 255)
        return Image.merge("RGBA", (red, green, blue, alpha_band))

    paths = _parallel_pil_export(progress, total, output, "A通道合并", process)
    return SequenceArtifact(paths, width, height, True, str(output))

def merge_channels(workspace, progress, red: SequenceArtifact | None, green: SequenceArtifact | None, blue: SequenceArtifact | None, alpha: SequenceArtifact | None, *, grayscale_input: bool=True):
    """RGBA 通道合并（四路输入 → 一个 RGBA 序列，默认灰度输入时与 split_channels 互逆）。

    - ``grayscale_input=True``（默认，节点「灰度输入」勾选框勾选）：每个输入帧取
      **灰度值**（``convert("L")``）作为对应通道值——通道分离节点输出的正是
      R==G==B 的灰度图（值即原通道值），因此 split→merge 往返可像素级还原；
      普通彩色输入则取其亮度作为该通道值；
    - ``grayscale_input=False``（ADR-0201，纯色通道图模式，方案 A）：红/绿/蓝输入
      分别取各自的 **R / G / B 颜色平面**（``convert("RGB")`` 后取对应分量）作为
      通道值——与「灰度输出」取消勾选后的纯色通道图配对使用，配对时往返同样
      像素级可逆；透明度通道恒按灰度（``convert("L")``，不受本开关影响）。
      两节点开关错配（一侧彩色一侧灰度）不保证还原（如纯红 (v,0,0) 的亮度是
      0.299v）——需同开同关；
    - ``alpha`` 为 ``None``（未连接/占位）时按**不透明**处理（alpha=255）；
    - 红/绿/蓝三个必填通道未连接或为空 → 抛清晰中文错误；
    - 各通道序列**长度不一致** → raise（用户需求）；
    - 各通道帧**尺寸不一致** → raise（``Image.merge`` 要求各通道同尺寸，
      主动校验避免模糊的底层错误）。
    """
    channels = [("红通道", red), ("绿通道", green), ("蓝通道", blue), ("透明度通道", alpha)]
    for name, artifact in channels[:3]:
        if artifact is None:
            raise ValueError(f"RGBA 通道合并：{name}未连接")
        if not artifact.frames:
            raise ValueError(f"RGBA 通道合并：{name}为空序列")
    lengths = {
        name: len(artifact.frames) for name, artifact in channels if artifact is not None
    }
    if len(set(lengths.values())) != 1:
        detail = "、".join(f"{name}={count}" for name, count in lengths.items())
        raise ValueError(f"RGBA 通道合并：各通道序列长度不一致（{detail}）")
    total = lengths["红通道"]
    sizes: dict[str, tuple[int, int]] = {}
    for name, artifact in channels:
        if artifact is None:
            continue
        with Image.open(artifact.frames[0]) as image:
            sizes[name] = image.size
    if len(set(sizes.values())) != 1:
        detail = "、".join(f"{name}={w}×{h}" for name, (w, h) in sizes.items())
        raise ValueError(f"RGBA 通道合并：各通道帧尺寸不一致（{detail}）")
    width, height = sizes["红通道"]
    output = _job_dir(workspace, "merge")

    def process(index: int) -> Image.Image:
        images: list[Image.Image] = []
        plane_of = {"红通道": 0, "绿通道": 1, "蓝通道": 2}
        for name, artifact in channels:
            if artifact is None:
                continue
            with Image.open(artifact.frames[index]) as image:
                if not grayscale_input and name in plane_of:
                    # 纯色通道图输入：取对应颜色平面（红取 R、绿取 G、蓝取 B）。
                    images.append(image.convert("RGB").split()[plane_of[name]])
                else:
                    images.append(image.convert("L"))
        if alpha is None:
            # 透明度通道未连接 → 按不透明处理（alpha=255）。
            images.append(Image.new("L", (width, height), 255))
        return Image.merge("RGBA", images)

    paths = _parallel_pil_export(progress, total, output, "RGBA 通道合并", process)
    return SequenceArtifact(paths, width, height, True, str(output))

def overlay_sequences(workspace, progress, a: SequenceArtifact, b: SequenceArtifact, *, resample: str='lanczos', strategy: str='fit', blend: str='over', offset_x: float=0.0, offset_y: float=0.0):
    """序列叠加（序列A/序列B → 序列）：以 A 的画布与长度为基准，把 B 层叠到 A 上。

    - 逐帧合成：输出第 i 帧 = ``alpha_composite(A[i], B[i])``——B 作为
      顶层叠加在 A 上（平面层叠，A/B 各自携带的透明通道参与混合）；
    - 输出长度 = len(A)；B 帧不足时**直接循环重复**（``i % len(B)``，
      用户需求：叠加序列长度不够直接重复）；B 长于 A 时取前 len(A) 帧
      （与「序列长度统一」的截取语义一致）；
    - B 帧相对 A 画布的缩放算法/策略与「序列相加」「分辨率统一」完全
      一致（``options.RESAMPLE`` / ``options.SCALE_STRATEGY``，语义见
      ``concat_sequences``）；``none``（不缩放）时 B 保持原尺寸、单轴
      超出画布居中裁剪、未覆盖区域透明；
    - ``offset_x`` / ``offset_y``（百分比，ADR-0198）：叠加物**中心**相对画布
      中心的偏移，按 A 画布宽/高计（正 X 向右、正 Y 向下）；在 ``_scale_to_canvas``
      之后把整张「叠加层画布」平移 ``round(offset/100 × 尺寸)`` 像素再合成，
      移出画布的部分自然裁掉、移空的一侧透明。默认 0 = 旧行为逐像素一致；
    - 输出分辨率 = A 的分辨率，``has_alpha`` 恒为 True；
    - ``blend``（机器键，``options.BLEND_MODE``，默认 ``over`` = 旧行为
      ``Image.alpha_composite``）：其余 10 种为图像混合模式（ADR-0181）。非 over 模式下
      输出 RGB = 底图 × (1 − B 的 Alpha) + 混合结果 × B 的 Alpha（B 透明处保持 A），
      输出 Alpha = A 的 Alpha（与 over 的 alpha 合成语义不同）。
    """
    if strategy not in SCALE_STRATEGY.key_set:
        raise ValueError(f"未知缩放策略：{strategy}")
    if resample not in RESAMPLE.key_set:
        raise ValueError(f"未知缩放算法：{resample}")
    if blend not in BLEND_MODE.key_set:
        raise ValueError(f"未知混合模式：{blend}（可选：{sorted(BLEND_MODE.key_set)}）")
    if not a.frames:
        raise ValueError("序列A为空，无法叠加")
    if not b.frames:
        raise ValueError("序列B为空，无法叠加")
    output = _job_dir(workspace, "overlay")
    target_w, target_h = a.width, a.height
    total = len(a.frames)
    resampler = RESAMPLE.value_for_key(resample)
    offset_x, offset_y = float(offset_x), float(offset_y)
    dx = round(offset_x / 100.0 * target_w)
    dy = round(offset_y / 100.0 * target_h)

    def process(index: int) -> Image.Image:
        with Image.open(a.frames[index]) as image:
            base = image.convert("RGBA")
        with Image.open(b.frames[index % len(b.frames)]) as image:
            overlay = image.convert("RGBA")
        top = _scale_to_canvas(overlay, target_w, target_h, strategy, resampler)
        if dx or dy:
            top = _shift_overlay_canvas(top, dx, dy)
        if blend == "over":
            return Image.alpha_composite(base, top)
        return _blend_frames(base, top, blend)

    paths = _parallel_pil_export(progress, total, output, "序列叠加", process)
    return SequenceArtifact(paths, target_w, target_h, True, str(output))

def pan_sequence(workspace, progress, artifact: SequenceArtifact, *, direction: str='right', duration: int=30, curve: str='linear', interpolation: str='bilinear'):
    """平移滚动（序列 → 序列）：画面向指定方向无缝循环平移（跑马灯式）。

    - ``direction``（机器键）：up/down/left/right——画面内容向该方向滚动，
      被推出画布一侧的像素从对侧绕回（无缝衔接，不产生黑边/接缝）；
    - ``duration``：输出帧数（持续帧数）。输入序列不足时按周期循环补足
      （第 k 帧取输入 ``k mod L``）；输入不少于 duration 时取前 duration 帧；
    - ``curve``（机器键）：速度曲线——第 k 帧进度 ``p = k / duration``，
      位移 = ``curve(p) × 画面宽（左右）/ 高（上下）``，整段动画恰好走满
      一个画面循环回到起点（首尾无缝衔接成循环）。linear 匀速 / accelerate
      线性加速（p²，加速度恒定）/ decelerate 线性减速（1−(1−p)²，减速度
      恒定）/ win10_decelerate = Win10/Fluent 动效官方减速曲线
      cubic-bezier(0.1, 0.9, 0.2, 1.0)（起步快、减速至停）；
    - ``interpolation``（机器键）：位移为小数时的插值方式——nearest 取整
      （像素锐利）/ bilinear 双线性（平滑，亚像素运动不抖动）。
    """
    # 速度曲线：机器键 → 进度 p∈[0,1] 到位移比例 curve(p)∈[0,1]（单调不减）。
    _SPEED_CURVES: dict[str, Callable[[float], float]] = {
        "linear": lambda p: p,
        "accelerate": lambda p: p * p,
        "decelerate": lambda p: 1.0 - (1.0 - p) ** 2,
        "win10_decelerate": lambda p: _cubic_bezier_ease_out(p, 0.1, 0.9, 0.2, 1.0),
    }
    
    if direction not in PAN_DIRECTION.key_set:
        raise ValueError(f"未知平移方向：{direction!r}（可选：{sorted(PAN_DIRECTION.key_set)}）")
    if curve not in SPEED_CURVE.key_set:
        raise ValueError(f"未知速度曲线：{curve!r}（可选：{sorted(SPEED_CURVE.key_set)}）")
    if interpolation not in PAN_INTERPOLATION.key_set:
        raise ValueError(f"未知插值方式：{interpolation!r}（可选：{sorted(PAN_INTERPOLATION.key_set)}）")
    if duration <= 0:
        raise ValueError(f"持续帧数必须为正整数（当前 {duration}）")
    if not artifact.frames:
        raise ValueError("输入序列为空，无法平移")
    output = _job_dir(workspace, "pan")
    total = int(duration)
    source_count = len(artifact.frames)
    easing = _SPEED_CURVES[curve]
    # 左右沿宽度（axis=1）、上下沿高度（axis=0）；向左/向上位移取负。
    if direction in ("left", "right"):
        axis, dimension = 1, artifact.width
        sign = 1.0 if direction == "right" else -1.0
    else:
        axis, dimension = 0, artifact.height
        sign = 1.0 if direction == "down" else -1.0

    def process(index: int) -> Image.Image:
        source = artifact.frames[index % source_count]
        with Image.open(source) as image:
            array = np.asarray(image.convert("RGBA"))
        p = index / total
        offset = sign * easing(p) * dimension
        shifted = _wrap_shift_array(array, offset, axis, interpolation)
        return Image.fromarray(shifted, "RGBA")

    paths = _parallel_pil_export(progress, total, output, "平移滚动", process)
    return SequenceArtifact(
        tuple(paths),
        artifact.width, artifact.height, artifact.has_alpha, str(output),
    )

def pixel_upscale_sequence(workspace, progress, artifact: SequenceArtifact, *, factor: int=2, filter: str='xbr'):
    """像素放大（序列 → 序列）：整数倍放大每一帧（**不修复伪影，只放大**，ADR-0139）。

    与「百分比缩放（最近邻）」「分辨率统一」部分重叠：本节点保证**整数倍**
    （像素网格对齐、无半像素偏移），并额外提供 xbr/epx 边缘插值放大。

    - ``factor``（2/3/4）：输出尺寸 = 原尺寸 × factor——``SequenceArtifact``
      的 ``width``/``height`` 随之更新，下游「颜色量化 / GIF 合成」不受影响，
      但「分辨率统一」的基准会变（预期行为）；
    - ``filter``（``options.PIXEL_UPSCALE_FILTER``，键 = libavfilter 滤镜名）：
      - ``xbr``（默认）：高精度边缘插值（线条/色块交界更平滑），支持 2×/3×/4×；
      - ``epx``：像素风放大，**libavfilter 只支持 2×/3×**（4× 触发内部
        ``OverflowError``，此处前置拦成中文报错）；
      - ``nearest``：``scale=flags=neighbor`` 整数倍最近邻——像素**精确复制**
        不产生任何新色，像素画/线稿首选（对 GIF 调色板最友好）。

    实现（零新依赖，同「GIF 合成(FFmpeg)」先例）：PyAV 进程内
    ``av.filter.Graph``——``buffer(rgb24)`` → 滤镜 → ``format=rgb24``（xbr/epx
    输出 bgr0/argb，必须显式转回）→ ``buffersink``；三种滤镜都是**纯空间
    1:1 滤波器**，因此逐帧「推一帧、拉一帧」（实测与「推全再拉全」逐像素
    等价，内存不随帧数增长）。

    Alpha 通道不参与插值：另用 PIL 最近邻按整数倍**块复制**（几何精确、
    不发明半透明值），再与滤镜输出的 RGB 合成 RGBA——GIF 的 1-bit 透明语义
    下与插值 alpha 观感一致，且不引入多余的中间 alpha 值。
    """
    factor = int(factor)
    allowed_factors = tuple(option.value for option in PIXEL_UPSCALE_FACTOR.options)
    if factor not in allowed_factors:
        allowed_text = "/".join(str(value) for value in allowed_factors)
        raise ValueError(f"像素放大：放大倍数必须是 {allowed_text}（当前 {factor}）")
    if filter not in PIXEL_UPSCALE_FILTER.key_set:
        raise ValueError(
            f"像素放大：未知放大滤镜 {filter!r}（可选：{sorted(PIXEL_UPSCALE_FILTER.key_set)}）"
        )
    if filter == "epx" and factor not in (2, 3):
        raise ValueError(
            f"像素放大：epx 滤镜只支持 2×/3×（当前 {factor}×，libavfilter 会在 4× 时溢出），"
            "请改用 xbr 或最近邻"
        )
    if not artifact.frames:
        raise ValueError("像素放大：输入序列为空")
    import av

    target_w, target_h = artifact.width * factor, artifact.height * factor
    output = _job_dir(workspace, "pixel_upscale")
    total = len(artifact.frames)

    # 建一次滤镜图，逐帧推拉（time_base 仅为满足 add_buffer 契约，本路径不涉及时长）。
    graph = av.filter.Graph()
    source = graph.add_buffer(
        width=artifact.width, height=artifact.height,
        format="rgb24", time_base=Fraction(1, 30),
    )
    if filter == "nearest":
        node = graph.add("scale", f"w={target_w}:h={target_h}:flags=neighbor")
    else:
        node = graph.add(filter, f"n={factor}")
    source.link_to(node)
    previous = node
    if filter != "nearest":
        # xbr → bgr0、epx → argb：显式转回 rgb24（多数滤镜不接受 rgb24 直通，
        # 但三者都接受 rgb24 输入，见 docs/research 与技能 ref 的实测记录）。
        converter = graph.add("format", "pix_fmts=rgb24")
        previous.link_to(converter)
        previous = converter
    sink = graph.add("buffersink")
    previous.link_to(sink)
    graph.configure()

    paths: list[str] = []
    for index, source_path in enumerate(artifact.frames):
        # 立即复制一份像素，脱离 PIL 缓冲（with 结束后底层 buffer 可能释放）。
        with Image.open(source_path) as image:
            rgba = np.array(image.convert("RGBA"))
        rgb = np.ascontiguousarray(rgba[..., :3])
        frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
        frame.pts = index
        graph.vpush(frame)
        upscaled = graph.vpull()  # 纯空间 1:1 滤波：推一帧恰得一阵
        result_rgb = Image.fromarray(upscaled.to_ndarray(format="rgb24").copy(), "RGB")
        # Alpha：整数倍最近邻 = 每个像素精确复制成 factor×factor 块。
        alpha = Image.fromarray(rgba[..., 3], "L").resize(
            (target_w, target_h), Image.Resampling.NEAREST
        )
        merged = Image.merge("RGBA", (*result_rgb.split(), alpha))
        target = output / f"frame_{index:06d}.png"
        merged.save(target, "PNG", compress_level=PNG_CACHE_COMPRESS_LEVEL)
        paths.append(str(target))
        _progress(progress, (index + 1) / total, "像素放大")
    graph.vpush(None)
    return SequenceArtifact(
        tuple(paths), target_w, target_h, artifact.has_alpha, str(output),
    )

def rewind_sequence(workspace, progress, artifact: SequenceArtifact):
    """序列倒带（序列 → 序列）：把序列倒序输出（逆序播放）。

    不再自行追加序列（原「序列往复」行为）：如需往复效果，由用户
    再接「序列相加」节点把倒带结果接到原序列末尾。
    """
    output = _job_dir(workspace, "rewind")
    order = list(reversed(artifact.frames))
    paths: list[str] = []
    total = len(order)
    for index, source in enumerate(order):
        target = output / f"frame_{index:06d}.png"
        shutil.copy2(source, target)
        paths.append(str(target))
        _progress(progress, (index + 1) / total, "序列倒带")
    return SequenceArtifact(tuple(paths), artifact.width, artifact.height, artifact.has_alpha, str(output))

def sample_frames(workspace, progress, artifact: SequenceArtifact, in_fps: int, out_fps: int):
    """按「定义帧速/输出帧速」的比值对序列抽帧（帧率转换，序列 → 序列）。

    - 间隔 ``interval = in_fps / out_fps``（源帧数 / 输出帧），按**目标帧驱动**
      选取源帧：输出第 k 帧取源 ``round(k * in_fps / out_fps)``，整数/小数比值
      都精确（如 30→12 间隔 2.5：源 0,2,5,8,…）；
    - ``out_fps >= in_fps`` 时不抽帧（不插值放大），保留全部帧；
    - 定义帧速/输出帧速均由用户参数输入（序列产物不携带帧率信息）。
    """
    if in_fps <= 0 or out_fps <= 0:
        raise ValueError("定义帧速与输出帧速必须为正整数")
    total = len(artifact.frames)
    if out_fps >= in_fps:
        selected = list(artifact.frames)
    else:
        count = max(1, round(total * out_fps / in_fps))
        selected = [
            artifact.frames[min(round(index * in_fps / out_fps), total - 1)]
            for index in range(count)
        ]
    output = _job_dir(workspace, "sampling")
    paths: list[str] = []
    for index, source in enumerate(selected):
        target = output / f"frame_{index:06d}.png"
        shutil.copy2(source, target)
        paths.append(str(target))
        _progress(progress, (index + 1) / len(selected), "抽帧")
    return SequenceArtifact(
        tuple(paths),
        artifact.width, artifact.height, artifact.has_alpha, str(output),
    )

def split_alpha(workspace, progress, artifact: SequenceArtifact):
    """A通道分离（序列 → 序列）：输出 alpha 通道灰度序列（R==G==B=alpha 值，不透明）。

    与 RGBA 通道分离的「透明度通道」语义一致（灰度值 = 原 alpha），但
    只物化 1 份缓存（不额外生成 RGB 分量）——避免「只想分离 alpha」时
    用 RGBA 分离白白占用红/绿/蓝/透明度 4 个通道的缓存。
    """
    output = _job_dir(workspace, "alpha")
    total = len(artifact.frames)

    def process(index: int) -> Image.Image:
        with Image.open(artifact.frames[index]) as image:
            rgba = image.convert("RGBA")
            gray = rgba.getchannel("A").convert("L")
            return Image.merge("RGB", (gray, gray, gray))

    paths = _parallel_pil_export(progress, total, output, "A通道分离", process)
    return SequenceArtifact(paths, artifact.width, artifact.height, False, str(output))

def split_channels(workspace, progress, artifact: SequenceArtifact, *, clean_transparent: bool=True, grayscale_output: bool=True):
    """RGBA 通道分离（序列 → 四个序列）。

    默认每个通道输出为**灰度图**（R==G==B，通道值复制到三通道），Alpha 恒为
    255（不透明）——透明度通道同样以灰度图输出（灰度值 = 原 alpha 值），
    便于直接预览与下游处理（透明像素若保留原 alpha 会在预览中不可见）。

    **全透明像素（alpha==0）的隐藏 RGB 默认不计入 R/G/B 通道**（输出 0，由
    ``clean_transparent=True`` 控制，节点「清理透明像素」勾选框默认勾选，ADR-0197）：
    straight alpha 图像在 alpha==0 处仍保留着不可见的底色 RGB（如「空白序列
    #00ff00 → A 通道合并（透明度=黑）→ 序列叠加」得到的透明画布上残留绿幕色），
    直接拆通道会让绿幕底把 G 通道整幅顶成 255（示例方案「G可视化」整幅发绿）。
    ``clean_transparent=False`` 时保持原行为（按原始通道值拆，含透明像素下的隐藏 RGB）。
    半透明（0<alpha<255）与不透明像素始终取原通道值（不预乘——分离→合并往返对
    可见像素仍像素级还原）；透明度通道（A）恒为原 alpha，不受本开关影响。

    ``grayscale_output``（ADR-0201，节点「灰度输出」勾选框默认勾选）：
    - True（默认）= 上述四路均灰度图；
    - False = **纯色通道图（方案 A）**：R → RGB(v,0,0)、G → (0,v,0)、B → (0,0,v)
      （v = 清洗后的通道值，alpha 恒 255 不透明）——直观的彩色通道图，
      可直接预览/叠加（叠到底图配「序列叠加」滤色/相加）；透明度通道（A）
      仍为灰度图（无颜色语义，不受本开关影响）。与 ``clean_transparent`` 正交。

    返回 (红, 绿, 蓝, 透明度) 四个序列产物。
    """
    output = _job_dir(workspace, "channel")
    channel_dirs = {name: output / name for name in ("red", "green", "blue", "alpha")}
    for directory in channel_dirs.values():
        directory.mkdir(parents=True, exist_ok=True)
    total = len(artifact.frames)
    names = ("red", "green", "blue", "alpha")

    def job(index: int) -> dict[str, str]:
        """单帧：拆 4 通道并各自保存（worker 线程执行，互不触碰）。"""
        with Image.open(artifact.frames[index]) as image:
            rgba = image.convert("RGBA")
        bands = rgba.split()
        alpha_band = bands[3]
        # 全透明像素的隐藏 RGB 置 0（只影响 R/G/B，A 原样；无全透明像素时不动）。
        opaque_mask = None
        if clean_transparent and alpha_band.getextrema()[0] == 0:
            opaque_mask = alpha_band.point(lambda value: 255 if value > 0 else 0)
        written: dict[str, str] = {}
        for name, channel in zip(names, bands):
            gray = channel.convert("L")
            if name != "alpha" and opaque_mask is not None:
                gray = Image.composite(gray, Image.new("L", gray.size, 0), opaque_mask)
            if grayscale_output or name == "alpha":
                output_image = Image.merge("RGB", (gray, gray, gray))
            else:
                # 纯色通道图（方案 A）：通道值放进自身颜色分量，其余分量为 0。
                blank = Image.new("L", gray.size, 0)
                if name == "red":
                    output_image = Image.merge("RGB", (gray, blank, blank))
                elif name == "green":
                    output_image = Image.merge("RGB", (blank, gray, blank))
                else:
                    output_image = Image.merge("RGB", (blank, blank, gray))
            target = channel_dirs[name] / f"frame_{index:06d}.png"
            output_image.save(
                target, "PNG", compress_level=PNG_CACHE_COMPRESS_LEVEL
            )
            written[name] = str(target)
        return written

    all_paths: dict[str, list[str]] = {name: [] for name in names}
    # 逐帧拆通道互不依赖：并行处理+保存（与其它序列处理节点同一套并行导出）。
    # pool.map 保持输入顺序返回，all_paths 天然按帧序。
    with ThreadPoolExecutor(max_workers=PNG_EXPORT_WORKERS) as pool:
        for index, written in enumerate(pool.map(job, range(total))):
            for name in names:
                all_paths[name].append(written[name])
            _progress(progress, (index + 1) / total, "RGBA 通道分离")
    return tuple(
        SequenceArtifact(tuple(all_paths[name]), artifact.width, artifact.height, False, str(channel_dirs[name]))
        for name in names
    )

def split_sequence(workspace, progress, artifact: SequenceArtifact, cut: int):
    """序列剃刀（序列 → 两个序列）：在 cut 处把序列切成两段。

    - ``cut`` 为 0 基切片下标（帧边界）：段A = frames[:cut]，段B = frames[cut:]；
    - 合法范围 1..len-1（两端都必须非空，任何一段为空都没有意义）；
    - 数值防呆：越界抛清晰中文错误（不在执行时静默钳制，与 trim_sequence 一致）；
    - 两段复制到独立 job 目录（razor_a_* / razor_b_*），输出尺寸/alpha 与原序列一致。
    """
    total = len(artifact.frames)
    if total < 2:
        raise ValueError(f"序列只有 {total} 帧，无法切割成两段")
    if cut < 1:
        raise ValueError(f"切割帧必须 ≥ 1（当前 {cut}），段A不能为空")
    if cut >= total:
        raise ValueError(f"切割帧超出可切割范围（共 {total} 帧，可在 1..{total - 1} 之间切割）")
    output_a = _job_dir(workspace, "razor_a")
    output_b = _job_dir(workspace, "razor_b")
    paths_a: list[str] = []
    paths_b: list[str] = []
    done = 0
    for index, source in enumerate(artifact.frames[:cut]):
        target = output_a / f"frame_{index:06d}.png"
        shutil.copy2(source, target)
        paths_a.append(str(target))
        done += 1
        _progress(progress, done / total, "序列剃刀")
    for index, source in enumerate(artifact.frames[cut:]):
        target = output_b / f"frame_{index:06d}.png"
        shutil.copy2(source, target)
        paths_b.append(str(target))
        done += 1
        _progress(progress, done / total, "序列剃刀")
    return (
        SequenceArtifact(
            tuple(paths_a), artifact.width, artifact.height, artifact.has_alpha, str(output_a),
        ),
        SequenceArtifact(
            tuple(paths_b), artifact.width, artifact.height, artifact.has_alpha, str(output_b),
        ),
    )

def squeeze_aspect_sequence(workspace, progress, artifact: SequenceArtifact, factor: float):
    """纵横比挤压（序列 → 序列）：按因子非等比缩放帧宽，高度不变。

    ``factor``（滑条 0.2..5.0，1.0 = 不变）：输出宽度 = round(原宽 ×
    factor)，输出高度 = 原高——即 新纵横比 = 原纵横比 × factor。
    factor < 1 横向压扁（更窄），factor > 1 横向拉宽（更扁）。
    重采样 BICUBIC（平滑）；Alpha 通道原样保留。
    """
    factor = float(factor)
    if factor <= 0:
        raise ValueError(f"纵横比挤压因子必须为正数（当前 {factor}）")
    output = _job_dir(workspace, "aspect")
    total = len(artifact.frames)
    target_w = max(1, round(artifact.width * factor))
    target_h = artifact.height

    def process(index: int) -> Image.Image:
        with Image.open(artifact.frames[index]) as image:
            rgba = image.convert("RGBA")
        if rgba.size != (target_w, target_h):
            rgba = rgba.resize((target_w, target_h), Image.Resampling.BICUBIC)
        return rgba

    paths = _parallel_pil_export(progress, total, output, "纵横比挤压", process)
    return SequenceArtifact(paths, target_w, target_h, artifact.has_alpha, str(output))

def scale_percent_sequence(workspace, progress, artifact: SequenceArtifact, percent: int = 100, resample: str = 'lanczos'):
    """百分比缩放（序列 → 序列）：按用户百分比等比缩放每一帧（宽高同比例）。

    - ``percent``（1..1000 整数百分数）：100 = 原尺寸不变；< 100 缩小、
      > 100 放大。目标宽高 = ``round(原尺寸 × percent / 100)``，最小 1px；
    - ``resample``（机器键）：nearest / bilinear / bicubic / lanczos
      （``options.RESAMPLE``，与「序列相加」「分辨率统一」同一来源）；
    - Alpha 随 RGBA 整体重采样保留（几何变换逐像素正确搬运）。

    帧数不变；输出尺寸 = 目标宽高。重采样与输出物化走并行 PIL 导出。
    """
    percent = int(percent)
    if not 1 <= percent <= 1000:
        raise ValueError(f"缩放百分比必须在 1–1000（当前 {percent}）")
    if resample not in RESAMPLE.key_set:
        raise ValueError(f"未知缩放算法：{resample}")
    resampler = RESAMPLE.value_for_key(resample)
    output = _job_dir(workspace, "scale")
    total = len(artifact.frames)
    target_w = max(1, round(artifact.width * percent / 100.0))
    target_h = max(1, round(artifact.height * percent / 100.0))

    def process(index: int) -> Image.Image:
        with Image.open(artifact.frames[index]) as image:
            rgba = image.convert("RGBA")
        if rgba.size != (target_w, target_h):
            rgba = rgba.resize((target_w, target_h), resampler)
        return rgba

    paths = _parallel_pil_export(progress, total, output, "百分比缩放", process)
    return SequenceArtifact(paths, target_w, target_h, artifact.has_alpha, str(output))

def static_hold_sequence(workspace, progress, artifact: SequenceArtifact, *, threshold: int=3, reference: str='prev', neighbors: int=4):
    """帧差静止保持（序列 → 序列）：消除录屏/视频编码在静止区域的时域噪声。

    针对「电脑录屏 → GIF」场景：录屏编码器（H.264/HEVC）在静止 UI 区域
    留下逐帧 ±1~3 级的量化噪声（+ 色度子采样在文字边缘的欠码模糊）。
    这些噪声在后续「颜色量化」的扩散仿色下会被放大成「烂噪」图案、
    浪费共享调色板条目并造成帧间闪烁，且使「GIF 优化」的 gifsicle 帧
    优化（逐像素精确比较）失效——静止区域每帧像素都不同，无法合并为
    未变化区域（体积与观感双输）。

    本方法逐帧与参考帧逐像素比较：差值 ≤ ``threshold`` 判定为「静止」的
    像素**沿用参考帧的精确像素值**，运动区域保留当前帧。静止区域因此在
    时间轴上像素精确一致——共享调色板量化取同一色板项（无帧间闪烁），
    gifsicle -O2/-O3 可把静止区域合并为未变化区域（体积下降）。

    - ``threshold``（0–255，默认 3）：逐通道最大允许差值（含 Alpha）；
    - ``reference``（机器键）：``prev`` = 参考上一帧的**保持后**结果
      （流式因果，内容变化后自动恢复静止判定，噪声不回流）；``first`` =
      参考首帧的保持后结果（静止背景整体统一到首帧；内容一旦变化该区域
      与首帧恒不同，将永久视为运动，不再被保持）；
    - ``neighbors``（0–8，默认 4）：判定静止还需 ≥N 个 8 邻域像素也
      静止（np.pad 边界外按非静止计），剔除运动边缘的孤立静止像素
      （防拖尾/防渐变区域局部误判）；0 = 不检查邻域。

    Alpha 全程逐像素原样携带（不做任何 alpha 运算）；帧保存走有界线程池
    并行（与流式解码同模式），计算本身是顺序的（每帧依赖前一帧结果），
    内存峰值 ≈ 参考帧 + 在途待保存帧。
    """
    threshold = int(threshold)
    neighbors = int(neighbors)
    if not artifact.frames:
        raise ValueError("输入序列为空，无法帧差静止保持")
    if not 0 <= threshold <= 255:
        raise ValueError(f"静止阈值必须在 0–255（当前 {threshold}）")
    if not 0 <= neighbors <= 8:
        raise ValueError(f"邻域判定必须在 0–8（当前 {neighbors}）")
    if reference not in ("prev", "first"):
        raise ValueError(f"未知参考模式 {reference!r}（可选：prev/first）")
    output = _job_dir(workspace, "static_hold")
    total = len(artifact.frames)
    paths: list[str] = []
    held_ref: np.ndarray | None = None   # first 模式：首帧的保持结果
    held_prev: np.ndarray | None = None  # prev 模式：上一帧的保持结果
    save_sem = threading.BoundedSemaphore(PNG_EXPORT_WORKERS * 2)
    futures: list[Future] = []
    with ThreadPoolExecutor(max_workers=PNG_EXPORT_WORKERS) as pool:
        for index, source in enumerate(artifact.frames):
            with Image.open(source) as image:
                cur = np.asarray(image.convert("RGBA"), dtype=np.uint8)
            ref = held_ref if reference == "first" else held_prev
            if ref is not None:
                diff = np.abs(cur.astype(np.int16) - ref.astype(np.int16)).max(axis=-1)
                static = diff <= threshold
                if neighbors > 0:
                    # 邻域一致性：np.pad 补一圈非静止（边界外不参与计数），
                    # 9 次错位切片求和统计 8 邻域静止数。
                    padded = np.pad(static, 1, mode="constant")
                    height, width = static.shape
                    count = np.zeros_like(static, dtype=np.int8)
                    for dy in (-1, 0, 1):
                        for dx in (-1, 0, 1):
                            if dx == 0 and dy == 0:
                                continue
                            count += padded[1 + dy:1 + dy + height, 1 + dx:1 + dx + width]
                    static &= count >= neighbors
                if static.any():
                    # 携带保持后的值（含 Alpha），噪声不回流。
                    cur = np.where(static[..., None], ref, cur)
            if held_ref is None:
                held_ref = cur  # 首帧无参考：自身即参考
            if reference == "prev":
                held_prev = cur
            target = output / f"frame_{len(paths):06d}.png"
            image = Image.fromarray(cur, "RGBA")
            save_sem.acquire()
            futures.append(pool.submit(_parallel_pil_save_bounded, image, target, save_sem))
            paths.append(str(target))
            _progress(progress, (index + 1) / total, "帧差静止保持")
        _drain_save_futures(futures)
    return SequenceArtifact(
        tuple(paths), artifact.width, artifact.height, artifact.has_alpha, str(output),
    )

def trim_sequence(workspace, progress, artifact: SequenceArtifact, start: int, end: int):
    """序列截取（序列 → 序列）：保留 [start, end) 区间内的帧（半开区间）。

    数值防呆以钳制为主（与 ``TrimStripWidget.set_range`` 同规则，保证所见即所得）：
    ``start`` 钳到 ``[0, N-1]``，``end`` 钳到 ``[start+1, N]``，区间恒非空；
    仅空序列与非整数参数抛清晰中文错误（ADR-0156）。
    """
    total = len(artifact.frames)
    if total == 0:
        raise ValueError("输入序列为空，无法截取")
    try:
        start = int(start)
        end = int(end)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"序列截取：起始帧/结束帧必须为整数（当前 start={start!r}，end={end!r}）"
        ) from exc
    start = max(0, min(total - 1, start))
    end = max(start + 1, min(total, end))
    output = _job_dir(workspace, "trim")
    paths: list[str] = []
    selected = artifact.frames[start:end]
    for index, source in enumerate(selected):
        target = output / f"frame_{index:06d}.png"
        shutil.copy2(source, target)
        paths.append(str(target))
        _progress(progress, (index + 1) / len(selected), "序列截取")
    return SequenceArtifact(
        tuple(paths),
        artifact.width, artifact.height, artifact.has_alpha, str(output),
    )

def _cubic_bezier_ease_out(p: float, p1x: float, p1y: float, p2x: float, p2y: float) -> float:
    """求值 cubic-bezier(0,0 → (p1x,p1y) → (p2x,p2y) → 1,1) 在 x=p 处的 y 值。

    Win10/Fluent 减速曲线 ``cubic-bezier(0.1, 0.9, 0.2, 1.0)`` 的求值器：
    牛顿迭代解 ``x(t) = p``（曲线的 x 分量单调递增）后取 ``y(t)``。
    起步快（t=0 处切线斜率 3·0.9）、平滑减速至停（t=1 处切线斜率 0）。
    """
    def point(t: float) -> tuple[float, float]:
        u = 1.0 - t
        x = 3.0 * u * u * t * p1x + 3.0 * u * t * t * p2x + t * t * t
        y = 3.0 * u * u * t * p1y + 3.0 * u * t * t * p2y + t * t * t
        return x, y

    t = p  # 初始猜测：曲线接近线性，一次迭代即可达到足够精度
    for _ in range(12):
        x, _y = point(t)
        error = x - p
        if abs(error) < 1e-9:
            break
        # dx/dt = 3(1−t)²·p1x + 6(1−t)t·p2x + 3t²（x 分量切线的解析导数）
        dx_dt = 3.0 * (1.0 - t) * (1.0 - t) * p1x + 6.0 * (1.0 - t) * t * p2x + 3.0 * t * t
        if dx_dt < 1e-9:
            break
        t -= error / dx_dt
        t = min(1.0, max(0.0, t))
    return point(t)[1]

def _job_dir(workspace: Path, prefix: str) -> Path:
    """模块版（ADR-0120）：等价原 ``MediaBackend._job_dir``。"""
    path = workspace / f"{prefix}_{uuid4().hex[:10]}"
    path.mkdir(parents=True)
    return path

def _progress(progress: ProgressReporter | None, fraction: float | None, label: str) -> None:
    """模块版（ADR-0120）：等价原 ``MediaBackend._progress``。"""
    if progress is not None:
        progress(fraction, label)

def _wand_alpha_safe_filter(
    workspace: Path,
    imagemagick,
    progress: ProgressReporter | None,
    artifact: SequenceArtifact,
    *,
    prefix: str,
    operation: str,
    apply_frame: Callable[[object], None],
) -> SequenceArtifact:
    """逐帧 Wand 空间滤波骨架（Alpha 摘出 → 处理 → 回填 → 导出 PNG）。

    空间算子（kuwahara / statistic / despeckle / morphology / bilateral）都会
    **连带滤波 Alpha 通道**（2026-09 实测：孤立半透明像素 60 → 174/255/56，
    即 alpha 也会被邻域运算改写）。因此统一按 ``color_quantize_sequence`` 的
    掩码配方处理：把 Alpha 摘出为**灰度掩码**、关掉帧的 alpha 通道，算子跑完
    再用 ``composite(operator="copy_alpha")`` 回填——实测回填后 Alpha 与原帧
    **逐像素完全相同**，而 RGB 恰为算子结果（该配方即测试里的回归护栏）。

    逐帧顺序处理、顺序导出（``_save_wand_png``）：滤镜本身就是耗时大头
    （722×720 × 39 帧约 9–11 s），并行导出收益不足 5%，不值得多一份整段内存。
    """
    require_wand(imagemagick, operation)
    if not artifact.frames:
        raise ValueError(f"{operation}：输入序列为空")
    from wand.image import Image as WandImage

    output = _job_dir(workspace, prefix)
    total = len(artifact.frames)
    paths: list[str] = []
    for index, source in enumerate(artifact.frames):
        with WandImage(filename=source) as frame:
            alpha_mask = None
            if frame.alpha_channel:
                alpha_mask = frame.clone()
                alpha_mask.alpha_channel = "extract"
                frame.alpha_channel = "off"
            apply_frame(frame)
            if alpha_mask is not None:
                frame.composite(alpha_mask, operator="copy_alpha")
                alpha_mask.close()
            target = output / f"frame_{index:06d}.png"
            _save_wand_png(frame, target)
            paths.append(str(target))
        _progress(progress, (index + 1) / total, operation)
    return SequenceArtifact(
        tuple(paths), artifact.width, artifact.height, artifact.has_alpha, str(output),
    )

def _scale_to_canvas(
    image: Image.Image,
    width: int,
    height: int,
    strategy: str,
    resampler: Image.Resampling,
) -> Image.Image:
    """把单帧缩放到 ``(width, height)`` 画布（见 ``concat_sequences`` 的策略语义）。

    - ``none``（不缩放）：保持原尺寸——单轴超出画布时该轴居中裁剪到
      画布大小（``box`` 按原图坐标），未超出轴保持原尺寸；裁剪/原图
      居中摆在透明画布上，未覆盖区域为全透明黑。
    """
    src_w, src_h = image.size
    if strategy == "stretch":
        return image.resize((width, height), resampler)
    if strategy == "fill":
        # cover：保纵横比放大到铺满画布，溢出部分居中裁剪。
        scale = max(width / src_w, height / src_h)
        new_w, new_h = max(1, round(src_w * scale)), max(1, round(src_h * scale))
        scaled = image.resize((new_w, new_h), resampler)
        left, top = (new_w - width) // 2, (new_h - height) // 2
        return scaled.crop((left, top, left + width, top + height))
    if strategy == "none":
        # 不缩放：单轴超出画布 → 该轴居中裁剪到画布大小；未超出 → 保持原尺寸。
        box_left = max(0, (src_w - width) // 2)
        box_top = max(0, (src_h - height) // 2)
        box_w, box_h = min(src_w, width), min(src_h, height)
        if src_w > width or src_h > height:
            image = image.crop((box_left, box_top, box_left + box_w, box_top + box_h))
        canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        # 注意：不能用 canvas.paste(image, (x, y), image)——paste 的 mask 语义
        # 是按 mask 透明度**混合**两图（半透明像素会被叠淡，颜色与 alpha 同时
        # 衰减），alpha_composite 才是「src over dst」的正确合成。
        canvas.alpha_composite(image, dest=((width - box_w) // 2, (height - box_h) // 2))
        return canvas
    # fit：contain——保纵横比缩小到完整容纳，未填满区域为全透明黑。
    scale = min(width / src_w, height / src_h)
    new_w, new_h = max(1, round(src_w * scale)), max(1, round(src_h * scale))
    scaled = image.resize((new_w, new_h), resampler)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    canvas.alpha_composite(scaled, dest=((width - new_w) // 2, (height - new_h) // 2))
    return canvas

def _shift_overlay_canvas(top: Image.Image, dx: int, dy: int) -> Image.Image:
    """把画布尺寸的叠加层整体平移 (dx, dy) 像素（空出区域透明，移出部分裁掉）。

    ``Image.alpha_composite`` 的 dest/source 不允许负值，这里先按符号分拆出
    源裁剪区与目标落点再做一次 alpha 合成（straight alpha 平移不变色）。
    """
    width, height = top.size
    out = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    src_x, src_y = max(0, -dx), max(0, -dy)
    dst_x, dst_y = max(0, dx), max(0, dy)
    copy_w = min(width - src_x, width - dst_x)
    copy_h = min(height - src_y, height - dst_y)
    if copy_w <= 0 or copy_h <= 0:
        return out
    piece = top.crop((src_x, src_y, src_x + copy_w, src_y + copy_h))
    out.alpha_composite(piece, dest=(dst_x, dst_y))
    return out


def _wrap_shift_array(array: np.ndarray, shift: float, axis: int, mode: str) -> np.ndarray:
    """沿指定轴做无缝循环位移：``out[i] = in[(i − shift) mod n]``。

    - 位移取模归一化到 ``[0, n)``，负位移（向左/向上）同样成立；
    - ``mode == "nearest"``：位移四舍五入取整后纯 ``np.roll``（零插值，像素锐利）；
    - ``mode == "bilinear"``：整数部分 ``np.roll`` + 小数部分线性插值
      （``out[i] = (1−f)·in[i−k] + f·in[i−k−1]``，模 n 天然无缝，
      平移扫过的边缘不存在缝隙/接缝）。
    """
    n = array.shape[axis]
    shift_mod = shift % n
    if mode == "nearest":
        integer = int(math.floor(shift_mod + 0.5))
        return np.roll(array, integer, axis=axis)
    integer = int(math.floor(shift_mod))
    fraction = shift_mod - integer
    shifted = np.roll(array, integer, axis=axis)
    if fraction < 1e-9:
        return shifted
    shifted = shifted.astype(np.float32)
    blended = (1.0 - fraction) * shifted + fraction * np.roll(shifted, 1, axis=axis)
    return np.clip(blended, 0, 255).astype(np.uint8)

def _blend_frames(base: Image.Image, top: Image.Image, mode: str) -> Image.Image:
    """混合模式合成两帧（straight alpha，ADR-0181）。

    out_rgb = base_rgb × (1 − alpha_top) + blend(base_rgb, top_rgb) × alpha_top；
    out_alpha = base 的 Alpha（B 只按自身 Alpha 权重参与混色，不改输出透明度）。
    """
    base_arr = np.asarray(base, dtype=np.float64) / 255.0
    top_arr = np.asarray(top, dtype=np.float64) / 255.0
    a = base_arr[..., :3]
    b = top_arr[..., :3]
    if mode == "multiply":
        mixed = a * b
    elif mode == "screen":
        mixed = 1.0 - (1.0 - a) * (1.0 - b)
    elif mode == "overlay":
        mixed = np.where(a < 0.5, 2.0 * a * b, 1.0 - 2.0 * (1.0 - a) * (1.0 - b))
    elif mode == "hard_light":
        mixed = np.where(b < 0.5, 2.0 * a * b, 1.0 - 2.0 * (1.0 - a) * (1.0 - b))
    elif mode == "soft_light":
        # W3C 复合：b ≤ 0.5 用变暗分支，否则用亮分支（g 为分段的类 gamma 函数）
        g = np.where(a <= 0.25, ((16.0 * a - 12.0) * a + 4.0) * a, np.sqrt(a))
        mixed = np.where(
            b <= 0.5,
            a - (1.0 - 2.0 * b) * a * (1.0 - a),
            a + (2.0 * b - 1.0) * (g - a),
        )
    elif mode == "difference":
        mixed = np.abs(a - b)
    elif mode == "exclusion":
        mixed = a + b - 2.0 * a * b
    elif mode == "lighten":
        mixed = np.maximum(a, b)
    elif mode == "darken":
        mixed = np.minimum(a, b)
    elif mode == "plus":
        mixed = np.minimum(1.0, a + b)
    else:  # pragma: no cover - 调用前已按 BLEND_MODE.key_set 校验
        raise ValueError(f"未知混合模式：{mode}")
    alpha_top = top_arr[..., 3:4]
    out_rgb = a * (1.0 - alpha_top) + mixed * alpha_top
    out = np.concatenate([out_rgb, base_arr[..., 3:4]], axis=-1)
    return Image.fromarray(np.clip(np.round(out * 255.0), 0, 255).astype(np.uint8), "RGBA")


def gaussian_blur_sequence(workspace, imagemagick, progress, artifact: SequenceArtifact, *, sigma: float = 1.0):
    """高斯模糊（序列 → 序列）：普通低通模糊，可调半径（ADR-0181）。

    - ``sigma``（0.1–20.0，默认 1.0）：模糊半径 px（IM ``-gaussian-blur 0x<sigma>``，
      wand ``gaussian_blur(radius=0.0, sigma=sigma)``）；越大越虚。
    与「保边平滑」（Kuwahara / 双边，边缘保持）不同：本节点会糊掉边缘。
    Alpha 走 ``_wand_alpha_safe_filter`` 原样保留；帧数、尺寸不变。
    """
    sigma = float(sigma)
    if not 0.1 <= sigma <= 20.0:
        raise ValueError(f"高斯模糊：模糊半径必须在 0.1–20 之间（当前 {sigma}）")
    return _wand_alpha_safe_filter(
        workspace, imagemagick, progress, artifact,
        prefix="gaussian_blur", operation="高斯模糊",
        apply_frame=lambda frame: frame.gaussian_blur(radius=0.0, sigma=sigma),
    )


def unsharp_mask_sequence(workspace, imagemagick, progress, artifact: SequenceArtifact, *, amount: float = 100.0, radius: float = 1.0, threshold: int = 0):
    """USM 锐化（序列 → 序列）：非锐化掩模（数量 / 半径 / 阈值，ADR-0181）。

    ⚠️ 先清理画面再锐化：研究存档（源侧伪影调查 §5）实测裸锐化会放大已有过冲
    （FFmpeg unsharp 过冲 +121%）；本节点 help 已写明。

    - ``amount``（0–300 %，默认 100）：锐化强度 → IM amount = amount/100；
    - ``radius``（0.1–20.0 px，默认 1.0）：影响半径 → IM sigma；
    - ``threshold``（0–255，默认 0）：只有差异超过阈值的边缘才参与锐化。
    实现：wand ``unsharp_mask(radius=0.0, sigma=radius, amount=amount/100, threshold=threshold)``；
    Alpha 走 ``_wand_alpha_safe_filter`` 原样保留；帧数、尺寸不变。
    """
    amount = float(amount)
    radius = float(radius)
    threshold = int(threshold)
    if not 0.0 <= amount <= 300.0:
        raise ValueError(f"锐化：数量必须在 0–300 之间（当前 {amount}）")
    if not 0.1 <= radius <= 20.0:
        raise ValueError(f"锐化：半径必须在 0.1–20 之间（当前 {radius}）")
    if not 0 <= threshold <= 255:
        raise ValueError(f"锐化：阈值必须在 0–255 之间（当前 {threshold}）")
    return _wand_alpha_safe_filter(
        workspace, imagemagick, progress, artifact,
        prefix="unsharp_mask", operation="锐化",
        apply_frame=lambda frame: frame.unsharp_mask(
            radius=0.0, sigma=radius, amount=amount / 100.0, threshold=float(threshold),
        ),
    )


def high_pass_sequence(workspace, progress, artifact: SequenceArtifact, *, radius: float = 1.0):
    """高反差保留（序列 → 序列）：输出 = 128 + (原图 − 高斯模糊)（ADR-0181）。

    - ``radius``（0.1–20.0 px，默认 1.0）：高斯模糊半径——越小只留越细的细节；
    - 输出为**中灰 128 为基线**的高频细节图（PS「高反差保留」同款）；叠回原图做锐化
      需配合「序列叠加」的混合模式（叠加 / 柔光）；
    - 低通（= 高斯模糊）由「高斯模糊」节点承担，不单独建节点；
    - 只在 RGB 上运算（PIL ``ImageFilter.GaussianBlur``，radius 即标准差），
      Alpha 原样保留；帧数、尺寸不变。
    """
    radius = float(radius)
    if not 0.1 <= radius <= 20.0:
        raise ValueError(f"高反差保留：半径必须在 0.1–20 之间（当前 {radius}）")
    if not artifact.frames:
        raise ValueError("高反差保留：输入序列为空")
    output = _job_dir(workspace, "high_pass")
    total = len(artifact.frames)

    def process(index: int) -> Image.Image:
        from PIL import ImageFilter

        with Image.open(artifact.frames[index]) as image:
            rgba = image.convert("RGBA")
        rgb = rgba.convert("RGB")
        blurred = rgb.filter(ImageFilter.GaussianBlur(radius=radius))
        original_arr = np.asarray(rgb, dtype=np.int16)
        blurred_arr = np.asarray(blurred, dtype=np.int16)
        detail_arr = np.clip(128 + (original_arr - blurred_arr), 0, 255).astype(np.uint8)
        detail_img = Image.fromarray(detail_arr, "RGB").convert("RGBA")
        detail_img.putalpha(rgba.getchannel("A"))
        return detail_img

    paths = _parallel_pil_export(progress, total, output, "高反差保留", process)
    return SequenceArtifact(paths, artifact.width, artifact.height, artifact.has_alpha, str(output))


def curves_lut(points) -> np.ndarray:
    """曲线 LUT（256 级 uint8）：GIMP 式分段三次贝塞尔（Catmull-Rom 切线），允许过冲。

    与 GIMP ``app/base/curves.c`` 的 ``curves_plot_curve`` 同一构造：每段以两端控制点
    为贝塞尔端点、内控制点 x 固定在 1/3 与 2/3（x 随 t 线性），y 由相邻点弦斜率决定
    （内部点斜率 = 左右邻点弦斜率，端点用单侧弦斜率）；因此曲线**穿过所有控制点**
    且光滑，但像 GIMP / Photoshop 一样**不强制单调、允许过冲**（结果按 0–1 裁剪）。

    端点可自由移动（与 Photoshop 对齐，ADR-0185）：x 不再要求首尾正好 0 与 1，
    x < 首个控制点的样本取首个控制点的 y（暗中裁切），x > 最后控制点的样本取最后的 y。

    ``points``：归一化控制点 ``[[x, y], ...]``（x ∈ [0,1] 严格递增；y ∈ [0,1]）。
    """
    xs = np.array([float(p[0]) for p in points], dtype=np.float64)
    ys = np.array([float(p[1]) for p in points], dtype=np.float64)
    if len(xs) < 2 or np.any(np.diff(xs) <= 0) or xs[0] < 0.0 or xs[-1] > 1.0:
        raise ValueError("曲线：控制点 x 必须在 0–1 之间且严格递增（至少 2 个点）")
    if np.any(ys < 0.0) or np.any(ys > 1.0):
        raise ValueError("曲线：控制点 y 必须在 0–1 之间")
    n = len(xs)
    # 各点切线斜率（弦斜率）：内部点用左右邻点，端点用单侧
    slopes = np.zeros(n)
    for k in range(1, n - 1):
        slopes[k] = (ys[k + 1] - ys[k - 1]) / (xs[k + 1] - xs[k - 1])
    slopes[0] = (ys[1] - ys[0]) / (xs[1] - xs[0])
    slopes[-1] = (ys[-1] - ys[-2]) / (xs[-1] - xs[-2])
    samples = np.linspace(0.0, 1.0, 256)
    seg = np.clip(np.searchsorted(xs, samples, side="right") - 1, 0, n - 2)
    x0 = xs[seg]
    x3 = xs[seg + 1]
    y0 = ys[seg]
    y3 = ys[seg + 1]
    dx = x3 - x0
    # 贝塞尔内控制点的 y（x 固定 1/3、2/3 → x 随 t 线性，可用像素位置直接当 t）
    y1 = y0 + slopes[seg] * dx / 3.0
    y2 = y3 - slopes[seg + 1] * dx / 3.0
    t = np.clip((samples - x0) / dx, 0.0, 1.0)
    om = 1.0 - t
    values = om**3 * y0 + 3.0 * om**2 * t * y1 + 3.0 * om * t**2 * y2 + t**3 * y3
    # 端点外区间：取端点的 y（PS 行为：曲线外的亮度压到端点输出）
    values = np.where(samples < xs[0], ys[0], values)
    values = np.where(samples > xs[-1], ys[-1], values)
    return np.clip(np.round(values * 255.0), 0, 255).astype(np.uint8)


def curves_sequence(workspace, progress, artifact: SequenceArtifact, *, points):
    """曲线（序列 → 序列）：按控制点 LUT 重映射每帧 RGB（ADR-0181）。

    - ``points``：归一化控制点列表 ``[[x, y], ...]``（0..1，x 严格递增；端点可自由移动，
      端点外区间取端点 y，见 curves_lut）；
      恒等曲线 = ``[[0, 0], [1, 1]]``；插值用 GIMP 式分段三次贝塞尔（Catmull-Rom 切线，
      允许过冲，结果按 0–1 裁剪）成 256 级 LUT；
    - RGB 三通道共用一条曲线（v1 不做分通道），Alpha 原样保留；帧数、尺寸不变。
    """
    if not artifact.frames:
        raise ValueError("曲线：输入序列为空")
    lut = curves_lut(points)
    output = _job_dir(workspace, "curves")
    total = len(artifact.frames)

    def process(index: int) -> Image.Image:
        with Image.open(artifact.frames[index]) as image:
            rgba = image.convert("RGBA")
        array = np.asarray(rgba, dtype=np.uint8).copy()
        array[..., :3] = lut[array[..., :3]]
        return Image.fromarray(array, "RGBA")

    paths = _parallel_pil_export(progress, total, output, "曲线", process)
    return SequenceArtifact(paths, artifact.width, artifact.height, artifact.has_alpha, str(output))
