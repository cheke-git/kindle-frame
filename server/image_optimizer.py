from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from typing import Literal

from PIL import Image, ImageFilter, ImageOps

PORTRAIT_SIZE = (758, 1024)
LANDSCAPE_SIZE = (1024, 758)

PresetName = Literal["balanced", "vivid", "soft", "noir", "bright"]


@dataclass(frozen=True)
class BWPreset:
    # Classic B&W color-filter RGB channel weights (sum ~= 1.0)
    rgb_weights: tuple[float, float, float]
    # Histogram cutoff % for autocontrast (0 disables)
    cutoff: int
    # Non-linear tone curve: gamma (<1.0 lifts shadows for E-Ink, >1.0 deepens shadows)
    gamma: float
    # Smooth film S-curve blend strength (0.0 = linear, 1.0 = full smoothstep)
    scurve: float
    # Large-radius local contrast ("Clarity") strength %
    clarity_percent: int
    # Fine edge sharpening before 16-level dithering
    sharpen_radius: float
    sharpen_percent: int


PRESETS: dict[str, BWPreset] = {
    # Classic Yellow filter + gentle E-Ink shadow lift + balanced S-curve & Clarity
    "balanced": BWPreset(
        rgb_weights=(0.42, 0.50, 0.08),
        cutoff=1,
        gamma=0.92,
        scurve=0.35,
        clarity_percent=28,
        sharpen_radius=1.0,
        sharpen_percent=65,
    ),
    # Orange/Red filter (darkens blue skies, makes clouds & sun pop) + strong S-curve & Clarity
    "vivid": BWPreset(
        rgb_weights=(0.58, 0.36, 0.06),
        cutoff=1,
        gamma=0.90,
        scurve=0.60,
        clarity_percent=42,
        sharpen_radius=1.1,
        sharpen_percent=95,
    ),
    # Warm Portrait mix (flattering skin tones) + soft shadow lift + subtle curve
    "soft": BWPreset(
        rgb_weights=(0.50, 0.42, 0.08),
        cutoff=0,
        gamma=0.88,
        scurve=0.22,
        clarity_percent=16,
        sharpen_radius=0.8,
        sharpen_percent=35,
    ),
    # Deep Red filter + moody film S-curve (high-drama Leica/Tri-X print look)
    "noir": BWPreset(
        rgb_weights=(0.72, 0.28, 0.00),
        cutoff=2,
        gamma=1.06,
        scurve=0.80,
        clarity_percent=45,
        sharpen_radius=1.1,
        sharpen_percent=90,
    ),
    # Green-lifted foliage mix + strong shadow-lift gamma (rescues dark photos without clipping sky)
    "bright": BWPreset(
        rgb_weights=(0.26, 0.62, 0.12),
        cutoff=1,
        gamma=0.76,
        scurve=0.30,
        clarity_percent=25,
        sharpen_radius=1.0,
        sharpen_percent=55,
    ),
}


def _build_tone_curve_lut(gamma: float, scurve: float) -> list[int]:
    """Build a 256-entry non-linear luminosity LUT combining gamma and a film S-curve."""
    lut: list[int] = []
    for i in range(256):
        x = i / 255.0
        # 1. Gamma curve (pins 0 and 1, lifts or deepens shadows cleanly)
        x = x ** gamma
        # 2. Smoothstep film S-curve blend for midtone punch while protecting highlights/shadows
        if scurve > 0.0:
            s = x * x * (3.0 - 2.0 * x)
            x = x * (1.0 - scurve) + s * scurve
        lut.append(max(0, min(255, round(x * 255.0))))
    return lut


_PRESET_LUTS: dict[str, list[int]] = {
    name: _build_tone_curve_lut(p.gamma, p.scurve)
    for name, p in PRESETS.items()
}


