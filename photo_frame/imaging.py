"""EXIF reading and 4K caption rendering for the Frame."""

from __future__ import annotations

import io
import logging
import threading
from datetime import datetime
from pathlib import Path

import pillow_heif
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from photo_frame.files import atomic_write

pillow_heif.register_heif_opener()

log = logging.getLogger(__name__)

FRAME_SIZE = (3840, 2160)
FONT_PX = 60
MARGIN_LEFT = 100
MARGIN_BOTTOM = 80
ALLOWED_FORMATS = {"JPEG", "MPO", "HEIF", "HEIC"}
BUNDLED_FONT = Path(__file__).resolve().parent / "fonts" / "Outfit-Variable.ttf"
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_SHADOW_GAIN = [int(value * 0.8) for value in range(256)]
_EMOJI_INK = [value * 200 // 255 for value in range(256)]
EMOJI_GAP = 16
APPLE_EMOJI = Path("/System/Library/Fonts/Apple Color Emoji.ttc")
EMOJI_STRIKES = (96, 64, 48, 160)
_emoji_font_lock = threading.Lock()
_emoji_font_cache: tuple[str, list] | None = None
_FALLBACK_FONTS = (
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
    Path("/Library/Fonts/Arial.ttf"),
)


class InvalidImage(Exception):
    """The file is not a JPEG, MPO, or HEIC/HEIF image we can render."""


class Capture:
    """Date and GPS read from one original photo."""

    def __init__(self, fmt: str, taken: datetime | None, lat: float | None, lon: float | None):
        self.fmt = fmt
        self.taken = taken
        self.lat = lat
        self.lon = lon


def inspect_image(path: Path) -> Capture:
    """Open frame 0 and read DateTimeOriginal plus GPS, if they are present."""
    try:
        image = Image.open(path)
    except Exception as exc:
        raise InvalidImage("not a supported image") from exc
    with image:
        try:
            image.seek(0)
        except EOFError as exc:
            raise InvalidImage("not a supported image") from exc
        fmt = (image.format or "").upper()
        if fmt not in ALLOWED_FORMATS:
            raise InvalidImage("unsupported image type")
        try:
            image.load()
        except Exception as exc:
            raise InvalidImage("not a supported image") from exc
        if image.size[0] < 2 or image.size[1] < 2:
            raise InvalidImage("image is too small")
        lat, lon = _gps(image)
        return Capture(fmt, _taken(image), lat, lon)


def load_image(path: Path) -> Image.Image:
    """Open frame 0, apply EXIF orientation, and return RGB pixels."""
    with Image.open(path) as image:
        try:
            image.seek(0)
        except EOFError:
            pass
        oriented = ImageOps.exif_transpose(image) or image
        return oriented.convert("RGB")


def caption_for(taken: datetime | None, place_label: str | None) -> str:
    """Date and place, date only, or nothing when the photo has no capture date."""
    if taken is None:
        return ""
    text = f"{_MONTHS[taken.month - 1]} {taken.day}, {taken.year}"
    if place_label:
        return f"{text} \u00b7 {place_label}"
    return text


def render_frame(
    src: Path,
    dest: Path,
    caption: str,
    font_path: Path | None,
    size: tuple[int, int] = FRAME_SIZE,
) -> None:
    """Scale-crop to 16:9 and write a captioned JPEG."""
    image = cover_16x9(load_image(src), size)
    image = draw_caption(image, caption, load_font(FONT_PX, font_path))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=92, subsampling=0)
    atomic_write(dest, buffer.getvalue())


