import hashlib
import http.client
import io
import json
from pathlib import Path

from PIL import Image

from photo_frame.server import SESSION_COOKIE, SESSION_FUTURE_SKEW, SESSION_MAX_AGE, make_session, request_is_secure, session_ok
from tests.conftest import heic_bytes, jpeg_bytes, request, serve

THANKSGIVING = "🦃 Thanksgiving 2026 \u00b7 Flower Mound, TX"


def test_session_cookie_expires_and_rejects_tampering():
    token = "test-token"
    now = 1_700_000_000
    cookie = make_session(token, now)
    assert session_ok(cookie, token, now)
    assert session_ok(cookie, token, now + SESSION_MAX_AGE)
    assert not session_ok(cookie, token, now + SESSION_MAX_AGE + 1)
    assert not session_ok(cookie, token, now - SESSION_FUTURE_SKEW - 1)
    issued, signature = cookie.split(".", 1)
    assert not session_ok(f"{int(issued) + 1}.{signature}", token, now)
    assert not session_ok(f"{issued}.{'0' * len(signature)}", token, now)
    assert not session_ok("1.ab", token, now)
    assert not session_ok(cookie, "other-token", now)
    assert request_is_secure({"X-Forwarded-Proto": "HTTPS"})
    assert request_is_secure({"X-Forwarded-Proto": "https, http"})
    assert not request_is_secure({"X-Forwarded-Proto": "http"})
    assert not request_is_secure({})


def test_home_is_a_sign_in_form_until_login(tmp_path):
    with serve(tmp_path) as ctx:
        status, body, headers = call(ctx, "GET", "/")
        assert status == 200
        assert _header(headers, "content-type").startswith("text/html")
        assert "no-store" in _header(headers, "cache-control")
        lower = body.lower()
        assert b'id="token"' in body
        assert b'type="password"' in body
        assert b"sign in" in lower
        assert b"sign out" not in lower
        assert b"<script src" not in lower
        assert b"https://" not in lower
        assert b"http://" not in lower
        assert b"cdn" not in lower

        status, raw, headers = call(
            ctx,
            "POST",
            "/api/login",
            body=json.dumps({"token": "nope"}).encode(),
            headers={"Content-Type": "application/json"},
        )
        assert status == 401
        assert _set_cookie(headers) is None

        status, raw, headers = call(
            ctx,
            "POST",
            "/api/login",
            body=b"{",
            headers={"Content-Type": "application/json"},
        )
        assert status == 400

        status, raw, headers = call(
            ctx,
            "POST",
            "/api/login",
            body=json.dumps({"token": ctx.token}).encode(),
            headers={"Content-Type": "application/json"},
        )
        assert status == 200
        assert json.loads(raw) == {"ok": True}
        baked = _set_cookie(headers)
        assert baked is not None
        assert "HttpOnly" in baked
        assert "SameSite=Strict" in baked
        assert "Path=/" in baked
        assert f"Max-Age={SESSION_MAX_AGE}" in baked
        assert "Secure" not in baked
        pair = baked.split(";", 1)[0]
        name, value = pair.split("=", 1)
        assert name == SESSION_COOKIE
        assert session_ok(value, ctx.token)

        status, body, _headers = call(ctx, "GET", "/", headers={"Cookie": pair})
        assert status == 200
        assert b"Sign out" in body
        assert b"Upload" in body
        assert b'id="token"' not in body
        assert b'img.loading = "lazy"' in body

        status, raw, headers = call(
            ctx,
            "POST",
            "/api/login",
            body=json.dumps({"token": ctx.token}).encode(),
            headers={"Content-Type": "application/json", "X-Forwarded-Proto": "https"},
        )
        secure = _set_cookie(headers)
        assert secure is not None
        assert "Secure" in secure

        status, raw, headers = call(ctx, "POST", "/api/logout", headers={"Cookie": pair, "X-Forwarded-Proto": "https"})
        assert status == 200
        cleared = _set_cookie(headers)
        assert cleared is not None
        assert "Max-Age=0" in cleared
        assert "HttpOnly" in cleared
        assert "Secure" in cleared