def _build_16_level_grayscale_palette() -> Image.Image:
    """Create a 16-level E-Ink grayscale palette image for Floyd-Steinberg dithering."""
    palette_img = Image.new("P", (1, 1))
    palette_data: list[int] = []
    for level in range(16):
        val = round(level * 255 / 15)
        palette_data.extend([val, val, val])
    palette_data.extend([0] * (256 * 3 - len(palette_data)))
    palette_img.putpalette(palette_data)
    return palette_img


_EINK_PALETTE = _build_16_level_grayscale_palette()


@dataclass(frozen=True)
class OptimizedPhoto:
    png_bytes: bytes
    sha256: str
    natural_orientation: Literal["portrait", "landscape"]


def _apply_preset_and_dither(
    raw_bytes: bytes,
    preset: str = "balanced",
    rotate_landscape_for_fb: bool = True,
) -> tuple[bytes, Literal["portrait", "landscape"]]:
    if preset not in PRESETS:
        raise ValueError(f"Unknown preset '{preset}'. Choose from: {', '.join(PRESETS)}")
    p = PRESETS[preset]

    with Image.open(io.BytesIO(raw_bytes)) as img:
        oriented = ImageOps.exif_transpose(img).convert("RGB")
        is_landscape = oriented.width > oriented.height
        target_size = LANDSCAPE_SIZE if is_landscape else PORTRAIT_SIZE

        fitted = ImageOps.fit(
            oriented,
            target_size,
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.5),
        )

        # 1. Color-filter RGB channel mix -> grayscale
        r_w, g_w, b_w = p.rgb_weights
        gray = fitted.convert("L", matrix=(r_w, g_w, b_w, 0.0))

        # 2. Gentle histogram stretch
        if p.cutoff > 0:
            gray = ImageOps.autocontrast(gray, cutoff=p.cutoff)

        # 3. Non-linear luminosity tone curve (E-Ink gamma + film S-curve LUT)
        gray = gray.point(_PRESET_LUTS[preset])

        # 4. Local contrast ("Clarity") for 3D tonal pop
        if p.clarity_percent > 0:
            gray = gray.filter(
                ImageFilter.UnsharpMask(radius=16, percent=p.clarity_percent, threshold=0)
            )

        # 5. Fine detail sharpen right before 16-level dithering
        if p.sharpen_percent > 0:
            gray = gray.filter(
                ImageFilter.UnsharpMask(
                    radius=p.sharpen_radius,
                    percent=p.sharpen_percent,
                    threshold=3,
                )
            )

        # 6. Exact 16-level E-Ink Floyd-Steinberg dithering
        dithered = gray.convert("RGB").quantize(
            palette=_EINK_PALETTE,
            dither=Image.Dither.FLOYDSTEINBERG,
        )
        out_img = dithered.convert("L")
        if is_landscape and rotate_landscape_for_fb:
            out_img = out_img.transpose(Image.Transpose.ROTATE_270)

        buf = io.BytesIO()
        out_img.save(buf, format="PNG", optimize=True)
        return buf.getvalue(), ("landscape" if is_landscape else "portrait")


def optimize_photo_for_pw2(raw_bytes: bytes, preset: str = "balanced") -> OptimizedPhoto:
    """Decode raw image bytes and generate a single 758x1024 PW2 E-Ink PNG + sha256."""
    png_bytes, natural_orientation = _apply_preset_and_dither(
        raw_bytes,
        preset=preset,
        rotate_landscape_for_fb=True,
    )
    sha256 = hashlib.sha256(png_bytes).hexdigest()
    return OptimizedPhoto(
        png_bytes=png_bytes,
        sha256=sha256,
        natural_orientation=natural_orientation,
    )


def preview_photo_for_pw2(raw_bytes: bytes, preset: str = "balanced") -> bytes:
    """Render an upright (non-rotated) 16-level E-Ink preview PNG for the web UI."""
    png_bytes, _ = _apply_preset_and_dither(
        raw_bytes,
        preset=preset,
        rotate_landscape_for_fb=False,
    )
    return png_bytes
