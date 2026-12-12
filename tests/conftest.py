"""Shared image builders and a loopback test server."""

from __future__ import annotations

import io
import threading
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
from PIL.TiffImagePlugin import IFDRational

import photo_frame.imaging  # noqa: F401  (registers pillow-heif)
from photo_frame.config import Config
from photo_frame.geocode import Geocoder
from photo_frame.library import Library
from photo_frame.server import FrameServer

FLOWER_MOUND = {
    "address": {
        "town": "Flower Mound",
        "county": "Denton County",
        "state": "Texas",
        "ISO3166-2-lvl4": "US-TX",
        "country": "United States",
        "country_code": "us",
    }
}


def flower_mound_transport(url, headers):
    return FLOWER_MOUND


def request(method, url, *, token=None, data=None, headers=None, timeout=60):
    hdrs = dict(headers or {})
    if token is not None:
        hdrs["Authorization"] = f"Bearer {token}"
    if data is not None and "Content-Length" not in hdrs:
        hdrs["Content-Length"] = str(len(data))
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def make_image(
    *,
    size=(96, 64),
    color=(30, 60, 90),
    taken=None,
    lat=None,
    lon=None,
    orientation=1,
    corners=False,
):
    image = Image.new("RGB", size, color)
    if corners:
        pixels = image.load()
        width, height = size
        pixels[0, 0] = (255, 0, 0)
        pixels[width - 1, 0] = (0, 255, 0)
        pixels[0, height - 1] = (0, 0, 255)
        pixels[width - 1, height - 1] = (255, 255, 0)
    exif = image.getexif()
    exif[274] = orientation
    if taken:
        exif.get_ifd(0x8769)[36867] = taken
    if lat is not None and lon is not None:
        gps = exif.get_ifd(0x8825)
        gps[1] = "N" if lat >= 0 else "S"
        gps[2] = _dms(abs(lat))
        gps[3] = "E" if lon >= 0 else "W"
        gps[4] = _dms(abs(lon))
    return image, exif


def jpeg_bytes(**kwargs) -> bytes:
    image, exif = make_image(**kwargs)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=95, exif=exif)
    return buffer.getvalue()


def heic_bytes(**kwargs) -> bytes:
    image, exif = make_image(**kwargs)
    buffer = io.BytesIO()
    image.save(buffer, "HEIF", exif=exif.tobytes())
    return buffer.getvalue()


def mpo_bytes() -> bytes:
    main = Image.new("RGB", (32, 24), (255, 0, 0))
    gain = Image.new("RGB", (32, 24), (0, 0, 255))
    exif = main.getexif()
    exif.get_ifd(0x8769)[36867] = "2026:11:19 15:04:00"
    buffer = io.BytesIO()
    main.save(buffer, format="MPO", save_all=True, append_images=[gain], exif=exif.tobytes())
    return buffer.getvalue()


@contextmanager
def serve(
    tmp_path: Path,
    *,
    max_bytes=50 * 1024 * 1024,
    frame_size=(320, 180),
    transport=None,
    today=None,
    dates_file=None,
):
    tmp_path = Path(tmp_path)
    tmp_path.mkdir(parents=True, exist_ok=True)
    token = "test-token"
    token_file = tmp_path / "token"
    token_file.write_text(token + "\n", encoding="utf-8")
    token_file.chmod(0o600)
    originals = tmp_path / "originals"
    cache = tmp_path / "cache"
    dates = Path(dates_file) if dates_file is not None else tmp_path / "dates.json"
    config = Config(
        port=0,
        token=token,
        token_file=token_file,
        originals_dir=originals,
        cache_dir=cache,
        dates_file=dates,
        font_path=None,
        max_bytes=max_bytes,
        rescan_interval=0,
    )
    geocoder = Geocoder(
        cache / "geocode-cache.json",
        min_interval=0,
        transport=transport or flower_mound_transport,
    )
    library = Library(
        config,
        geocoder=geocoder,
        today=today or (lambda: date(2026, 12, 10)),
        frame_size=frame_size,
    )
    server = FrameServer(library, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    ctx = SimpleNamespace(
        base=f"http://127.0.0.1:{server.server_address[1]}",
        token=token,
        token_file=token_file,
        library=library,
        originals=originals,
        cache=cache,
        dates_file=dates,
        server=server,
        host=server.server_address[0],
    )
    try:
        yield ctx
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _dms(value: float):
    degrees = int(value)
    minutes_full = (value - degrees) * 60
    minutes = int(minutes_full)
    seconds = round((minutes_full - minutes) * 60 * 1000)
    return (IFDRational(degrees, 1), IFDRational(minutes, 1), IFDRational(seconds, 1000))
