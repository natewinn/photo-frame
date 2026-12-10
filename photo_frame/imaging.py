"""EXIF reading and 4K caption rendering for the Frame."""

from __future__ import annotations

import io
import logging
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
    """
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