def test_gallery_requires_auth_and_lists_uploads(tmp_path):
    older = jpeg_bytes(taken="2026:01:05 09:00:00")
    newer = jpeg_bytes(taken="2026:11:26 15:04:00", lat=33.014, lon=-97.097)
    plain = jpeg_bytes()
    with serve(tmp_path) as ctx:
        status, _body = request("GET", ctx.base + "/api/photos")
        assert status == 401
        status, _body = request("DELETE", ctx.base + "/api/photos/missing.jpg")
        assert status == 401
        status, _body = request("POST", ctx.base + "/api/rebuild", data=b"")
        assert status == 401
        status, body = request(
            "GET",
            ctx.base + "/api/photos",
            headers={"Cookie": f"{SESSION_COOKIE}=1.deadbeef"},
        )
        assert status == 401
        assert ctx.token.encode() not in body

        for payload, filename in (
            (older, "older.jpg"),
            (newer, "newer.jpg"),
            (plain, "plain.jpg"),
        ):
            status, raw = request(
                "POST",
                ctx.base + "/upload",
                token=ctx.token,
                data=payload,
                headers={"X-Filename": filename},
            )
            assert status == 200, raw

        status, raw = request("GET", ctx.base + "/api/photos", token=ctx.token)
        assert status == 200
        photos = json.loads(raw)
        assert [item["date"] for item in photos] == ["2026-11-26", "2026-01-05", ""]
        holiday = photos[0]
        assert holiday["caption"] == THANKSGIVING
        assert holiday["location"] == "Flower Mound, TX"
        assert holiday["render_url"].startswith("/photos/" + holiday["filename"])
        assert holiday["size_bytes"] == (ctx.cache / holiday["filename"]).stat().st_size
        rendered = (ctx.cache / holiday["filename"]).read_bytes()
        with Image.open(io.BytesIO(rendered)) as image:
            assert image.size == (320, 180)
            assert _has_white(image)

        cookie = _login_cookie(ctx)
        status, raw = request("GET", ctx.base + "/api/photos", headers={"Cookie": cookie})
        assert status == 200
        assert json.loads(raw)[0]["filename"] == holiday["filename"]

        status, photo = request("GET", ctx.base + holiday["render_url"], headers={"Cookie": cookie})
        assert status == 200
        assert photo == rendered

        upload = jpeg_bytes(taken="2024:02:14 08:00:00")
        status, raw = request(
            "POST",
            ctx.base + "/upload",
            data=upload,
            headers={"Cookie": cookie, "X-Filename": "valentine.jpg"},
        )
        assert status == 200, raw
        body = json.loads(raw)
        assert body["caption"] == "❤️ Valentine's Day 2024"
        original = ctx.originals / body["filename"]
        assert original.read_bytes() == upload

        status, raw = request(
            "DELETE",
            ctx.base + "/api/photos/" + body["rendered"],
            headers={"Cookie": cookie},
        )
        assert status == 200
        assert json.loads(raw) == {"deleted": body["rendered"]}
        assert not original.exists()
        assert not (ctx.cache / body["rendered"]).exists()
        assert not (ctx.cache / f"{Path(body['rendered']).stem}.meta.json").exists()

        status, _body = request(
            "DELETE",
            ctx.base + "/api/photos/" + body["rendered"],
            headers={"Cookie": cookie},
        )
        assert status == 404


def test_delete_rejects_traversal_and_removes_heic_originals(tmp_path):
    secret = tmp_path / "secret.jpg"
    secret.write_bytes(b"nope")
    data = heic_bytes(taken="2026:07:04 12:00:00", lat=33.014, lon=-97.097)
    with serve(tmp_path) as ctx:
        status, raw = request(
            "POST",
            ctx.base + "/upload",
            token=ctx.token,
            data=data,
            headers={"X-Filename": "IMG.HEIC", "Content-Type": "image/heic"},
        )
        assert status == 200, raw
        uploaded = json.loads(raw)
        assert uploaded["caption"] == "🎆 4th of July 2026 \u00b7 Flower Mound, TX"
        assert uploaded["filename"].endswith(".heic")
        original_bytes = (ctx.originals / uploaded["filename"]).read_bytes()

        for path in (
            "/api/photos/..%2Fsecret.jpg",
            "/api/photos/%2e%2e%2fsecret.jpg",
            "/api/photos/foo%2Fbar.jpg",
            "/api/photos/foo/bar.jpg",
            "/api/photos/",
        ):
            status, raw = request("DELETE", ctx.base + path, token=ctx.token)
            assert status == 400, (path, raw)
        assert secret.read_bytes() == b"nope"
        assert (ctx.originals / uploaded["filename"]).read_bytes() == original_bytes

        status, raw = request("DELETE", ctx.base + "/api/photos/missing.jpg", token=ctx.token)
        assert status == 404

        status, raw = request(
            "DELETE",
            ctx.base + "/api/photos/" + uploaded["rendered"],
            token=ctx.token,
        )
        assert status == 200
        assert json.loads(raw) == {"deleted": uploaded["rendered"]}
        assert not (ctx.originals / uploaded["filename"]).exists()
        assert not (ctx.cache / uploaded["rendered"]).exists()


