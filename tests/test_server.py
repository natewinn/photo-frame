import hashlib
import io
import json

import pytest
from PIL import Image

from photo_frame.errors import BadRequest
from photo_frame.library import extension_for, slugify
from tests.conftest import heic_bytes, jpeg_bytes, request, serve

CAPTION = "Nov 19, 2026 \u00b7 Flower Mound, TX"


def test_slug_and_extension():
    assert slugify("Kids' Practice!") == "kids-practice"
    assert slugify("São Paulo") == "sao-paulo"
    assert slugify("IMG_3744") == "img-3744"
    assert slugify("   ") == ""
    assert extension_for("IMG_3744.HEIC", "HEIF") == ".heic"
    assert extension_for("gain.jpg", "MPO") == ".jpg"
    assert extension_for("notes.txt", "JPEG") == ".jpg"


def test_server_binds_loopback_and_healthz_is_open(tmp_path):
    with serve(tmp_path) as ctx:
        assert ctx.host == "127.0.0.1"
        status, body = request("GET", ctx.base + "/healthz")
        assert status == 200
        assert json.loads(body) == {"ok": True}
        status, body = request("GET", ctx.base + "/healthz", token="nope")
        assert status == 200
        assert json.loads(body) == {"ok": True}


def test_auth_required_on_every_route_except_healthz(tmp_path):
    with serve(tmp_path) as ctx:
        data = jpeg_bytes()
        for method, url, payload in (
            ("GET", ctx.base + "/manifest.json", None),
            ("GET", ctx.base + "/photos/missing.jpg", None),
            ("POST", ctx.base + "/upload", data),
            ("POST", ctx.base + "/rescan", b""),
        ):
            status, body = request(method, url, data=payload)
            assert status == 401, url
            assert ctx.token.encode() not in body
            status, body = request(method, url, token="test-tokex", data=payload)
            assert status == 401, url
            status, body = request(method, url, token="nope", data=payload)
            assert status == 401, url


def test_upload_saves_original_bytes_and_serves_the_render(tmp_path):
    data = jpeg_bytes(taken="2026:11:19 15:04:00", lat=33.014, lon=-97.097)
    with serve(tmp_path) as ctx:
        status, raw = request(
            "POST",
            ctx.base + "/upload",
            token=ctx.token,
            data=data,
            headers={"Content-Type": "image/jpeg", "X-Filename": "IMG_3744.JPG"},
        )
        assert status == 200
        body = json.loads(raw)
        assert body == {
            "filename": "2026-11-19_flower-mound.jpg",
            "caption": CAPTION,
            "rendered": "2026-11-19_flower-mound.jpg",
        }
        assert (ctx.originals / body["filename"]).read_bytes() == data

        status, raw = request("GET", ctx.base + "/manifest.json", token=ctx.token)
        assert status == 200
        manifest = json.loads(raw)
        assert len(manifest) == 1
        item = manifest[0]
        rendered = (ctx.cache / item["filename"]).read_bytes()
        assert item["filename"] == body["rendered"]
        assert item["caption"] == CAPTION
        assert item["size"] == len(rendered)
        assert item["sha256"] == hashlib.sha256(rendered).hexdigest()
        assert isinstance(item["mtime"], int)

        status, photo = request("GET", ctx.base + "/photos/" + item["filename"], token=ctx.token)
        assert status == 200
        assert photo == rendered
        with Image.open(io.BytesIO(photo)) as image:
            assert image.size == (320, 180)
            assert image.format == "JPEG"


def test_description_sets_the_slug_and_not_the_caption(tmp_path):
    data = jpeg_bytes(taken="2026:11:19 15:04:00", lat=33.014, lon=-97.097)
    with serve(tmp_path) as ctx:
        status, raw = request(
            "POST",
            ctx.base + "/upload?description=Kids%20Practice",
            token=ctx.token,
            data=data,
            headers={"Content-Type": "image/jpeg"},
        )
        body = json.loads(raw)
        assert status == 200
        assert body["filename"] == "2026-11-19_kids-practice.jpg"
        assert body["caption"] == CAPTION

        status, raw = request(
            "POST",
            ctx.base + "/upload",
            token=ctx.token,
            data=data,
            headers={"Content-Type": "image/jpeg", "X-Description": "Kids Practice"},
        )
        body = json.loads(raw)
        assert status == 200
        assert body["filename"] == "2026-11-19_kids-practice-2.jpg"
        assert body["caption"] == CAPTION


