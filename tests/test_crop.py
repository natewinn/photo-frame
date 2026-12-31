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
    adult = (575, 200)  # padded top = 575 - 1.0*200 = 375
    kids = (2700, 180)
    top = crop_start(_HEIGHT, _WINDOW, [adult, kids], FACE_PAD_TOP, FACE_PAD_BOTTOM)
    assert top == _CENTER
    plo, phi = _padded(adult, FACE_PAD_TOP, FACE_PAD_BOTTOM)
    assert top <= plo
    assert top + _WINDOW >= phi


def test_partial_shift_stops_at_the_protected_boundary():
    # The lower face is partly cut by the center crop. Sliding down recovers it,
    # but only until the protected adult's padded top reaches the window edge.
    adult = (700, 200)  # padded top = 500
    child = (2500, 200)  # bottom = 2700, center window ends at 2625
    top = crop_start(_HEIGHT, _WINDOW, [adult, child], FACE_PAD_TOP, FACE_PAD_BOTTOM)
    plo, phi = _padded(adult, FACE_PAD_TOP, FACE_PAD_BOTTOM)
    assert top > _CENTER
    assert top <= plo
    assert top + _WINDOW >= phi
    assert top + _WINDOW >= child[0] + child[1]


def test_no_protected_faces_still_moves_toward_a_cut_off_face():
    # A single face at the bottom edge is cut by the center crop, so there is
    # no protected face and the scan is free to move the window.
    spans = [(2700, 200)]
    top = crop_start(_HEIGHT, _WINDOW, spans, FACE_PAD_TOP, FACE_PAD_BOTTOM)
    assert top > _CENTER
    assert top + _WINDOW >= 2900
    # Same rule on the horizontal axis.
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


def _vertical_spans(faces):
    return [(face[1], face[3]) for face in faces]


def _cut_fraction(start, size, origin, window):
    visible = min(start + size, origin + window) - max(start, origin)
    if visible <= 0:
        return 1.0
    return max(0.0, 1.0 - visible / size)


def _choose(length, window, faces):
    return crop_start(length, window, _vertical_spans(faces), FACE_PAD_TOP, FACE_PAD_BOTTOM)


def test_jiu_jitsu_keeps_the_standing_adult_head_room():
    faces = [
        [3057.8, 2433.0, 286.3, 487.5],
        [850.4, 1610.9, 154.7, 198.9],
        [377.2, 1655.9, 156.6, 200.4],
        [2085.7, 916.7, 194.2, 221.8],
        [3558.7, 2322.4, 222.0, 288.7],
    ]
    top = _choose(3024, 2268, faces)
    assert 378 <= top <= 695


def test_selfie_compromises_between_the_top_and_bottom_faces():
    faces = [
        [1352.7, 1671.0, 725.4, 975.5],
        [232.1, 190.3, 695.9, 1199.7],
        [2210.0, 768.2, 447.7, 540.8],
    ]
    top = _choose(3024, 2039, faces)
    assert 400 <= top <= 440
    for face in faces:
        assert _cut_fraction(face[1], face[3], top, 2039) <= 0.20


def test_st_thomas_a_keeps_every_unpadded_face():
    faces = [
        [2418.9, 1677.0, 825.9, 1051.0],
        [1509.5, 2185.3, 582.3, 707.3],
        [4099.4, 2405.3, 898.0, 1072.1],
    ]
    top = _choose(4284, 3213, faces)
    assert top >= 264.4
    assert top <= 1677.0
    assert top + 3213 >= 3477.4


def test_st_thomas_b_keeps_every_padded_face():
    faces = [
        [1813.1, 2639.7, 149.1, 182.3],
        [2262.6, 2429.2, 153.9, 186.9],
        [2142.4, 2889.4, 170.4, 218.9],
        [2009.0, 2528.0, 146.8, 169.3],
    ]
    top = _choose(4032, 1701, faces)
    for face in faces:
        plo, phi = _padded((face[1], face[3]), FACE_PAD_TOP, FACE_PAD_BOTTOM)
        assert top <= plo
        assert top + 1701 >= phi


def test_south_abaco_keeps_head_room_on_the_top_face():
    faces = [
        [2660.3, 1651.6, 233.9, 284.7],
        [1718.8, 2206.0, 187.5, 231.9],
    ]
    top = _choose(5712, 2410, faces)
    assert top <= 1366.9
    for face in faces:
        assert top <= face[1]
        assert top + 2410 >= face[1] + face[3]


def test_plano_is_no_worse_than_the_center_crop():
    faces = [
        [3356.8, 1754.5, 1064.0, 1540.5],
        [1837.2, 637.0, 1065.5, 1555.2],
        [125.2, 1761.2, 189.0, 249.7],
    ]
    window = 3213
    center = 535
    top = _choose(4284, window, faces)
    full_center = 0
    full_chosen = 0
    for face in faces:
        center_cut = _cut_fraction(face[1], face[3], center, window)
        chosen_cut = _cut_fraction(face[1], face[3], top, window)
        assert chosen_cut <= center_cut + 1e-6
        full_center += center_cut <= 1e-6
        full_chosen += chosen_cut <= 1e-6
    assert full_chosen >= full_center


def test_october_keeps_every_unpadded_face():
    faces = [
        [1186.2, 378.7, 611.1, 787.9],
        [3656.7, 1040.6, 440.9, 565.6],
        [4279.5, 844.4, 580.7, 898.7],
    ]
    top = _choose(4284, 3213, faces)
    for face in faces:
        assert top <= face[1]
        assert top + 3213 >= face[1] + face[3]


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