def test_rebuild_refreshes_captions_without_touching_originals(tmp_path):
    data = jpeg_bytes(taken="2026:11:26 15:04:00", lat=33.014, lon=-97.097)
    with serve(tmp_path) as ctx:
        status, raw = request(
            "POST",
            ctx.base + "/upload",
            token=ctx.token,
            data=data,
            headers={"X-Filename": "holiday.jpg"},
        )
        uploaded = json.loads(raw)
        assert status == 200
        assert uploaded["caption"] == THANKSGIVING
        original = ctx.originals / uploaded["filename"]
        assert original.read_bytes() == data
        before = hashlib.sha256((ctx.cache / uploaded["rendered"]).read_bytes()).hexdigest()

        ctx.dates_file.write_text(
            json.dumps([{"month": 11, "day": 26, "emoji": "🎂", "label": "Birthday {year}"}]),
            encoding="utf-8",
        )
        status, raw = request("POST", ctx.base + "/api/rebuild", token=ctx.token, data=b"")
        stats = json.loads(raw)
        assert status == 200
        assert stats["rendered"] == 1
        assert stats["kept"] == 0
        assert original.read_bytes() == data
        manifest = _manifest(ctx)
        assert manifest[0]["caption"] == "🎂 Birthday 2026 \u00b7 Flower Mound, TX"
        assert manifest[0]["sha256"] != before

        cookie = _login_cookie(ctx)
        status, raw = request("POST", ctx.base + "/api/rebuild", data=b"", headers={"Cookie": cookie})
        assert status == 200


def test_stale_render_version_rebuilds_on_rescan(tmp_path):
    data = jpeg_bytes(taken="2026:01:05 09:00:00")
    with serve(tmp_path) as ctx:
        status, raw = request(
            "POST",
            ctx.base + "/upload",
            token=ctx.token,
            data=data,
            headers={"X-Filename": "plain.jpg"},
        )
        uploaded = json.loads(raw)
        assert status == 200
        meta_path = ctx.cache / f"{Path(uploaded['rendered']).stem}.meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta.pop("render_version", None)
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
        status, raw = request("POST", ctx.base + "/rescan", token=ctx.token, data=b"")
        stats = json.loads(raw)
        assert status == 200
        assert stats["rendered"] == 1
        assert stats["kept"] == 0
        rebuilt = json.loads(meta_path.read_text(encoding="utf-8"))
        from photo_frame.imaging import RENDER_VERSION

        assert rebuilt["render_version"] == RENDER_VERSION


def test_rescan_picks_up_a_newer_dates_file(tmp_path):
    data = jpeg_bytes(taken="2026:01:05 09:00:00")
    with serve(tmp_path) as ctx:
        status, raw = request(
            "POST",
            ctx.base + "/upload",
            token=ctx.token,
            data=data,
            headers={"X-Filename": "plain.jpg"},
        )
        uploaded = json.loads(raw)
        assert uploaded["caption"] == "Jan 5, 2026"
        original = (ctx.originals / uploaded["filename"]).read_bytes()
        ctx.dates_file.write_text(
            json.dumps([{"month": 1, "day": 5, "emoji": "🎂", "label": "Birthday {year}"}]),
            encoding="utf-8",
        )
        status, raw = request("POST", ctx.base + "/rescan", token=ctx.token, data=b"")
        stats = json.loads(raw)
        assert status == 200
        assert stats["rendered"] == 1
        assert stats["kept"] == 0
        names = {item["filename"]: item["caption"] for item in _manifest(ctx)}
        assert names[uploaded["rendered"]] == "🎂 Birthday 2026"
        assert (ctx.originals / uploaded["filename"]).read_bytes() == original


def call(ctx, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection(ctx.host, ctx.server.server_address[1], timeout=60)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        return response.status, response.read(), response.getheaders()
    finally:
        conn.close()


def _header(headers, name):
    for key, value in headers:
        if key.lower() == name:
            return value
    return ""


def _set_cookie(headers):
    for key, value in headers:
        if key.lower() == "set-cookie":
            return value
    return None


def _login_cookie(ctx):
    status, _body, headers = call(
        ctx,
        "POST",
        "/api/login",
        body=json.dumps({"token": ctx.token}).encode(),
        headers={"Content-Type": "application/json"},
    )
    assert status == 200
    baked = _set_cookie(headers)
    assert baked is not None
    return baked.split(";", 1)[0]


def _manifest(ctx):
    status, raw = request("GET", ctx.base + "/manifest.json", token=ctx.token)
    assert status == 200
    return json.loads(raw)


def _has_white(image):
    for y in range(0, image.size[1], 2):
        for x in range(0, image.size[0], 2):
            red, green, blue = image.getpixel((x, y))
            if red > 245 and green > 245 and blue > 245:
                return True
    return False
