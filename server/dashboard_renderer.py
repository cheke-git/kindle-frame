from __future__ import annotations

import io
import math
import textwrap
from datetime import datetime
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFont

from .models import FrameConfig, Note, WeatherInfo
from .weather import WeatherForecast

WIDTH = 758
HEIGHT = 1024

# Palette (16-level E-Ink friendly grays)
WHITE = 255
BG_CARD = 242
BORDER_LIGHT = 187
BORDER_DARK = 34
TEXT_MUTED = 102
TEXT_INK = 17
BLACK = 0

_FONTS_DIR = Path(__file__).resolve().parent / "fonts"

_FONT_CANDIDATES_BOLD = [
    str(_FONTS_DIR / "DejaVuSans-Bold.ttf"),
    "C:/Windows/Fonts/segoeuib.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]

_FONT_CANDIDATES_REGULAR = [
    str(_FONTS_DIR / "DejaVuSans.ttf"),
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
]


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = _FONT_CANDIDATES_BOLD if bold else _FONT_CANDIDATES_REGULAR
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def _draw_centered_text(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill: int = TEXT_INK,
    y_offset: int = 0,
) -> None:
    x0, y0, x1, y1 = box
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    tx = x0 + (x1 - x0 - tw) // 2 - bbox[0]
    ty = y0 + (y1 - y0 - th) // 2 - bbox[1] + y_offset
    draw.text((tx, ty), text, font=font, fill=fill)


def _draw_button(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    label: str,
    sublabel: Optional[str] = None,
    primary: bool = False,
    font_main=None,
    font_sub=None,
) -> None:
    fill = BLACK if primary else WHITE
    outline = BLACK if primary else BORDER_DARK
    text_color = WHITE if primary else TEXT_INK
    sub_color = 204 if primary else TEXT_MUTED

    draw.rounded_rectangle(box, radius=16, fill=fill, outline=outline, width=2)
    if sublabel:
        _draw_centered_text(draw, box, label, font_main, fill=text_color, y_offset=-12)
        _draw_centered_text(draw, box, sublabel, font_sub, fill=sub_color, y_offset=16)
    else:
        _draw_centered_text(draw, box, label, font_main, fill=text_color)


def _wrap_with_ellipsis(text: str, width: int, max_lines: int) -> list[str]:
    """Wrap text to at most max_lines, appending an ellipsis if truncated."""
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return []
    lines = textwrap.wrap(cleaned, width=width)
    if len(lines) <= max_lines:
        return lines
    kept = lines[:max_lines]
    last = kept[-1]
    if len(last) >= width:
        last = last[: max(1, width - 1)].rstrip()
    kept[-1] = last.rstrip(".,;: ") + "…"
    return kept


def render_dashboard_png(
    config: FrameConfig,
    weather: WeatherInfo,
    latest_note: Optional[Note],
    battery_pct: str = "--",
    charging: bool = False,
    sync_status: str = "Synced",
    last_sync: str = "--:--",
    now_time: Optional[str] = None,
    now_date: Optional[str] = None,
    unread_count: int = 0,
    total_notes: int = 0,
) -> bytes:
    """Render a crisp, modern 758x1024 grayscale E-Ink Dashboard PNG."""
    img = Image.new("L", (WIDTH, HEIGHT), WHITE)
    draw = ImageDraw.Draw(img)

    f_title = _load_font(30, bold=True)
    f_badge = _load_font(18, bold=True)
    f_label = _load_font(16, bold=True)
    f_big = _load_font(44, bold=True)
    f_med = _load_font(24, bold=True)
    f_body = _load_font(22, bold=False)
    f_small = _load_font(18, bold=False)
    f_btn = _load_font(22, bold=True)
    f_btn_sub = _load_font(16, bold=False)
    f_timer = _load_font(34, bold=True)

    now = datetime.now()
    if not now_time:
        now_time = now.strftime("%H:%M") if config.timeFormat == "24h" else now.strftime("%I:%M %p").lstrip("0")
    if not now_date:
        now_date = now.strftime("%a, %b %d, %Y")

    # Top Header Bar
    draw.text((32, 28), "Kindle Frame", font=f_title, fill=TEXT_INK)
    badge_text = sync_status
    bb = draw.textbbox((0, 0), badge_text, font=f_badge)
    bw = (bb[2] - bb[0]) + 28
    badge_box = (WIDTH - 32 - bw, 30, WIDTH - 32, 66)
    draw.rounded_rectangle(badge_box, radius=18, fill=BG_CARD, outline=BORDER_LIGHT, width=2)
    _draw_centered_text(draw, badge_box, badge_text, f_badge, fill=TEXT_INK)
    draw.line((32, 82, WIDTH - 32, 82), fill=BORDER_LIGHT, width=2)

    # Row 1: Time & Battery Cards (y: 100..235)
    dw = config.dashboardWidgets
    if dw.time:
        box = (32, 100, 368, 235) if dw.battery else (32, 100, WIDTH - 32, 235)
        draw.rounded_rectangle(box, radius=18, fill=BG_CARD, outline=BORDER_LIGHT, width=2)
        draw.text((box[0] + 20, box[1] + 14), "TIME", font=f_label, fill=TEXT_MUTED)
        draw.text((box[0] + 20, box[1] + 40), now_time, font=f_big, fill=TEXT_INK)
        draw.text((box[0] + 20, box[1] + 98), now_date, font=f_small, fill=TEXT_MUTED)

    if dw.battery:
        box = (390, 100, WIDTH - 32, 235) if dw.time else (32, 100, WIDTH - 32, 235)
        draw.rounded_rectangle(box, radius=18, fill=BG_CARD, outline=BORDER_LIGHT, width=2)
        draw.text((box[0] + 20, box[1] + 14), "BATTERY", font=f_label, fill=TEXT_MUTED)
        bat_label = f"{battery_pct}%"
        draw.text((box[0] + 20, box[1] + 40), bat_label, font=f_big, fill=TEXT_INK)
        # Draw simple battery icon on right side of card
        bx, by = box[2] - 86, box[1] + 52
        draw.rounded_rectangle((bx, by, bx + 56, by + 28), radius=5, fill=WHITE, outline=TEXT_INK, width=2)
        draw.rectangle((bx + 56, by + 8, bx + 62, by + 20), fill=TEXT_INK)
        try:
            pct_num = max(0, min(100, int(battery_pct)))
            fill_w = int(48 * pct_num / 100)
            if fill_w > 0:
                draw.rectangle((bx + 4, by + 4, bx + 4 + fill_w, by + 24), fill=TEXT_INK)
        except ValueError:
            pass
        sub = f"{'Charging · ' if charging else ''}Synced {last_sync}"
        draw.text((box[0] + 20, box[1] + 98), sub, font=f_small, fill=TEXT_MUTED)

    # Row 2: Weather Card (y: 255..370 — tappable for 10-day multi-city forecast!)
    if dw.weather:
        wbox = (32, 255, WIDTH - 32, 370)
        draw.rounded_rectangle(wbox, radius=18, fill=BG_CARD, outline=BORDER_LIGHT, width=2)
        loc_title = f"WEATHER · {weather.location.upper()}" if weather.location else "WEATHER"
        draw.text((52, 269), loc_title[:34], font=f_label, fill=TEXT_MUTED)

        w_hint = "10-day →"
        whb = draw.textbbox((0, 0), w_hint, font=f_label)
        draw.text((WIDTH - 52 - (whb[2] - whb[0]), 269), w_hint, font=f_label, fill=TEXT_INK)

        temp_val = weather.tempC if config.tempUnit == "C" else weather.tempF
        high_val = weather.highC if config.tempUnit == "C" else weather.highF
        low_val = weather.lowC if config.tempUnit == "C" else weather.lowF
        if temp_val is not None:
            temp_str = f"{temp_val}°{config.tempUnit}"
            draw.text((52, 296), temp_str, font=f_big, fill=TEXT_INK)
            draw.text((210, 302), weather.condition, font=f_med, fill=TEXT_INK)
            if high_val is not None and low_val is not None:
                draw.text((210, 334), f"High {high_val}°  ·  Low {low_val}°", font=f_small, fill=TEXT_MUTED)
        else:
            draw.text((52, 304), "Weather unavailable (tap to retry)", font=f_body, fill=TEXT_MUTED)

    # Row 3: Messages / Latest Unread Note Card (y: 390..515 — tappable to open Messages!)
    if dw.notes:
        nbox = (32, 390, WIDTH - 32, 515)
        draw.rounded_rectangle(nbox, radius=18, fill=WHITE, outline=BORDER_DARK, width=2)
        draw.rectangle((46, 408, 52, 497), fill=BLACK if unread_count > 0 else BORDER_LIGHT)
        draw.text((66, 402), "MESSAGES", font=f_label, fill=TEXT_MUTED)

        # Unread pill badge next to MESSAGES
        if unread_count > 0:
            pill_txt = f"{unread_count} unread"
            p_bb = draw.textbbox((0, 0), pill_txt, font=f_label)
            pw = (p_bb[2] - p_bb[0]) + 18
            pbox = (176, 398, 176 + pw, 422)
            draw.rounded_rectangle(pbox, radius=11, fill=BLACK)
            _draw_centered_text(draw, pbox, pill_txt, f_label, fill=WHITE)
        else:
            pill_txt = "All read" if total_notes > 0 else "No messages"
            p_bb = draw.textbbox((0, 0), pill_txt, font=f_label)
            pw = (p_bb[2] - p_bb[0]) + 18
            pbox = (176, 398, 176 + pw, 422)
            draw.rounded_rectangle(pbox, radius=11, fill=BG_CARD, outline=BORDER_LIGHT, width=1)
            _draw_centered_text(draw, pbox, pill_txt, f_label, fill=TEXT_MUTED)

        tap_hint = "Tap to open →"
        hb = draw.textbbox((0, 0), tap_hint, font=f_label)
        draw.text((WIDTH - 52 - (hb[2] - hb[0]), 402), tap_hint, font=f_label, fill=TEXT_INK)

        if latest_note and latest_note.text:
            wrapped = _wrap_with_ellipsis(latest_note.text, width=48, max_lines=2)
            y_text = 428
            for line in wrapped:
                draw.text((66, y_text), line, font=f_body, fill=TEXT_INK)
                y_text += 25
            stamp = latest_note.createdAt[:16].replace("T", " ")
            draw.text((66, 486), f"— {latest_note.author} · {stamp}", font=f_small, fill=TEXT_MUTED)
        elif total_notes > 0:
            draw.text((66, 446), "All caught up. Tap here to view message history.", font=f_small, fill=TEXT_MUTED)
        else:
            draw.text((66, 446), "No messages yet. Post one from the web control panel.", font=f_small, fill=TEXT_MUTED)

    # Row 4..7: Photo Controls (exact pixel hitboxes synced with dashboard.sh)
    if dw.photoControls:
        mode_lbl = "Sequential" if config.photoMode == "sequential" else "Random"
        ori_lbl = "Landscape" if config.orientation == "landscape" else "Portrait"
        ov_lbl = "On" if config.showPhotoOverlay else "Off"
        timer_lbl = f"{config.refreshTimer.hours:02d}:{config.refreshTimer.minutes:02d}"

        # Row 1 (y: 540..625)
        _draw_button(draw, (32, 540, 368, 625), "Next Photo →", font_main=f_btn)
        _draw_button(draw, (390, 540, 726, 625), f"Order: {mode_lbl}", "Tap to switch", font_main=f_btn, font_sub=f_btn_sub)

        # Row 2 (y: 645..730)
        _draw_button(draw, (32, 645, 368, 730), f"Orientation: {ori_lbl}", "Tap to flip", font_main=f_btn, font_sub=f_btn_sub)
        _draw_button(draw, (390, 645, 726, 730), f"Photo Overlay: {ov_lbl}", "Notes · Weather · Date", font_main=f_btn, font_sub=f_btn_sub)

        # Row 3 (y: 750..835): Refresh Timer HH:MM
        _draw_button(draw, (32, 750, 145, 835), "−1h", font_main=f_btn)
        _draw_button(draw, (155, 750, 268, 835), "+1h", font_main=f_btn)
        tbox = (278, 750, 480, 835)
        draw.rounded_rectangle(tbox, radius=16, fill=BG_CARD, outline=BORDER_LIGHT, width=2)
        _draw_centered_text(draw, tbox, timer_lbl, f_timer, fill=TEXT_INK, y_offset=-10)
        _draw_centered_text(draw, tbox, "REFRESH (HH:MM)", f_label, fill=TEXT_MUTED, y_offset=22)
        _draw_button(draw, (490, 750, 603, 835), "−15m", font_main=f_btn)
        _draw_button(draw, (613, 750, 726, 835), "+15m", font_main=f_btn)

        # Row 4 (y: 855..945)
        _draw_button(draw, (32, 855, 368, 945), "Sync Now", font_main=f_btn)
        _draw_button(draw, (390, 855, 726, 945), "Back to Photo", primary=True, font_main=f_btn)
    else:
        _draw_button(draw, (390, 855, 726, 945), "Back to Photo", primary=True, font_main=f_btn)

    # Footer hint
    _draw_centered_text(
        draw,
        (32, 965, WIDTH - 32, 1005),
        f"Returns to photo automatically after {config.idleSleepSeconds}s idle",
        f_small,
        fill=TEXT_MUTED,
    )

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _fit_font(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    start_size: int,
    min_size: int = 18,
    bold: bool = True,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for size in range(start_size, min_size - 1, -2):
        font = _load_font(size, bold=bold)
        bb = draw.textbbox((0, 0), text, font=font)
        if (bb[2] - bb[0]) <= max_width:
            return font
    return _load_font(min_size, bold=bold)


def get_overlay_geometry(
    config: FrameConfig,
    weather: WeatherInfo,
    latest_note: Optional[Note] = None,
    caption: str = "",
) -> tuple[bool, int, int, int, int]:
    """Return (has_overlay, width, height, x, y) for the edge-to-edge bottom black bar."""
    if not config.showPhotoOverlay:
        return (False, 0, 0, 0, 0)

    has_date = config.photoOverlay.date
    temp_val = weather.tempC if config.tempUnit == "C" else weather.tempF
    has_weather = config.photoOverlay.weather and (temp_val is not None)
    has_meta = has_date or has_weather
    has_caption = bool(caption.strip())

    if not has_meta and not has_caption:
        return (False, 0, 0, 0, 0)

    if has_meta and has_caption:
        bar_h = 106
    elif has_meta:
        bar_h = 74
    else:
        bar_h = 48

    if config.orientation == "landscape":
        return (True, bar_h, 1024, 0, 0)

    return (True, WIDTH, bar_h, 0, HEIGHT - bar_h)


def render_overlay_png(
    config: FrameConfig,
    weather: WeatherInfo,
    latest_note: Optional[Note] = None,
    now_date: Optional[str] = None,
    unread_count: int = 0,
    caption: str = "",
) -> Optional[bytes]:
    """Render an edge-to-edge solid black bottom bar with optional 1-line caption above Date | Weather."""
    has_overlay, out_w, out_h, _, _ = get_overlay_geometry(config, weather, latest_note, caption=caption)
    if not has_overlay:
        return None

    is_landscape = config.orientation == "landscape"
    bar_w, bar_h = (out_h, out_w) if is_landscape else (out_w, out_h)

    has_date = config.photoOverlay.date
    temp_val = weather.tempC if config.tempUnit == "C" else weather.tempF
    high_val = weather.highC if config.tempUnit == "C" else weather.highF
    low_val = weather.lowC if config.tempUnit == "C" else weather.lowF
    has_weather = config.photoOverlay.weather and (temp_val is not None)
    has_meta = has_date or has_weather
    clean_cap = " ".join(caption.strip().split())
    has_caption = bool(clean_cap)

    img = Image.new("L", (bar_w, bar_h), BLACK)
    draw = ImageDraw.Draw(img)

    y_meta_top = 0
    if has_caption:
        cap_lines = _wrap_with_ellipsis(clean_cap, width=68 if is_landscape else 50, max_lines=1)
        cap_text = cap_lines[0] if cap_lines else clean_cap
        f_cap = _fit_font(draw, cap_text, bar_w - 36, start_size=22, min_size=15, bold=False)
        cap_h = 38 if has_meta else bar_h
        _draw_centered_text(draw, (18, 4 if has_meta else 0, bar_w - 18, cap_h), cap_text, f_cap, fill=215)
        y_meta_top = cap_h - 2

    if has_meta:
        parts: list[str] = []
        if has_date:
            date_str = now_date or datetime.now().strftime("%a · %b %d")
            parts.append(date_str)
        if has_weather:
            w_str = f"{temp_val}°{config.tempUnit} {weather.condition}"
            if high_val is not None and low_val is not None:
                w_str += f"  {high_val}↑ {low_val}↓"
            parts.append(w_str)

        meta_text = "  |  ".join(parts)
        f_meta = _fit_font(draw, meta_text, bar_w - 36, start_size=36, min_size=22, bold=True)
        _draw_centered_text(draw, (18, y_meta_top, bar_w - 18, bar_h), meta_text, f_meta, fill=WHITE)

    if is_landscape:
        img = img.transpose(Image.Transpose.ROTATE_270)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def get_note_card_geometry(
    config: FrameConfig,
    latest_note: Optional[Note],
) -> tuple[bool, int, int, int, int]:
    """Return (has_card, width, height, x, y) for the centered floating unread message card."""
    if not config.showPhotoOverlay or not config.photoOverlay.notes:
        return (False, 0, 0, 0, 0)
    if latest_note is None or not latest_note.text.strip():
        return (False, 0, 0, 0, 0)

    if config.orientation == "landscape":
        # Upright 800x192 rotated 90 deg CW -> 192x800 centered on 758x1024 framebuffer
        card_w, card_h = 192, 800
        return (True, card_w, card_h, (WIDTH - card_w) // 2, (HEIGHT - card_h) // 2)

    card_w, card_h = 686, 192
    return (True, card_w, card_h, (WIDTH - card_w) // 2, (HEIGHT - card_h) // 2)


def render_note_card_png(
    config: FrameConfig,
    latest_note: Optional[Note],
    unread_count: int = 1,
) -> Optional[bytes]:
    """Render a bold, unmistakable centered unread message card over the middle of the photo."""
    has_card, out_w, out_h, _, _ = get_note_card_geometry(config, latest_note)
    if not has_card or latest_note is None:
        return None

    is_landscape = config.orientation == "landscape"
    card_w, card_h = (out_h, out_w) if is_landscape else (out_w, out_h)

    img = Image.new("L", (card_w, card_h), BLACK)
    draw = ImageDraw.Draw(img)

    # Crisp double border (white outer rim + black card) so it pops cleanly over dark OR light photos
    draw.rectangle((0, 0, card_w - 1, card_h - 1), fill=BLACK, outline=WHITE, width=4)
    draw.rectangle((6, 6, card_w - 7, card_h - 7), fill=BLACK, outline=136, width=1)

    f_hdr = _load_font(17, bold=True)
    f_badge = _load_font(19, bold=True)
    f_sig = _load_font(20, bold=False)

    more_unread = max(0, unread_count - 1)
    draw.text((26, 18), "NEW MESSAGE", font=f_hdr, fill=204)

    if more_unread > 0:
        badge_str = f"+{more_unread} more"
        bb = draw.textbbox((0, 0), badge_str, font=f_badge)
        bw = (bb[2] - bb[0]) + 26
        bbox = (card_w - 22 - bw, 14, card_w - 22, 46)
        draw.rounded_rectangle(bbox, radius=16, fill=WHITE)
        _draw_centered_text(draw, bbox, badge_str, f_badge, fill=BLACK)

    draw.line((24, 52, card_w - 24, 52), fill=85, width=1)

    # Centered 2-line message with ellipsis
    wrap_chars = 44 if is_landscape else 34
    wrapped = _wrap_with_ellipsis(latest_note.text, width=wrap_chars, max_lines=2)
    f_body = _load_font(30 if len(wrapped) == 1 else 26, bold=True)

    ny = 78 if len(wrapped) == 1 else 62
    for line in wrapped:
        _draw_centered_text(draw, (24, ny, card_w - 24, ny + 34), line, f_body, fill=WHITE)
        ny += 34

    stamp = latest_note.createdAt[:16].replace("T", " ")
    sig = f"— {latest_note.author} · {stamp}"
    _draw_centered_text(draw, (24, card_h - 42, card_w - 24, card_h - 12), sig, f_sig, fill=204)

    if is_landscape:
        img = img.transpose(Image.Transpose.ROTATE_270)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


MESSAGES_PER_PAGE = 3


def render_messages_png(
    notes: list[Note],
    page: int = 0,
    sync_status: str = "Synced",
) -> bytes:
    """Render the dedicated 758x1024 Messages screen (3 cards/page with Mark Read/Unread)."""
    img = Image.new("L", (WIDTH, HEIGHT), WHITE)
    draw = ImageDraw.Draw(img)

    f_title = _load_font(30, bold=True)
    f_badge = _load_font(18, bold=True)
    f_author = _load_font(20, bold=True)
    f_body = _load_font(21, bold=False)
    f_btn = _load_font(20, bold=True)
    f_small = _load_font(18, bold=False)

    unread_count = sum(1 for n in notes if not n.read)
    total_pages = max(1, (len(notes) + MESSAGES_PER_PAGE - 1) // MESSAGES_PER_PAGE)
    page = max(0, min(page, total_pages - 1))

    # Top Header Bar
    draw.text((32, 28), "Messages", font=f_title, fill=TEXT_INK)
    pill_txt = f"{unread_count} unread" if unread_count > 0 else "All read"
    bb = draw.textbbox((0, 0), pill_txt, font=f_badge)
    pw = (bb[2] - bb[0]) + 28
    pbox = (WIDTH - 32 - pw, 30, WIDTH - 32, 66)
    draw.rounded_rectangle(
        pbox,
        radius=18,
        fill=BLACK if unread_count > 0 else BG_CARD,
        outline=BLACK if unread_count > 0 else BORDER_LIGHT,
        width=2,
    )
    _draw_centered_text(draw, pbox, pill_txt, f_badge, fill=WHITE if unread_count > 0 else TEXT_INK)
    draw.line((32, 82, WIDTH - 32, 82), fill=BORDER_LIGHT, width=2)

    start = page * MESSAGES_PER_PAGE
    visible = notes[start : start + MESSAGES_PER_PAGE]

    if not visible:
        _draw_centered_text(
            draw,
            (32, 220, WIDTH - 32, 420),
            "No messages yet.\nPost a note from the web control panel.",
            f_body,
            fill=TEXT_MUTED,
        )
    else:
        for idx, note in enumerate(visible):
            y0 = 100 + idx * 222
            y1 = y0 + 206
            card = (32, y0, WIDTH - 32, y1)
            is_unread = not note.read
            draw.rounded_rectangle(
                card,
                radius=16,
                fill=WHITE if is_unread else BG_CARD,
                outline=BLACK if is_unread else BORDER_LIGHT,
                width=3 if is_unread else 2,
            )

            # Unread dot (solid black) vs Read dot (hollow ring)
            dot_box = (52, y0 + 24, 68, y0 + 40)
            if is_unread:
                draw.ellipse(dot_box, fill=BLACK)
            else:
                draw.ellipse(dot_box, fill=BG_CARD, outline=TEXT_MUTED, width=2)

            stamp = note.createdAt[:16].replace("T", " ")
            draw.text((82, y0 + 18), f"{note.author} · {stamp}", font=f_author, fill=TEXT_INK if is_unread else TEXT_MUTED)

            # Right-side Mark Read / Mark Unread toggle button (x: 530..708, y: y0+14..y0+60)
            btn_box = (530, y0 + 14, WIDTH - 48, y0 + 60)
            if is_unread:
                draw.rounded_rectangle(btn_box, radius=12, fill=BLACK)
                _draw_centered_text(draw, btn_box, "Mark Read", f_badge, fill=WHITE)
            else:
                draw.rounded_rectangle(btn_box, radius=12, fill=WHITE, outline=BORDER_DARK, width=2)
                _draw_centered_text(draw, btn_box, "Unread", f_badge, fill=TEXT_INK)

            # Note body (up to 4 lines with ellipsis)
            wrapped = _wrap_with_ellipsis(note.text, width=52, max_lines=4)
            by = y0 + 72
            for line in wrapped:
                draw.text((52, by), line, font=f_body, fill=TEXT_INK if is_unread else TEXT_MUTED)
                by += 30

    # Pagination row (y: 778..840)
    prev_box = (32, 778, 220, 840)
    next_box = (538, 778, 726, 840)
    if page > 0:
        _draw_button(draw, prev_box, "← Prev", font_main=f_btn)
    else:
        draw.rounded_rectangle(prev_box, radius=16, fill=BG_CARD, outline=BORDER_LIGHT, width=1)
        _draw_centered_text(draw, prev_box, "← Prev", f_btn, fill=BORDER_LIGHT)

    _draw_centered_text(
        draw,
        (230, 778, 528, 840),
        f"Page {page + 1} of {total_pages}",
        f_small,
        fill=TEXT_MUTED,
    )

    if page < total_pages - 1:
        _draw_button(draw, next_box, "Next →", font_main=f_btn)
    else:
        draw.rounded_rectangle(next_box, radius=16, fill=BG_CARD, outline=BORDER_LIGHT, width=1)
        _draw_centered_text(draw, next_box, "Next →", f_btn, fill=BORDER_LIGHT)

    # Bottom action bar (y: 860..948)
    _draw_button(draw, (32, 860, 368, 948), "Mark All Read", font_main=f_btn)
    _draw_button(draw, (390, 860, 726, 948), "← Dashboard", primary=True, font_main=f_btn)

    _draw_centered_text(
        draw,
        (32, 968, WIDTH - 32, 1004),
        f"Status: {sync_status}",
        f_small,
        fill=TEXT_MUTED,
    )

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _format_hhmm(hhmm: str, time_format: str) -> str:
    if not hhmm or ":" not in hhmm:
        return "--:--"
    if time_format == "24h":
        return hhmm
    try:
        h, m = map(int, hhmm.split(":", 1))
        suffix = "AM" if h < 12 else "PM"
        h12 = h % 12 or 12
        return f"{h12}:{m:02d}{suffix}"
    except ValueError:
        return hhmm


def _draw_weather_icon(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int, code: int) -> None:
    """Draw a crisp monochrome E-Ink weather glyph centered at (cx, cy)."""
    lw = max(2, r // 9)

    def draw_sun(sx: int, sy: int, sr: int) -> None:
        draw.ellipse((sx - sr, sy - sr, sx + sr, sy + sr), fill=WHITE, outline=BLACK, width=lw)
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            x0 = sx + int(math.cos(rad) * (sr + 3))
            y0 = sy + int(math.sin(rad) * (sr + 3))
            x1 = sx + int(math.cos(rad) * (sr + max(4, sr // 2)))
            y1 = sy + int(math.sin(rad) * (sr + max(4, sr // 2)))
            draw.line((x0, y0, x1, y1), fill=BLACK, width=lw)

    def draw_cloud(kx: int, ky: int, kr: int, dark: bool = False) -> None:
        fill_c = 187 if dark else WHITE
        draw.ellipse((kx - kr, ky - kr // 3, kx - kr // 5, ky + kr // 2), fill=fill_c, outline=BLACK, width=lw)
        draw.ellipse((kx - kr // 2, ky - kr * 2 // 3, kx + kr // 2, ky + kr // 3), fill=fill_c, outline=BLACK, width=lw)
        draw.ellipse((kx + kr // 6, ky - kr // 3, kx + kr, ky + kr // 2), fill=fill_c, outline=BLACK, width=lw)
        draw.rectangle((kx - kr * 2 // 3, ky - kr // 8, kx + kr * 2 // 3, ky + kr // 2), fill=fill_c)
        draw.line((kx - kr * 2 // 3, ky + kr // 2, kx + kr * 2 // 3, ky + kr // 2), fill=BLACK, width=lw)

    if code in (0, 1):
        draw_sun(cx, cy, r * 2 // 5)
    elif code == 2:
        draw_sun(cx - r // 4, cy - r // 4, r // 3)
        draw_cloud(cx + r // 8, cy + r // 6, r * 2 // 3)
    elif code == 3:
        draw_cloud(cx, cy, r * 3 // 4)
    elif code in (45, 48):
        for off in (-r // 2, 0, r // 2):
            draw.line((cx - r * 3 // 4, cy + off, cx + r * 3 // 4, cy + off), fill=TEXT_MUTED, width=lw + 1)
    elif code in (51, 53, 55, 61, 63, 65, 80, 81, 82):
        draw_cloud(cx, cy - r // 5, r * 2 // 3)
        for dx in (-r // 3, 0, r // 3):
            draw.line((cx + dx, cy + r // 3, cx + dx - 3, cy + r * 4 // 5), fill=BLACK, width=lw)
    elif code in (71, 73, 75, 77, 85, 86):
        draw_cloud(cx, cy - r // 5, r * 2 // 3)
        for dx in (-r // 3, 0, r // 3):
            draw.ellipse((cx + dx - 2, cy + r // 2 - 2, cx + dx + 2, cy + r // 2 + 2), fill=BLACK)
    elif code in (95, 96, 99):
        draw_cloud(cx, cy - r // 4, r * 2 // 3, dark=True)
        bolt = [
            (cx + 2, cy + r // 8),
            (cx - 5, cy + r // 2),
            (cx + 1, cy + r // 2),
            (cx - 3, cy + r * 4 // 5),
        ]
        draw.line(bolt, fill=BLACK, width=lw + 1)
    else:
        draw_cloud(cx, cy, r * 2 // 3)


def render_weather_png(
    config: FrameConfig,
    forecast: WeatherForecast,
    city_index: int = 0,
    total_cities: int = 1,
) -> bytes:
    """Render a crisp 758x1024 10-day multi-city E-Ink Weather screen."""
    img = Image.new("L", (WIDTH, HEIGHT), WHITE)
    draw = ImageDraw.Draw(img)

    f_badge = _load_font(18, bold=True)
    f_label = _load_font(14, bold=True)
    f_hero = _load_font(54, bold=True)
    f_med = _load_font(22, bold=True)
    f_stat = _load_font(20, bold=True)
    f_row = _load_font(19, bold=True)
    f_row_muted = _load_font(17, bold=False)
    f_btn = _load_font(20, bold=True)
    f_small = _load_font(16, bold=False)

    unit = config.tempUnit
    title_text = forecast.resolved_name or forecast.location or "Weather"
    f_t = _fit_font(draw, title_text, WIDTH - 190, start_size=28, min_size=20, bold=True)
    draw.text((32, 26), title_text, font=f_t, fill=TEXT_INK)

    badge_txt = f"{city_index + 1} / {total_cities}" if total_cities > 1 else "10-Day"
    bb = draw.textbbox((0, 0), badge_txt, font=f_badge)
    bw = (bb[2] - bb[0]) + 26
    bbox = (WIDTH - 32 - bw, 26, WIDTH - 32, 62)
    draw.rounded_rectangle(bbox, radius=18, fill=BG_CARD, outline=BORDER_LIGHT, width=2)
    _draw_centered_text(draw, bbox, badge_txt, f_badge, fill=TEXT_INK)
    draw.line((32, 76, WIDTH - 32, 76), fill=BORDER_LIGHT, width=2)

    if not forecast.available:
        _draw_centered_text(
            draw,
            (32, 220, WIDTH - 32, 460),
            f"Weather unavailable for\n{title_text}\n\nTap Refresh to retry.",
            f_med,
            fill=TEXT_MUTED,
        )
    else:
        # Hero Current Conditions Card (y: 90..252)
        hbox = (32, 90, WIDTH - 32, 252)
        draw.rounded_rectangle(hbox, radius=18, fill=BG_CARD, outline=BORDER_DARK, width=2)

        # Small inverted (black pill, white text) "NOW" badge above the big temp
        now_pill = (136, 102, 188, 122)
        draw.rounded_rectangle(now_pill, radius=6, fill=BLACK)
        _draw_centered_text(draw, now_pill, "NOW", f_label, fill=WHITE)

        _draw_weather_icon(draw, 84, 164, 34, forecast.weather_code)
        cur_t = forecast.temp_c if unit == "C" else forecast.temp_f
        feels_t = forecast.feels_like_c if unit == "C" else forecast.feels_like_f
        draw.text((134, 122), f"{cur_t}°{unit}", font=f_hero, fill=TEXT_INK)
        draw.text((136, 184), forecast.condition, font=f_med, fill=TEXT_INK)
        if forecast.days:
            d0 = forecast.days[0]
            hi0 = d0.high_c if unit == "C" else d0.high_f
            lo0 = d0.low_c if unit == "C" else d0.low_f
            sub_meta = f"Feels {feels_t}° · H:{hi0}° L:{lo0}°"
        else:
            sub_meta = f"Feels like {feels_t}°{unit}"
        draw.text((136, 214), sub_meta, font=f_row_muted, fill=TEXT_MUTED)

        # Right-side 2x2 stats grid
        draw.line((402, 108, 402, 236), fill=BORDER_LIGHT, width=2)
        hum_str = f"{forecast.humidity}%" if forecast.humidity is not None else "--"
        wind_val = forecast.wind_kmh if unit == "C" else forecast.wind_mph
        wind_unit = "km/h" if unit == "C" else "mph"
        wind_str = f"{wind_val} {wind_unit}" if wind_val is not None else "--"
        uv_str = f"{forecast.uv_max:.1f}" if forecast.uv_max is not None else "--"
        sr = _format_hhmm(forecast.sunrise, config.timeFormat)
        ss = _format_hhmm(forecast.sunset, config.timeFormat)

        draw.text((422, 108), "HUMIDITY", font=f_label, fill=TEXT_MUTED)
        draw.text((422, 128), hum_str, font=f_stat, fill=TEXT_INK)

        draw.text((572, 108), "WIND", font=f_label, fill=TEXT_MUTED)
        draw.text((572, 128), wind_str, font=f_stat, fill=TEXT_INK)

        draw.text((422, 176), "UV MAX", font=f_label, fill=TEXT_MUTED)
        draw.text((422, 196), uv_str, font=f_stat, fill=TEXT_INK)

        draw.text((572, 176), "SUNRISE / SET", font=f_label, fill=TEXT_MUTED)
        draw.text((572, 196), f"{sr}", font=f_small, fill=TEXT_INK)
        draw.text((572, 216), f"{ss}", font=f_small, fill=TEXT_MUTED)

        # Section header for 10-day outlook
        draw.text((36, 264), "10-DAY OUTLOOK", font=f_label, fill=TEXT_MUTED)
        draw.text((456, 264), "LOW", font=f_label, fill=TEXT_MUTED)
        draw.text((668, 264), "HIGH", font=f_label, fill=TEXT_MUTED)

        # 10-Day Forecast List (y: 286..766 -> 10 rows x 48px)
        days = forecast.days[:10]
        if days:
            all_lows = [d.low_c if unit == "C" else d.low_f for d in days]
            all_highs = [d.high_c if unit == "C" else d.high_f for d in days]
            span_min = min(all_lows)
            span_max = max(all_highs)
            span = max(1, span_max - span_min)

            for idx, day in enumerate(days):
                ry = 286 + idx * 48
                if idx > 0:
                    draw.line((32, ry, WIDTH - 32, ry), fill=224, width=1)

                if idx == 0:
                    day_lbl = "Today"
                else:
                    try:
                        dt = datetime.strptime(day.date, "%Y-%m-%d")
                        day_lbl = dt.strftime("%a %d")
                    except ValueError:
                        day_lbl = day.date[-5:]
                draw.text((36, ry + 13), day_lbl, font=f_row, fill=TEXT_INK)

                _draw_weather_icon(draw, 152, ry + 24, 15, day.weather_code)

                cond_short = day.condition[:15]
                draw.text((186, ry + 14), cond_short, font=f_row_muted, fill=TEXT_INK)
                if day.precip_prob >= 15:
                    draw.text((374, ry + 14), f"{day.precip_prob}%", font=f_row, fill=TEXT_MUTED)

                lo = day.low_c if unit == "C" else day.low_f
                hi = day.high_c if unit == "C" else day.high_f
                lo_str = f"{lo}°"
                hi_str = f"{hi}°"
                lob = draw.textbbox((0, 0), lo_str, font=f_row_muted)
                draw.text((492 - (lob[2] - lob[0]), ry + 14), lo_str, font=f_row_muted, fill=TEXT_MUTED)

                # Range bar (x: 506..654, width=148)
                bar_x0, bar_x1 = 506, 654
                bar_y0, bar_y1 = ry + 19, ry + 29
                draw.rounded_rectangle((bar_x0, bar_y0, bar_x1, bar_y1), radius=5, fill=224)
                fx0 = bar_x0 + int((lo - span_min) / span * (bar_x1 - bar_x0))
                fx1 = bar_x0 + int((hi - span_min) / span * (bar_x1 - bar_x0))
                if fx1 - fx0 < 10:
                    fx1 = min(bar_x1, fx0 + 10)
                draw.rounded_rectangle((fx0, bar_y0, fx1, bar_y1), radius=5, fill=BLACK)

                draw.text((668, ry + 13), hi_str, font=f_row, fill=TEXT_INK)

    # City Switcher Row (y: 782..842) when multiple cities are configured
    if total_cities > 1:
        _draw_button(draw, (32, 782, 236, 842), "← Prev City", font_main=f_btn)
        dot_gap = 20
        total_w = (total_cities - 1) * dot_gap
        start_x = (WIDTH - total_w) // 2
        for i in range(total_cities):
            cx = start_x + i * dot_gap
            r = 6 if i == city_index else 4
            fill = BLACK if i == city_index else 187
            draw.ellipse((cx - r, 812 - r, cx + r, 812 + r), fill=fill)
        _draw_button(draw, (522, 782, 726, 842), "Next City →", font_main=f_btn)

    # Bottom Action Bar (y: 860..948)
    _draw_button(draw, (32, 860, 368, 948), "Refresh", font_main=f_btn)
    _draw_button(draw, (390, 860, 726, 948), "← Dashboard", primary=True, font_main=f_btn)

    footer = f"Updated {forecast.fetched_at} · Open-Meteo" if forecast.fetched_at else "Open-Meteo 10-Day Forecast"
    _draw_centered_text(draw, (32, 966, WIDTH - 32, 1002), footer, f_small, fill=TEXT_MUTED)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()

