"""Face-aware 16:9 crop placement, without needing real faces."""

from __future__ import annotations

import builtins
import sys

import pytest
from PIL import Image

from photo_frame.imaging import (
    FACE_MIN_FRAC,
    FACE_PAD_BOTTOM,
    FACE_PAD_SIDE,
    FACE_PAD_TOP,
    cover_16x9,
    crop_start,
    detect_faces,
    significant_faces,
)


# 4:3 frame used by the vertical cases: 4000x3000, 16:9 window height 2250.
_HEIGHT = 3000
_WINDOW = 2250
_CENTER = (_HEIGHT - _WINDOW) // 2  # 375


def test_face_near_the_bottom_moves_the_window_down():
    # Face sits below the center-crop window (375..2625).
    spans = [(2700, 200)]
    top = crop_start(_HEIGHT, _WINDOW, spans, FACE_PAD_TOP, FACE_PAD_BOTTOM)
    assert top > _CENTER
    assert top <= 2700
    assert top + _WINDOW >= 2900


def test_face_near_the_top_moves_the_window_up():
    spans = [(40, 200)]
    top = crop_start(_HEIGHT, _WINDOW, spans, FACE_PAD_TOP, FACE_PAD_BOTTOM)
    assert top < _CENTER
    assert top <= 40
    assert top + _WINDOW >= 240


def test_faces_at_both_extremes_stay_inside_the_window():
    # Neither padded box is fully inside the center crop (375..2625), so the
    # union logic still tries to keep both. Unpadded union is 400..2600.
    spans = [(400, 100), (2500, 100)]
    top = crop_start(_HEIGHT, _WINDOW, spans, FACE_PAD_TOP, FACE_PAD_BOTTOM)
    assert top <= 400
    assert top + _WINDOW >= 2600


def test_no_faces_falls_back_to_the_center():
    assert crop_start(_HEIGHT, _WINDOW, [], FACE_PAD_TOP, FACE_PAD_BOTTOM) == _CENTER
    image = Image.new("RGB", (400, 300), (12, 34, 56))
    cropped = cover_16x9(image, (320, 180))
    assert cropped.size == (320, 180)


def test_horizontal_face_near_the_right_moves_the_window():
    # Wider than 16:9: 4000x2000, window width round(2000 * 16/9) = 3556.
    length = 4000
    window = 3556
    center = (length - window) // 2
    spans = [(3700, 220)]
    left = crop_start(length, window, spans, FACE_PAD_SIDE, FACE_PAD_SIDE)
    assert left > center
    assert left <= 3700
    assert left + window >= 3920


def test_cover_16x9_uses_face_boxes_when_the_detector_finds_them(monkeypatch):
    image = Image.new("RGB", (400, 300), (0, 0, 0))
    pixels = image.load()
    for y in range(250, 300):
        for x in range(400):
            pixels[x, y] = (255, 0, 0)
    monkeypatch.setattr(
        "photo_frame.imaging.detect_faces",
        lambda _image: [(160.0, 250.0, 80.0, 40.0)],
    )
    cropped = cover_16x9(image, (320, 180))
    assert cropped.size == (320, 180)
    # Center crop of 400x300 to 16:9 keeps y=37..262, which cuts the red band.
    # The face-aware window moves down so the red band remains.
    red = 0
    for y in range(180):
        for x in range(0, 320, 8):
            pixel = cropped.getpixel((x, y))
            if pixel[0] > 200 and pixel[1] < 40:
                red += 1
    assert red > 20


def test_detector_falls_back_when_cv2_is_missing(monkeypatch):
    import photo_frame.imaging as imaging

    imaging._face_detector = None
    real_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "cv2" or name.startswith("cv2."):
            raise ImportError("No module named cv2")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    monkeypatch.delitem(sys.modules, "cv2", raising=False)

    image = Image.new("RGB", (400, 300), (20, 40, 60))
    pixels = image.load()
    for y in range(0, 20):
        for x in range(400):
            pixels[x, y] = (255, 255, 0)
    for y in range(280, 300):
        for x in range(400):
            pixels[x, y] = (255, 0, 0)

    assert detect_faces(image) == []
    cropped = cover_16x9(image, (320, 180))
    # Center crop of 400x300 keeps y in [37, 262], so neither edge band remains.
    top = cropped.getpixel((160, 2))
    bottom = cropped.getpixel((160, 177))
    assert top[0] < 80
    assert bottom[0] < 80
    imaging._face_detector = None