def test_date_only_and_missing_exif(tmp_path):
    with serve(tmp_path) as ctx:
        dated = jpeg_bytes(taken="2026:11:19 15:04:00")
        status, raw = request(
            "POST",
            ctx.base + "/upload",
            token=ctx.token,
            data=dated,
            headers={"X-Filename": "IMG_3744.JPG"},
        )
        body = json.loads(raw)
        assert status == 200
        assert body["filename"] == "2026-11-19_img-3744.jpg"
        assert body["caption"] == "Nov 19, 2026"

        plain = jpeg_bytes()
        status, raw = request(
            "POST",
            ctx.base + "/upload",
            token=ctx.token,
            data=plain,
            headers={"X-Filename": "IMG_3744.JPG"},
        )
        body = json.loads(raw)
        assert status == 200
        assert body["filename"] == "2026-12-10_img-3744.jpg"
        assert body["caption"] == ""


def test_filename_header_cannot_escape_the_originals_directory(tmp_path):
    data = jpeg_bytes()
    with serve(tmp_path) as ctx:
        status, raw = request(
            "POST",
            ctx.base + "/upload",
            token=ctx.token,
            data=data,
            headers={"X-Filename": "../../etc/passwd.jpg"},
        )
        body = json.loads(raw)
        assert status == 200
        assert body["filename"] == "2026-12-10_passwd.jpg"
        assert (ctx.originals / body["filename"]).read_bytes() == data
        assert list(ctx.originals.glob("*.jpg")) == [ctx.originals / body["filename"]]


def test_multipart_upload_keeps_the_file_bytes(tmp_path):
    data = jpeg_bytes(taken="2026:11:19 15:04:00", lat=33.014, lon=-97.097)
    body, content_type = _multipart(data, "IMG_3744.JPG", "Kids Practice")
    with serve(tmp_path) as ctx:
        status, raw = request(
            "POST",
            ctx.base + "/upload",
            token=ctx.token,
            data=body,
            headers={"Content-Type": content_type},
        )
        uploaded = json.loads(raw)
        assert status == 200, raw
        assert uploaded["filename"] == "2026-11-19_kids-practice.jpg"
        assert uploaded["caption"] == CAPTION
        assert (ctx.originals / uploaded["filename"]).read_bytes() == data


def test_heic_upload(tmp_path):
    data = heic_bytes(taken="2026:11:19 15:04:00", lat=33.014, lon=-97.097)
    with serve(tmp_path) as ctx:
        status, raw = request(
            "POST",
            ctx.base + "/upload",
            token=ctx.token,
            data=data,
            headers={"Content-Type": "image/heic", "X-Filename": "IMG_3744.HEIC"},
        )
        body = json.loads(raw)
        assert status == 200, raw
        assert body["filename"] == "2026-11-19_flower-mound.heic"
        assert body["caption"] == CAPTION
        assert (ctx.originals / body["filename"]).read_bytes() == data
        assert (ctx.cache / body["rendered"]).is_file()


def test_rejects_non_images_and_oversize_uploads(tmp_path):
    png = io.BytesIO()
    Image.new("RGB", (8, 8), (1, 2, 3)).save(png, "PNG")
    with serve(tmp_path) as ctx:
        status, raw = request("POST", ctx.base + "/upload", token=ctx.token, data=b"")
        assert status == 400
        assert b"empty" in raw

        status, raw = request("POST", ctx.base + "/upload", token=ctx.token, data=b"not a photo")
        assert status == 400
        assert b"not a supported image" in raw

        status, raw = request(
            "POST",
            ctx.base + "/upload",
            token=ctx.token,
            data=png.getvalue(),
            headers={"Content-Type": "image/png"},
        )
        assert status == 400
        assert b"unsupported" in raw

    with serve(tmp_path / "small", max_bytes=1024) as ctx:
        status, raw = request("POST", ctx.base + "/upload", token=ctx.token, data=b"x" * 2048)
        assert status == 413
        assert b"1024 bytes" in raw


def test_photo_paths_reject_traversal(tmp_path):
    secret = tmp_path / "secret.jpg"
    secret.write_bytes(b"nope")
    with serve(tmp_path) as ctx:
        link = ctx.cache / "link.jpg"
        link.symlink_to(secret)
        status, _ = request("GET", ctx.base + "/photos/link.jpg", token=ctx.token)
        assert status == 400

        outside = tmp_path / "outside.jpg"
        outside.write_bytes(jpeg_bytes())
        with pytest.raises(BadRequest):
            ctx.library.photo_path("../outside.jpg")
        for path in (
            "/photos/..%2Fsecret.jpg",
            "/photos/%2e%2e%2fsecret.jpg",
            "/photos/%252e%252e%252fsecret.jpg",
            "/photos/foo%2Fbar.jpg",
            "/photos/.hidden.jpg",
        ):
            status, raw = request("GET", ctx.base + path, token=ctx.token)
            assert status == 400, (path, raw)

        status, _ = request("GET", ctx.base + "/photos/missing.jpg", token=ctx.token)
        assert status == 404


