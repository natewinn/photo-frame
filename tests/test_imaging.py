from datetime import datetime

import pytest
from PIL import Image, ImageChops, ImageOps

from photo_frame.imaging import (
    FRAME_SIZE,
    caption_for,
    inspect_image,
    load_font,
    load_image,
    render_frame,
)
from tests.conftest import heic_bytes, jpeg_bytes, make_image, mpo_bytes


def test_exif_date_and_gps_roundtrip(tmp_path):
    path = tmp_path / "shot.jpg"
    path.write_bytes(
        jpeg_bytes(taken="2026:11:19 15:04:00", lat=33.014, lon=-97.097, orientation=1)
    )
    info = inspect_image(path)
    assert info.fmt == "JPEG"
    assert info.taken == datetime(2026, 11, 19, 15, 4, 0)
    assert info.lat == pytest.approx(33.014, abs=1e-4)
    assert info.lon == pytest.approx(-97.097, abs=1e-4)
    assert caption_for(info.taken, "Flower Mound, TX") == "Nov 19, 2026 \u00b7 Flower Mound, TX"
    assert caption_for(info.taken, None) == "Nov 19, 2026"
    assert caption_for(datetime(2026, 1, 5, 8, 0), "Lyon, France") == "Jan 5, 2026 \u00b7 Lyon, France"


def test_missing_exif_date_has_no_caption(tmp_path):
    path = tmp_path / "plain.jpg"
    path.write_bytes(jpeg_bytes())
    info = inspect_image(path)
    assert info.taken is None
    assert info.lat is None
    assert caption_for(info.taken, "Flower Mound, TX") == ""


def test_orientation_is_applied_before_use(tmp_path):
    path = tmp_path / "turned.jpg"
    image, exif = make_image(size=(80, 40), orientation=6, corners=True)
    image.save(path, "JPEG", quality=95, exif=exif)
    loaded = load_image(path)
    with Image.open(path) as raw:
        expected = (ImageOps.exif_transpose(raw) or raw).convert("RGB")
    assert loaded.size == expected.size == (40, 80)
    assert loaded.tobytes() == expected.tobytes()


def test_heic_orientation_and_exif(tmp_path):
    jpeg_path = tmp_path / "shot.jpg"
    heic_path = tmp_path / "shot.heic"
    jpeg_path.write_bytes(
        jpeg_bytes(
            size=(80, 40),
            orientation=6,
            corners=True,
            taken="2026:11:19 15:04:00",
            lat=33.014,
            lon=-97.097,
        )
    )
    heic_path.write_bytes(
        heic_bytes(
            size=(80, 40),
            orientation=6,
            corners=True,
            taken="2026:11:19 15:04:00",
            lat=33.014,
            lon=-97.097,
        )
    )
    jpeg = load_image(jpeg_path)
    heic = load_image(heic_path)
    assert heic.size == jpeg.size
    for point in ((1, 1), (heic.size[0] - 2, 1), (1, heic.size[1] - 2)):
        assert _close(heic.getpixel(point), jpeg.getpixel(point))
    info = inspect_image(heic_path)
    assert info.fmt == "HEIF"
    assert info.taken == datetime(2026, 11, 19, 15, 4, 0)
    assert info.lat == pytest.approx(33.014, abs=1e-4)
    assert info.lon == pytest.approx(-97.097, abs=1e-4)


def test_mpo_uses_the_first_frame(tmp_path):
    path = tmp_path / "gain.mpo"
    path.write_bytes(mpo_bytes())
    loaded = load_image(path)
    pixel = loaded.getpixel((4, 4))
    assert pixel[0] > 200
    assert pixel[2] < 40
    info = inspect_image(path)
    assert info.fmt == "MPO"
    assert info.taken == datetime(2026, 11, 19, 15, 4, 0)


def test_bundled_font_loads_at_caption_size():
    font = load_font(60, None)
    box = font.getbbox("Nov 19, 2026 \u00b7 Flower Mound, TX", anchor="ls")
    assert box[2] - box[0] > 400