def cover_16x9(image: Image.Image, size: tuple[int, int] = FRAME_SIZE) -> Image.Image:
    """Center-crop to the target aspect ratio and resize with Lanczos."""
    target_w, target_h = size
    width, height = image.size
    if width < 1 or height < 1:
        raise InvalidImage("image is too small")
    target = target_w / target_h
    current = width / height
    if abs(current - target) < 1e-6:
        cropped = image
    elif current > target:
        new_w = min(width, max(1, int(round(height * target))))
        left = max(0, (width - new_w) // 2)
        cropped = image.crop((left, 0, left + new_w, height))
    else:
        new_h = min(height, max(1, int(round(width / target))))
        top = max(0, (height - new_h) // 2)
        cropped = image.crop((0, top, width, top + new_h))
    return cropped.resize((target_w, target_h), Image.Resampling.LANCZOS)


def draw_caption(base: Image.Image, text: str, font) -> Image.Image:
    """Draw white caption text with a soft shadow that hugs the glyphs.

    Layout of the approved 4K sample: 60px type, 100px from the left, baseline
    80px above the bottom. Two blurred copies of the letters (a tight edge and
    a wider halo) sit behind the text. The rest of the photo is unchanged.

    A leading emoji is drawn from Apple Color Emoji, scaled to the Outfit
    size, 16px left of the words. Hosts without that font still get the words.
    """
    if not text:
        return base
    emoji, rest = split_leading_emoji(text)
    if emoji:
        try:
            glyph = emoji_image(emoji, _font_px(font))
        except Exception:
            log.warning("emoji caption glyph failed")
            glyph = None
        if glyph is not None:
            return _draw_emoji_caption(base, rest, font, glyph)
        text = rest
    return _draw_text(base, text, font)


def split_leading_emoji(text: str) -> tuple[str, str]:
    """Return (emoji, rest) when text starts with an emoji and a space."""
    if not text or text[0].isascii():
        return "", text
    emoji, sep, rest = text.partition(" ")
    if not sep or not rest:
        return "", text
    return emoji, rest


def emoji_image(emoji: str, height: int) -> Image.Image | None:
    """Rasterize one emoji at a caption height, or None when the font is missing.

    Apple Color Emoji only draws at its embedded bitmap strikes. Try those
    sizes, crop to the painted pixels, then scale with Lanczos.
    """
    if height < 1 or not emoji or not APPLE_EMOJI.is_file():
        return None
    for font in _emoji_fonts():
        painted = _paint_emoji(font, emoji)
        if painted is not None:
            return scale_emoji(painted, height)
    return None


def scale_emoji(image: Image.Image, height: int) -> Image.Image:
    """Resize an emoji bitmap so its height matches the Outfit caption."""
    if image.height == height:
        return image
    width = max(1, int(round(image.width * (float(height) / float(image.height)))))
    return image.resize((width, height), Image.Resampling.LANCZOS)


def _draw_text(base: Image.Image, text: str, font) -> Image.Image:
    if not text:
        return base
    width, height = base.size
    ascent, descent = font.getmetrics()
    baseline = height - MARGIN_BOTTOM
    pad = 96
    top = max(0, baseline - ascent - pad)
    bottom = min(height, baseline + descent + pad)
    band = base.crop((0, top, width, bottom))
    pos = (MARGIN_LEFT, baseline - top)

    shadow = Image.new("L", band.size, 0)
    ImageDraw.Draw(shadow).text((pos[0], pos[1] + 2), text, font=font, fill=200, anchor="ls")
    tight = shadow.filter(ImageFilter.GaussianBlur(6))
    wide = shadow.filter(ImageFilter.GaussianBlur(20)).point(_SHADOW_GAIN)
    shadow = ImageChops.lighter(tight, wide)
    framed = Image.composite(Image.new("RGB", band.size, (0, 0, 0)), band, shadow)
    ImageDraw.Draw(framed).text(pos, text, font=font, fill=(255, 255, 255), anchor="ls")

    out = base.copy()
    out.paste(framed, (0, top))
    return out


def _draw_emoji_caption(base: Image.Image, text: str, font, emoji: Image.Image) -> Image.Image:
    width, height = base.size
    ascent, descent = font.getmetrics()
    baseline = height - MARGIN_BOTTOM
    try:
        ink = font.getbbox(text, anchor="ls")
    except Exception:
        ink = (0, -ascent, 0, descent)
    emoji_x = MARGIN_LEFT
    text_x = emoji_x + emoji.width + EMOJI_GAP - int(round(ink[0]))
    if text_x < emoji_x + emoji.width + 4:
        text_x = emoji_x + emoji.width + 4
    emoji_y = int(round(baseline + (ink[1] + ink[3]) / 2.0 - emoji.height / 2.0))

    pad = 96
    top = max(0, min(baseline + ink[1], emoji_y) - pad)
    bottom = min(height, max(baseline + ink[3], emoji_y + emoji.height) + pad)
    if bottom <= top:
        return base
    band = base.crop((0, top, width, bottom))
    text_pos = (text_x, baseline - top)

    shadow = Image.new("L", band.size, 0)
    ImageDraw.Draw(shadow).text((text_pos[0], text_pos[1] + 2), text, font=font, fill=200, anchor="ls")
    alpha = emoji.getchannel("A") if "A" in emoji.getbands() else Image.new("L", emoji.size, 255)
    shadow.paste(alpha.point(_EMOJI_INK), (emoji_x, emoji_y - top + 2), alpha)
    tight = shadow.filter(ImageFilter.GaussianBlur(6))
    wide = shadow.filter(ImageFilter.GaussianBlur(20)).point(_SHADOW_GAIN)
    shadow = ImageChops.lighter(tight, wide)
    framed = Image.composite(Image.new("RGB", band.size, (0, 0, 0)), band, shadow)
    ImageDraw.Draw(framed).text(text_pos, text, font=font, fill=(255, 255, 255), anchor="ls")
    framed.paste(emoji, (emoji_x, emoji_y - top), emoji)

    out = base.copy()
    out.paste(framed, (0, top))
    return out


def _font_px(font) -> int:
    size = getattr(font, "size", None)
    if isinstance(size, int) and size > 0:
        return size
    return FONT_PX


def _emoji_fonts() -> list:
    global _emoji_font_cache
    path = str(APPLE_EMOJI)
    with _emoji_font_lock:
        if _emoji_font_cache is not None and _emoji_font_cache[0] == path:
            return _emoji_font_cache[1]
        fonts = _load_emoji_fonts(path) if APPLE_EMOJI.is_file() else []
        if APPLE_EMOJI.is_file() and not fonts:
            log.warning("could not load a color emoji strike from %s", path)
        _emoji_font_cache = (path, fonts)
        return fonts


def _load_emoji_fonts(path: str) -> list:
    fonts = []
    seen = set()
    for size in EMOJI_STRIKES:
        for engine in _layout_engines():
            try:
                kwargs = {"layout_engine": engine} if engine is not None else {}
                font = ImageFont.truetype(path, size, **kwargs)
            except (OSError, ValueError):
                continue
            key = (size, None if engine is None else str(engine))
            if key in seen:
                continue
            seen.add(key)
            fonts.append(font)
    return fonts


def _layout_engines() -> list:
    layout = getattr(ImageFont, "Layout", None)
    if layout is None:
        return [None]
    engines = []
    for name in ("RAQM", "BASIC"):
        engine = getattr(layout, name, None)
        if engine is not None:
            engines.append(engine)
    return engines or [None]


def _paint_emoji(font, emoji: str) -> Image.Image | None:
    strike = getattr(font, "size", 64) or 64
    strike = int(strike)
    canvas_px = max(strike * 4, 64)
    image = Image.new("RGBA", (canvas_px, canvas_px), (0, 0, 0, 0))
    try:
        ImageDraw.Draw(image).text((strike, strike), emoji, font=font, embedded_color=True)
    except Exception:
        return None
    bbox = image.getchannel("A").getbbox()
    if not bbox:
        return None
    return image.crop(bbox)


def load_font(size: int, font_path: Path | None):
    """Load Outfit Medium, then a configured path, then a system sans."""
    candidates = []
    if font_path is not None:
        candidates.append(Path(font_path))
    candidates.append(BUNDLED_FONT)
    candidates.extend(_FALLBACK_FONTS)
    for path in candidates:
        if not path.is_file():
            continue
        font = ImageFont.truetype(str(path), size)
        _set_medium(font)
        return font
    log.warning("no TrueType font found; captions will use a bitmap font")
    return ImageFont.load_default()


def _set_medium(font) -> None:
    axes = getattr(font, "get_variation_axes", None)
    if axes is None or not axes():
        return
    try:
        font.set_variation_by_name("Medium")
    except Exception:
        font.set_variation_by_axes([500])


def _taken(image: Image.Image) -> datetime | None:
    exif = image.getexif()
    raw = exif.get(36867)
    if not raw:
        try:
            raw = exif.get_ifd(0x8769).get(36867)
        except Exception:
            raw = None
    if not raw:
        return None
    return _parse_exif_datetime(_text(raw))


def _parse_exif_datetime(value: str) -> datetime | None:
    value = value.strip().split("\x00", 1)[0].strip()
    if not value:
        return None
    parsed = None
    for fmt, size in (
        ("%Y:%m:%d %H:%M:%S", 19),
        ("%Y-%m-%d %H:%M:%S", 19),
        ("%Y:%m:%d", 10),
        ("%Y-%m-%d", 10),
    ):
        try:
            parsed = datetime.strptime(value[:size], fmt)
            break
        except ValueError:
            continue
    if parsed is None or parsed.year < 1970 or parsed.year > 2100:
        return None
    return parsed


def _gps(image: Image.Image) -> tuple[float | None, float | None]:
    try:
        gps = image.getexif().get_ifd(0x8825)
    except Exception:
        return None, None
    if not gps or 2 not in gps or 4 not in gps:
        return None, None
    try:
        lat = _degrees(gps[2], gps.get(1, "N"))
        lon = _degrees(gps[4], gps.get(3, "E"))
    except (TypeError, ValueError, ZeroDivisionError, KeyError):
        return None, None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None, None
    return lat, lon


def _degrees(value, ref) -> float:
    if isinstance(value, (int, float)):
        degrees = float(value)
    else:
        parts = list(value)
        if len(parts) != 3:
            raise ValueError("gps coordinate must have three parts")
        deg, minutes, seconds = (_rational(part) for part in parts)
        degrees = deg + minutes / 60.0 + seconds / 3600.0
    if _text(ref).upper().startswith(("S", "W")):
        degrees = -degrees
    return degrees


def _rational(value) -> float:
    if isinstance(value, tuple) and len(value) == 2:
        numerator, denominator = value
        denominator = float(denominator)
        if denominator == 0:
            raise ZeroDivisionError
        return float(numerator) / denominator
    return float(value)


def _text(value) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)