def test_rescan_renders_new_files_and_prunes_deleted_originals(tmp_path):
    data = jpeg_bytes(taken="2026:11:19 15:04:00", lat=33.014, lon=-97.097)
    with serve(tmp_path) as ctx:
        status, raw = request(
            "POST",
            ctx.base + "/upload",
            token=ctx.token,
            data=data,
            headers={"X-Filename": "IMG_3744.JPG"},
        )
        uploaded = json.loads(raw)
        assert status == 200
        dropped = ctx.originals / "Vacation.jpg"
        dropped.write_bytes(jpeg_bytes(taken="2026:01:05 09:00:00", color=(10, 20, 30)))

        status, raw = request("POST", ctx.base + "/rescan", token=ctx.token, data=b"")
        stats = json.loads(raw)
        assert status == 200
        assert stats["rendered"] == 1
        assert stats["pruned"] == 0
        names = {item["filename"]: item["caption"] for item in _manifest(ctx)}
        assert names[uploaded["rendered"]] == CAPTION
        assert names["Vacation.jpg"] == "Jan 5, 2026"

        (ctx.originals / uploaded["filename"]).unlink()
        status, raw = request("POST", ctx.base + "/rescan", token=ctx.token, data=b"")
        stats = json.loads(raw)
        assert stats["pruned"] == 1
        names = {item["filename"] for item in _manifest(ctx)}
        assert names == {"Vacation.jpg"}
        assert not (ctx.cache / uploaded["rendered"]).exists()
        status, _ = request("GET", ctx.base + "/photos/" + uploaded["rendered"], token=ctx.token)
        assert status == 404
        assert (ctx.cache / "geocode-cache.json").is_file()


def test_rescan_rerenders_when_the_original_changes(tmp_path):
    with serve(tmp_path) as ctx:
        data = jpeg_bytes(taken="2026:11:19 15:04:00", lat=33.014, lon=-97.097, color=(20, 20, 20))
        _, raw = request(
            "POST",
            ctx.base + "/upload",
            token=ctx.token,
            data=data,
            headers={"X-Filename": "IMG_1.jpg"},
        )
        uploaded = json.loads(raw)
        before = _manifest(ctx)[0]["sha256"]
        replacement = jpeg_bytes(taken="2026:11:19 15:04:00", lat=33.014, lon=-97.097, color=(200, 10, 10))
        (ctx.originals / uploaded["filename"]).write_bytes(replacement)
        request("POST", ctx.base + "/rescan", token=ctx.token, data=b"")
        after = _manifest(ctx)[0]
        assert after["filename"] == uploaded["rendered"]
        assert after["sha256"] != before
        assert (ctx.originals / uploaded["filename"]).read_bytes() == replacement


def test_offline_geocode_falls_back_to_the_date(tmp_path):
    def offline(url, headers):
        raise __import__("urllib.error").URLError("offline")

    data = jpeg_bytes(taken="2026:11:19 15:04:00", lat=33.014, lon=-97.097)
    with serve(tmp_path, transport=offline) as ctx:
        status, raw = request(
            "POST",
            ctx.base + "/upload",
            token=ctx.token,
            data=data,
            headers={"X-Filename": "IMG_3744.JPG"},
        )
        body = json.loads(raw)
        assert status == 200
        assert body["caption"] == "Nov 19, 2026"
        assert body["filename"] == "2026-11-19_img-3744.jpg"


def _manifest(ctx):
    status, raw = request("GET", ctx.base + "/manifest.json", token=ctx.token)
    assert status == 200
    return json.loads(raw)


def _multipart(payload: bytes, filename: str, description: str):
    boundary = "----frame-boundary"
    body = b"".join(
        [
            f"--{boundary}\r\n".encode(),
            b'Content-Disposition: form-data; name="description"\r\n\r\n',
            description.encode() + b"\r\n",
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode(),
            b"Content-Type: image/jpeg\r\n\r\n",
            payload,
            f"\r\n--{boundary}--\r\n".encode(),
        ]
    )
    return body, f"multipart/form-data; boundary={boundary}"
