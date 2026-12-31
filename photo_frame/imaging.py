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
BUNDLED_YUNET = Path(__file__).resolve().parent / "models" / "face_detection_yunet_2023mar.onnx"
# Bump when crop or other render pixels change so cached JPEGs rebuild.
RENDER_VERSION = 2
FACE_SCORE = 0.7
FACE_DETECT_MAX = 1280
FACE_PAD_TOP = 0.6
FACE_PAD_BOTTOM = 0.4
FACE_PAD_SIDE = 0.25
FACE_MIN_FRAC = 0.03
_face_detector_lock = threading.Lock()
_face_detector = None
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
    """Crop to the target aspect ratio, keeping detected faces in frame, then resize.

    Falls back to a center crop when OpenCV, the YuNet model, or faces are missing.
    """
    target_w, target_h = size
    width, height = image.size
    if width < 1 or height < 1:
        raise InvalidImage("image is too small")
    target = target_w / target_h
    current = width / height
    faces = significant_faces(detect_faces(image), width, height)
    if abs(current - target) < 1e-6:
        cropped = image
    elif current > target:
        new_w = min(width, max(1, int(round(height * target))))
        spans = [(box[0], box[2]) for box in faces]
        left = crop_start(width, new_w, spans, FACE_PAD_SIDE, FACE_PAD_SIDE)
        cropped = image.crop((left, 0, left + new_w, height))
    else:
        new_h = min(height, max(1, int(round(width / target))))
        spans = [(box[1], box[3]) for box in faces]
        top = crop_start(height, new_h, spans, FACE_PAD_TOP, FACE_PAD_BOTTOM)
        cropped = image.crop((0, top, width, top + new_h))
    return cropped.resize((target_w, target_h), Image.Resampling.LANCZOS)


def significant_faces(faces: list, width: int, height: int) -> list:
    """Drop boxes shorter than about 3% of the image's short side."""
    min_h = FACE_MIN_FRAC * float(min(width, height))
    return [face for face in faces if float(face[3]) >= min_h]


def crop_start(
    length: int,
    window: int,
    spans: list,
    pad_before: float,
    pad_after: float,
    min_size: float = 0.0,
) -> int:
    """Place a 1-D crop window so faces stay inside, as close to center as possible.

    `spans` are unpadded `(start, size)` boxes on this axis. Faces whose padded
    box already sits fully inside the center crop are protected: the window may
    move toward faces the center crop cuts off, but only while every protected
    padded box stays inside. If no face is protected, fall back to the union-box
    placement. Empty or tiny spans keep the center crop.
    """
    length = int(length)
    window = int(window)
    if window >= length:
        return 0
    center = (length - window) // 2
    floor = max(float(min_size), 0.0)
    boxes = [(float(start), float(size)) for start, size in spans if size > 0 and size >= floor]
    if not boxes:
        return center

    def padded_box(start, size):
        return start - pad_before * size, start + size + pad_after * size

    def contained(plo, phi, origin):
        plo = max(0.0, plo)
        phi = min(float(length), phi)
        return plo + 1e-6 >= origin and phi <= origin + window + 1e-6

    protected = []
    cutoff = []
    for start, size in boxes:
        plo, phi = padded_box(start, size)
        if contained(plo, phi, center):
            protected.append((start, size))
        else:
            cutoff.append((start, size))

    if not protected:
        return _union_crop_start(length, window, boxes, pad_before, pad_after, center)
    if not cutoff:
        return center

    desired = float(_union_crop_start(length, window, cutoff, pad_before, pad_after, center))
    t_lo = 0.0
    t_hi = float(length - window)
    for start, size in protected:
        plo, phi = padded_box(start, size)
        plo = max(0.0, plo)
        phi = min(float(length), phi)
        t_lo = max(t_lo, phi - window)
        t_hi = min(t_hi, plo)
    t_lo = max(0.0, t_lo)
    t_hi = min(float(length - window), t_hi)
    if t_lo > t_hi + 1e-6:
        return center
    if desired < t_lo:
        chosen = t_lo
    elif desired > t_hi:
        chosen = t_hi
    else:
        chosen = desired
    result = int(round(chosen))
    result = max(0, min(length - window, result))
    # Rounding must not push a protected padded box out of the window.
    if result > t_hi + 1e-6:
        result = int(t_hi)
    if result < t_lo - 1e-6:
        result = int(t_lo) + (0 if abs(t_lo - int(t_lo)) < 1e-6 else 1)
    return max(0, min(length - window, result))


