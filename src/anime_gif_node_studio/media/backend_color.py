"""MediaBackend 颜色处理 mixin：亮度/饱和度/色相、二值化/灰度/对比度/反相、超级键。"""

from __future__ import annotations

from PIL import Image, ImageEnhance
import numpy as np

from ..core.domain import SequenceArtifact


class MediaBackendColorMixin:
    """颜色处理（MediaBackend 的一部分）。"""

    def adjust_color(
        self, artifact: SequenceArtifact, brightness: float = 0, saturation: float = 0, hue: float = 0
    ) -> SequenceArtifact:
        output = self._job_dir("color")
        total = len(artifact.frames)
        brightness, saturation, hue = float(brightness), float(saturation), float(hue)

        def process(index: int) -> Image.Image:
            image = Image.open(artifact.frames[index]).convert("RGBA")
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
            return rgba

        paths = self._parallel_pil_export(total, output, "色彩调整", process)
        return SequenceArtifact(paths, artifact.width, artifact.height, True, str(output))



    def binarize_sequence(self, artifact: SequenceArtifact, threshold: int) -> SequenceArtifact:
        """二值化（序列 → 序列）：转灰度后按阈值二值化，输出只有黑/白两色。

        ``threshold`` 0–255：像素值 < 阈值 → 黑 (0,0,0)，≥ 阈值 → 白 (255,255,255)。
        只作用于 RGB，Alpha 原样保留。
        """
        threshold = int(threshold)
        if not 0 <= threshold <= 255:
            raise ValueError(f"二值化阈值必须在 0–255 之间（当前 {threshold}）")
        output = self._job_dir("binarize")
        total = len(artifact.frames)

        def process(index: int) -> Image.Image:
            with Image.open(artifact.frames[index]) as image:
                rgba = image.convert("RGBA")
                alpha = rgba.getchannel("A")
                gray = rgba.convert("L")
                binary = gray.point(lambda value: 255 if value >= threshold else 0)
                return Image.merge("RGBA", (binary, binary, binary, alpha))

        paths = self._parallel_pil_export(total, output, "二值化", process)
        return SequenceArtifact(paths, artifact.width, artifact.height, artifact.has_alpha, str(output))



    def grayscale_sequence(self, artifact: SequenceArtifact) -> SequenceArtifact:
        """灰度化（序列 → 序列）：RGB 转灰度（R==G==B），Alpha 原样保留。"""
        output = self._job_dir("gray")
        total = len(artifact.frames)

        def process(index: int) -> Image.Image:
            with Image.open(artifact.frames[index]) as image:
                rgba = image.convert("RGBA")
                alpha = rgba.getchannel("A")
                gray = rgba.convert("L")
                return Image.merge("RGBA", (gray, gray, gray, alpha))

        paths = self._parallel_pil_export(total, output, "灰度化", process)
        return SequenceArtifact(paths, artifact.width, artifact.height, artifact.has_alpha, str(output))



    def contrast_sequence(self, artifact: SequenceArtifact, amount: float) -> SequenceArtifact:
        """对比度调整（序列 → 序列）：PIL ImageEnhance.Contrast。

        ``amount`` 为百分比增量（-100..100）：0 = 不变，正值增强、负值减弱。
        只作用于 RGB，Alpha 原样保留。
        """
        output = self._job_dir("contrast")
        total = len(artifact.frames)
        factor = max(0, 1 + float(amount) / 100)

        def process(index: int) -> Image.Image:
            with Image.open(artifact.frames[index]) as image:
                rgba = image.convert("RGBA")
                alpha = rgba.getchannel("A")
                rgb = rgba.convert("RGB")
                rgb = ImageEnhance.Contrast(rgb).enhance(factor)
                return Image.merge("RGBA", (*rgb.split(), alpha))

        paths = self._parallel_pil_export(total, output, "对比度调整", process)
        return SequenceArtifact(paths, artifact.width, artifact.height, artifact.has_alpha, str(output))



    def invert_sequence(self, artifact: SequenceArtifact) -> SequenceArtifact:
        """反相（序列 → 序列）：RGB 各通道取反（255 - 原值），Alpha 原样保留。

        与灰度化/对比度同一语义：只作用于 RGB（``PIL.ImageOps.invert``），
        不处理 Alpha 通道（透明像素仍是透明像素，只是颜色反转）。
        """
        from PIL import ImageOps

        output = self._job_dir("invert")
        total = len(artifact.frames)

        def process(index: int) -> Image.Image:
            with Image.open(artifact.frames[index]) as image:
                rgba = image.convert("RGBA")
                alpha = rgba.getchannel("A")
                rgb = rgba.convert("RGB")
                rgb = ImageOps.invert(rgb)
                return Image.merge("RGBA", (*rgb.split(), alpha))

        paths = self._parallel_pil_export(total, output, "反相", process)
        return SequenceArtifact(paths, artifact.width, artifact.height, artifact.has_alpha, str(output))



    def color_key_sequence(
        self,
        artifact: SequenceArtifact,
        key_color: tuple[int, int, int],
        edge_strength: float,
    ) -> SequenceArtifact:
        """超级键（颜色键抠像，序列 → 序列）：按用户选取的背景色把相近像素变为透明。

        - ``key_color``：RGB 三元组（如 (0, 255, 0) 绿幕）；
        - ``edge_strength``：边缘处理强弱（0..100 百分数）：
          * 0% = 硬边二值抠像——与背景色归一化距离 ≤ 0.25 的像素完全透明，
            其余完全保留（PR 颜色键式硬切）；
          * 100% = 大范围柔和过渡——过渡带宽度 0.5（归一化距离），
            距背景色越近越透明（羽化边缘，PR 超级键式）；
          * 中间值线性插值过渡带宽度。

        距离度量 = RGB 欧氏距离归一化（除以 √3·255 → 0..1）。
        输出 RGB 保持原值；``alpha = 原 alpha × 键控系数``（只减不增，
        原本透明的像素保持透明；非键出像素保留原 alpha）。
        numpy 向量化逐帧计算（依赖 numpy 2.x，2026-08 新增）。
        """
        key_r, key_g, key_b = (int(channel) for channel in key_color)
        strength = max(0.0, min(100.0, float(edge_strength)))
        # 键控中心阈值（归一化距离 0..1）：距离 ≤ center 的像素完全键出。
        center = 0.25
        # 过渡带宽度随边缘处理强弱线性扩展（0% → 0，100% → 0.5）。
        band = strength / 100.0 * 0.5
        inner = center - band / 2.0
        outer = center + band / 2.0
        key = np.array((key_r, key_g, key_b), dtype=np.float32)
        output = self._job_dir("key")
        total = len(artifact.frames)

        def process(index: int) -> Image.Image:
            with Image.open(artifact.frames[index]) as image:
                rgba = np.asarray(image.convert("RGBA"))  # uint8 (h, w, 4)
            diff = rgba[..., :3].astype(np.float32) - key
            distance = np.sqrt((diff * diff).sum(axis=2) / 3.0) / 255.0
            if outer > inner:
                factor = np.clip((distance - inner) / (outer - inner), 0.0, 1.0)
            else:
                # 0% 硬边：距离 ≤ 阈值全键出，其余全保留（二值）。
                factor = (distance <= inner).astype(np.float32)
            out = rgba.copy()
            # 只减不增：键控系数 1 = 完全透明、0 = 保留原 alpha。
            out[..., 3] = np.round(rgba[..., 3] * (1.0 - factor)).astype(np.uint8)
            return Image.fromarray(out, "RGBA")

        paths = self._parallel_pil_export(total, output, "超级键", process)
        return SequenceArtifact(paths, artifact.width, artifact.height, True, str(output))