def test_four_k_caption_is_bottom_left_text_only(tmp_path):
    src = tmp_path / "solid.jpg"
    Image.new("RGB", (640, 360), (180, 170, 160)).save(src, "JPEG", quality=95)
    plain = tmp_path / "plain.jpg"
    captioned = tmp_path / "captioned.jpg"
    render_frame(src, plain, "", None)
    render_frame(src, captioned, "Nov 19, 2026 \u00b7 Flower Mound, TX", None)
    with Image.open(plain) as before, Image.open(captioned) as after:
        assert before.size == after.size == FRAME_SIZE
        diff = ImageChops.difference(before, after).convert("L")
        mask = diff.point([0 if value <= 3 else 255 for value in range(256)])
        bbox = mask.getbbox()
        assert bbox is not None
        left, top, right, bottom = bbox
        assert 20 <= left <= 110
        assert top >= FRAME_SIZE[1] - 420
        assert right < 1600
        assert bottom > FRAME_SIZE[1] - 80
        assert before.getpixel((1920, 1080)) == after.getpixel((1920, 1080))
        assert before.getpixel((3700, 2080)) == after.getpixel((3700, 2080))
        assert _has_white(after, bbox)
        exif = after.getexif()
        assert not exif.get_ifd(0x8825)


def test_missing_color_emoji_falls_back_to_the_outfit_line(monkeypatch):
    monkeypatch.setattr("photo_frame.imaging.emoji_image", lambda *_args, **_kwargs: None)
    base = Image.new("RGB", (900, 320), (0, 0, 0))
    font = load_font(60, None)
    from photo_frame.imaging import draw_caption

    fallback = draw_caption(base, "🎉 Thanksgiving 2026", font)
    plain = draw_caption(base, "Thanksgiving 2026", font)
    assert fallback.tobytes() == plain.tobytes()


def test_emoji_sits_left_of_the_outfit_text(monkeypatch):
    from photo_frame.imaging import EMOJI_GAP, MARGIN_LEFT, draw_caption

    glyph = Image.new("RGBA", (60, 60), (255, 0, 0, 255))
    monkeypatch.setattr("photo_frame.imaging.emoji_image", lambda *_args, **_kwargs: glyph)
    base = Image.new("RGB", (900, 320), (0, 0, 0))
    font = load_font(60, None)
    framed = draw_caption(base, "🎉 Hello", font)
    red = _bbox(framed, lambda pixel: pixel[0] > 250 and pixel[1] < 15 and pixel[2] < 15)
    white = _bbox(framed, lambda pixel: pixel[0] > 245 and pixel[1] > 245 and pixel[2] > 245)
    assert red is not None and white is not None
    assert red[0] == MARGIN_LEFT
    gap = white[0] - red[2]
    assert EMOJI_GAP - 4 <= gap <= EMOJI_GAP + 8
    red_mid = (red[1] + red[3]) / 2
    white_mid = (white[1] + white[3]) / 2
    assert abs(red_mid - white_mid) <= 4


def test_emoji_image_is_none_without_the_apple_font(tmp_path, monkeypatch):
    from photo_frame.imaging import emoji_image

    monkeypatch.setattr("photo_frame.imaging.APPLE_EMOJI", tmp_path / "missing.ttc")
    assert emoji_image("🎉", 60) is None
    bad = tmp_path / "Apple Color Emoji.ttc"
    bad.write_bytes(b"not a font")
    monkeypatch.setattr("photo_frame.imaging.APPLE_EMOJI", bad)
    assert emoji_image("🎉", 60) is None


def test_emoji_scales_to_the_caption_height():
    from photo_frame.imaging import scale_emoji

    scaled = scale_emoji(Image.new("RGBA", (96, 80), (255, 0, 0, 255)), 60)
    assert scaled.size == (72, 60)


def test_four_k_without_caption_does_not_paint_text(tmp_path):
    src = tmp_path / "dark.jpg"
    Image.new("RGB", (80, 48), (20, 30, 40)).save(src, "JPEG", quality=95)
    dest = tmp_path / "out.jpg"
    render_frame(src, dest, "", None)
    with Image.open(dest) as image:
        assert image.size == FRAME_SIZE
        assert max(image.convert("L").tobytes()) < 80


def _close(left, right, tolerance=40):
    return all(abs(a - b) <= tolerance for a, b in zip(left, right))


def _bbox(image, predicate):
    found = None
    width, height = image.size
    for y in range(height):
        for x in range(width):
            if predicate(image.getpixel((x, y))):
                if found is None:
                    found = [x, y, x + 1, y + 1]
                else:
                    found[0] = min(found[0], x)
                    found[1] = min(found[1], y)
                    found[2] = max(found[2], x + 1)
                    found[3] = max(found[3], y + 1)
    return tuple(found) if found else None


def _has_white(image, bbox):
    left, top, right, bottom = bbox
    for y in range(top, bottom, 2):
        for x in range(left, right, 2):
            red, green, blue = image.getpixel((x, y))
            if red > 245 and green > 245 and blue > 245:
                return True
    return False