def _padded(span, pad_before, pad_after):
    start, size = span
    return start - pad_before * size, start + size + pad_after * size


def test_protected_faces_block_a_shift_that_would_cut_them():
    # Adult padded top sits on the center-crop edge, so any downward shift
    # would cut a face the center crop already shows fully.
    adult = (495, 200)  # padded top = 495 - 0.6*200 = 375
    kids = (2700, 180)
    top = crop_start(_HEIGHT, _WINDOW, [adult, kids], FACE_PAD_TOP, FACE_PAD_BOTTOM)
    assert top == _CENTER
    plo, phi = _padded(adult, FACE_PAD_TOP, FACE_PAD_BOTTOM)
    assert top <= plo
    assert top + _WINDOW >= phi


def test_partial_shift_stops_at_the_protected_boundary():
    # Adult is fully inside the center crop, with a little room to slide down.
    adult = (500, 200)  # padded top = 380
    kids = (2700, 180)
    top = crop_start(_HEIGHT, _WINDOW, [adult, kids], FACE_PAD_TOP, FACE_PAD_BOTTOM)
    plo, phi = _padded(adult, FACE_PAD_TOP, FACE_PAD_BOTTOM)
    assert top > _CENTER
    assert top == int(plo)
    assert top <= plo
    assert top + _WINDOW >= phi
    # The kids still sit below this window; the shift stopped at the adult.
    assert top + _WINDOW < kids[0] + kids[1]


def test_no_protected_faces_falls_back_to_the_union_logic():
    # A single face at the bottom edge is cut by the center crop, so there is
    # no protected face and the union placement is free to move the window.
    spans = [(2700, 200)]
    top = crop_start(_HEIGHT, _WINDOW, spans, FACE_PAD_TOP, FACE_PAD_BOTTOM)
    union_top = crop_start(_HEIGHT, _WINDOW, spans, FACE_PAD_TOP, FACE_PAD_BOTTOM)
    assert top == union_top
    assert top > _CENTER
    # Same fallback on the horizontal axis.
    length = 4000
    window = 3556
    center = (length - window) // 2
    left = crop_start(length, window, [(3700, 220)], FACE_PAD_SIDE, FACE_PAD_SIDE)
    assert left > center


def test_tiny_faces_are_ignored():
    min_size = FACE_MIN_FRAC * _HEIGHT
    tiny = (2700, 20)
    assert tiny[1] < min_size
    assert crop_start(_HEIGHT, _WINDOW, [tiny], FACE_PAD_TOP, FACE_PAD_BOTTOM, min_size) == _CENTER
    adult = (500, 200)
    kids_and_speck = [adult, (2700, 180), tiny]
    with_tiny = crop_start(
        _HEIGHT, _WINDOW, kids_and_speck, FACE_PAD_TOP, FACE_PAD_BOTTOM, min_size
    )
    without_tiny = crop_start(
        _HEIGHT, _WINDOW, [adult, (2700, 180)], FACE_PAD_TOP, FACE_PAD_BOTTOM, min_size
    )
    assert with_tiny == without_tiny
    kept = significant_faces([(10.0, 2700.0, 20.0, 20.0), (10.0, 500.0, 80.0, 200.0)], 4000, 3000)
    assert kept == [(10.0, 500.0, 80.0, 200.0)]


def test_yunet_smoke_blank_image_has_no_faces():
    cv2 = pytest.importorskip("cv2")
    import photo_frame.imaging as imaging

    imaging._face_detector = None
    if not hasattr(cv2, "FaceDetectorYN"):
        pytest.skip("OpenCV build has no FaceDetectorYN")
    from photo_frame.imaging import BUNDLED_YUNET

    assert BUNDLED_YUNET.is_file()
    blank = Image.new("RGB", (640, 480), (90, 90, 90))
    assert detect_faces(blank) == []
