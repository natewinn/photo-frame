"""Face-aware 16:9 crop placement, without needing real faces."""

from __future__ import annotations

import builtins
import sys

import pytest
from PIL import Image

from photo_frame.imaging import (
    FACE_PAD_BOTTOM,
    FACE_PAD_SIDE,
    FACE_PAD_TOP,
    cover_16x9,
    crop_start,
    detect_faces,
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
    # Unpadded union is 200..2450 (height 2250), which fits the window.
    spans = [(200, 150), (2300, 150)]
    top = crop_start(_HEIGHT, _WINDOW, spans, FACE_PAD_TOP, FACE_PAD_BOTTOM)
    assert top <= 200
    assert top + _WINDOW >= 2450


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