def _union_crop_start(length, window, boxes, pad_before, pad_after, center) -> int:
    """Place the window from the union of `boxes`, as close to center as possible."""

    def union(items):
        lo = min(start for start, _size in items)
        hi = max(start + size for start, size in items)
        return lo, hi

    def place(lo, hi):
        lo = max(0.0, lo)
        hi = min(float(length), hi)
        if hi - lo > window + 1e-6:
            return None
        min_start = max(0.0, hi - window)
        max_start = min(float(length - window), lo)
        if min_start > max_start + 1e-6:
            return None
        if center < min_start:
            chosen = min_start
        elif center > max_start:
            chosen = max_start
        else:
            chosen = float(center)
        return int(round(chosen))

    ulo, uhi = union(boxes)
    extent = uhi - ulo
    padded = place(ulo - pad_before * extent, uhi + pad_after * extent)
    if padded is not None:
        return max(0, min(length - window, padded))
    unpadded = place(ulo, uhi)
    if unpadded is not None:
        return max(0, min(length - window, unpadded))

    ordered = sorted(boxes, key=lambda item: item[1], reverse=True)
    kept = []
    for box in ordered:
        trial = kept + [box]
        tlo, thi = union(trial)
        if thi - tlo <= window + 1e-6:
            kept = trial
    if not kept:
        flo, fhi = ordered[0][0], ordered[0][0] + ordered[0][1]
        start = (flo + fhi) / 2.0 - window / 2.0
        return max(0, min(length - window, int(round(start))))
    klo, khi = union(kept)
    placed = place(klo, khi)
    if placed is None:
        start = (klo + khi) / 2.0 - window / 2.0
        return max(0, min(length - window, int(round(start))))
    return max(0, min(length - window, placed))


def detect_faces(image: Image.Image) -> list:
    """Return YuNet face boxes `(x, y, w, h)` in original pixels, or []."""
    detector = _yunet()
    if detector is None:
        return []
    try:
        import cv2
        import numpy as np
    except ImportError:
        return []
    width, height = image.size
    longest = max(width, height)
    scale = 1.0 if longest <= FACE_DETECT_MAX else FACE_DETECT_MAX / float(longest)
    small_w = max(1, int(round(width * scale)))
    small_h = max(1, int(round(height * scale)))
    if (small_w, small_h) == (width, height):
        small = image
    else:
        small = image.resize((small_w, small_h), Image.Resampling.BILINEAR)
    try:
        rgb = np.asarray(small.convert("RGB"))
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        with _face_detector_lock:
            detector.setInputSize((small_w, small_h))
            _ok, faces = detector.detect(bgr)
    except Exception:
        log.warning("face detection failed; using center crop")
        return []
    if faces is None:
        return []
    sx = width / float(small_w)
    sy = height / float(small_h)
    boxes = []
    for face in faces:
        boxes.append((float(face[0]) * sx, float(face[1]) * sy, float(face[2]) * sx, float(face[3]) * sy))
    return boxes


def _yunet():
    """Load the bundled YuNet detector once, or None when it cannot run."""
    global _face_detector
    with _face_detector_lock:
        if _face_detector is False:
            return None
        if _face_detector is not None:
            return _face_detector
        try:
            import cv2
        except ImportError:
            _face_detector = False
            return None
        if not BUNDLED_YUNET.is_file() or not hasattr(cv2, "FaceDetectorYN"):
            log.warning("YuNet model or FaceDetectorYN is missing; using center crop")
            _face_detector = False
            return None
        try:
            _face_detector = cv2.FaceDetectorYN.create(
                str(BUNDLED_YUNET),
                "",
                (320, 320),
                FACE_SCORE,
                0.3,
                5000,
            )
        except Exception:
            log.warning("could not load YuNet; using center crop")
            _face_detector = False
            return None
        return _face_detector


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
