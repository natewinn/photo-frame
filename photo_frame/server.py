"""Localhost HTTP service.

Bearer tokens stay valid for the shortcut and Home Assistant. The gallery
also accepts an HMAC session cookie from POST /api/login. GET /healthz and
the sign-in page do not require either.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import signal
import ssl
import threading
import time
import urllib.parse
from email.parser import BytesParser
from email.policy import default as email_policy

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from photo_frame.config import Config, ConfigError
from photo_frame.errors import BadRequest, PayloadTooLarge
from photo_frame.library import Library
from photo_frame.pages import home_page

log = logging.getLogger(__name__)

BIND_HOST = "127.0.0.1"
SESSION_COOKIE = "frame_session"
SESSION_MAX_AGE = 180 * 24 * 60 * 60
SESSION_FUTURE_SKEW = 300


def secrets_match(presented: str, expected: str) -> bool:
    """Compare two secrets in constant time, independent of their lengths."""
    return hmac.compare_digest(
        hashlib.sha256(presented.encode("utf-8")).digest(),
        hashlib.sha256(expected.encode("utf-8")).digest(),
    )


def bearer_ok(header: str | None, expected: str) -> bool:
    """Compare Authorization to the token in constant time."""
    presented = ""
    if header:
        scheme, _, rest = header.partition(" ")
        if scheme.lower() == "bearer":
            presented = rest.strip()
    return secrets_match(presented, expected)


def make_session(token: str, now: float | None = None) -> str:
    """HMAC cookie value. The token is the key and is not stored in the cookie."""
    issued = int(time.time() if now is None else now)
    message = str(issued).encode("ascii")
    signature = hmac.new(token.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return f"{issued}.{signature}"


def session_ok(value: str | None, token: str, now: float | None = None) -> bool:
    """True when the cookie signature matches and it is within 180 days."""
    if not value or "." not in value:
        return False
    issued_text, signature = value.split(".", 1)
    if len(issued_text) > 12 or not issued_text.isdigit() or not signature:
        return False
    expected = hmac.new(token.encode("utf-8"), issued_text.encode("ascii"), hashlib.sha256).hexdigest()
    if len(signature) != len(expected) or not hmac.compare_digest(signature, expected):
        return False
    issued = int(issued_text)
    current = int(time.time() if now is None else now)
    if issued > current + SESSION_FUTURE_SKEW:
        return False
    if current - issued > SESSION_MAX_AGE:
        return False
    return True


def session_cookie(value: str, *, secure: bool, clear: bool = False) -> str:
    parts = [
        f"{SESSION_COOKIE}={value}",
        "HttpOnly",
        "SameSite=Strict",
        "Path=/",
        "Max-Age=0" if clear else f"Max-Age={SESSION_MAX_AGE}",
    ]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def cookie_value(header: str | None, name: str) -> str:
    if not header:
        return ""
    for piece in header.split(";"):
        key, sep, value = piece.strip().partition("=")
        if sep and key == name:
            return value
    return ""


def request_is_secure(headers, connection=None) -> bool:
    raw = ""
    if headers is not None:
        raw = headers.get("X-Forwarded-Proto") or ""
    if raw.split(",")[0].strip().lower() == "https":
        return True
    return isinstance(connection, ssl.SSLSocket)


def clean_filename(value: str | None) -> str | None:
    if not value:
        return None
    name = value.replace("\\", "/").split("/")[-1].replace("\x00", "").strip()
    if not name or name in {".", ".."}:
        return None
    return name[:255]


def clean_description(value: str | None) -> str | None:
    if not value:
        return None
    text = " ".join(value.replace("\x00", " ").split())
    return text[:200] or None


def parse_multipart(content_type: str, body: bytes) -> tuple[list[tuple[str, bytes]], dict[str, str]]:
    """Return file parts and text fields from a multipart/form-data body."""
    header = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
    message = BytesParser(policy=email_policy).parsebytes(header + body)
    if not message.is_multipart():
        raise BadRequest("expected multipart upload")
    files: list[tuple[str, bytes]] = []
    fields: dict[str, str] = {}
    for part in message.iter_parts():
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        filename = part.get_filename()
        name = part.get_param("name", header="content-disposition")
        if filename:
            files.append((filename, payload))
        elif name:
            fields[str(name)] = payload.decode("utf-8", "replace")
    return files, fields


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "WinnPhotoFrame/1.0"

    def address_string(self) -> str:
        return self.client_address[0]

    def log_message(self, fmt: str, *args) -> None:
        log.info("%s - " + fmt, self.address_string(), *args)

    def do_GET(self) -> None:
        try:
            self._get()
        except BadRequest as exc:
            self._json(400, {"error": str(exc)})
        except Exception:
            log.exception("GET failed")
            self._json(500, {"error": "internal error"})

    def do_POST(self) -> None:
        try:
            self._post()
        except PayloadTooLarge:
            self._json(413, {"error": f"upload exceeds {_limit_text(self.server.library.config.max_bytes)}"})
        except BadRequest as exc:
            self._json(400, {"error": str(exc)})
        except Exception:
            log.exception("POST failed")
            self._json(500, {"error": "internal error"})

    def do_DELETE(self) -> None:
        try:
            self._delete()
        except BadRequest as exc:
            self._json(400, {"error": str(exc)})
        except FileNotFoundError:
            self._json(404, {"error": "not found"})
        except Exception:
            log.exception("DELETE failed")
            self._json(500, {"error": "internal error"})

    def _get(self) -> None:
        path = _path(self.path)
        if path == "/healthz":
            self._json(200, {"ok": True})
            return
        if path == "/":
            self._home()
            return
        if path == "/api/photos":
            if not self._accepted():
                self._json(401, {"error": "unauthorized"})
                return
            self._json(200, self.server.library.list_photos())
            return
        if path.startswith("/photos/"):
            if not self._accepted():
                self._json(401, {"error": "unauthorized"})
                return
            self._photo(path[len("/photos/") :])
            return
        if not self._authorized():
            self._json(401, {"error": "unauthorized"})
            return
        if path == "/manifest.json":
            self._json(200, self.server.library.manifest())
            return
        self._json(404, {"error": "not found"})

    def _post(self) -> None:
        path, query = _split(self.path)
        if path == "/api/login":
            self._login()
            return
        if path == "/api/logout":
            self._logout()
            return
        if path == "/upload":
            if not self._accepted():
                self._json(401, {"error": "unauthorized"})
                return
            self._upload(query)
            return
        if path == "/api/rebuild":
            if not self._accepted():
                self._json(401, {"error": "unauthorized"})
                return
            self._json(200, self.server.library.rebuild())
            return
        if not self._authorized():
            self._json(401, {"error": "unauthorized"})
            return
        if path == "/rescan":
            self._json(200, self.server.library.reconcile())
            return
        self._json(404, {"error": "not found"})

    def _delete(self) -> None:
        path = _path(self.path)
        prefix = "/api/photos/"
        if not path.startswith(prefix):
            self._json(404, {"error": "not found"})
            return
        if not self._accepted():
            self._json(401, {"error": "unauthorized"})
            return
        name = path[len(prefix) :]
        if not name:
            raise BadRequest("invalid filename")
        self._json(200, {"deleted": self.server.library.delete_photo(name)})

    def _home(self) -> None:
        self._html(200, home_page(signed_in=self._session_ok()))

    def _login(self) -> None:
        body = self._read_limited()
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BadRequest("expected json") from exc
        if not isinstance(payload, dict):
            raise BadRequest("expected json")
        token = payload.get("token")
        presented = token.strip() if isinstance(token, str) else ""
        expected = self.server.library.config.token
        if not secrets_match(presented, expected):
            self._json(401, {"error": "unauthorized"})
            return
        self._json(
            200,
            {"ok": True},
            set_cookie=session_cookie(make_session(expected), secure=self._secure()),
        )

    def _logout(self) -> None:
        self._json(200, {"ok": True}, set_cookie=session_cookie("", secure=self._secure(), clear=True))

    def _upload(self, query: str) -> None:
        content_type = self.headers.get("Content-Type", "")
        body = self._read_limited()
        filename = clean_filename(self.headers.get("X-Filename"))
        description = clean_description(self.headers.get("X-Description") or self.headers.get("Description"))
        if content_type.lower().startswith("multipart/form-data"):
            files, fields = parse_multipart(content_type, body)
            if not files:
                raise BadRequest("missing file")
            filename = clean_filename(files[0][0]) or filename
            description = description or clean_description(fields.get("description"))
            data = files[0][1]
        else:
            data = body
        description = description or clean_description(_query_one(query, "description"))
        filename = filename or clean_filename(_query_one(query, "filename"))
        self._json(200, self.server.library.ingest_bytes(data, filename=filename, description=description))

    def _photo(self, name: str) -> None:
        try:
            data = self.server.library.photo_bytes(name)
        except FileNotFoundError:
            self._json(404, {"error": "not found"})
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self) -> bool:
        return bearer_ok(self.headers.get("Authorization"), self.server.library.config.token)

    def _session_ok(self) -> bool:
        token = self.server.library.config.token
        return session_ok(cookie_value(self.headers.get("Cookie"), SESSION_COOKIE), token)

    def _accepted(self) -> bool:
        return self._authorized() or self._session_ok()

    def _secure(self) -> bool:
        return request_is_secure(self.headers, self.connection)

    def _read_limited(self) -> bytes:
        limit = self.server.library.config.max_bytes
        raw = self.headers.get("Content-Length")
        if raw is None:
            data = self.rfile.read(limit + 1)
            if len(data) > limit:
                raise PayloadTooLarge()
            return data
        try:
            length = int(raw)
        except ValueError as exc:
            raise BadRequest("invalid content length") from exc
        if length < 0:
            raise BadRequest("invalid content length")
        if length > limit:
            raise PayloadTooLarge()
        data = self.rfile.read(length)
        if len(data) != length:
            raise BadRequest("truncated upload")
        return data

    def _json(self, code: int, obj, set_cookie: str | None = None) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        if set_cookie:
            self.send_header("Set-Cookie", set_cookie)
        self.end_headers()
        self.wfile.write(data)

    def _html(self, code: int, html: str) -> None:
        data = html.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


class FrameServer(ThreadingHTTPServer):
    """HTTP server bound to 127.0.0.1. Tailscale serve publishes it."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, library: Library, port: int):
        super().__init__((BIND_HOST, port), Handler)
        self.library = library


def main(argv: list[str] | None = None) -> int:
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    if args:
        print(
            "photo-frame reads settings from the environment and takes no arguments.",
            file=sys.stderr,
        )
        return 2
    try:
        config = Config.from_env()
    except ConfigError as exc:
        print(f"photo-frame: {exc}", file=sys.stderr)
        return 1

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    library = Library(config)
    try:
        log.info("startup reconcile %s", library.reconcile())
    except Exception:
        log.exception("startup reconcile failed")

    server = FrameServer(library, config.port)
    stop = threading.Event()

    def _stop(signum, _frame) -> None:
        log.info("shutting down on signal %s", signum)
        stop.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    if config.rescan_interval > 0:
        threading.Thread(
            target=_periodic,
            args=(library, config.rescan_interval, stop),
            name="photo-frame-rescan",
            daemon=True,
        ).start()
    host, port = server.server_address
    log.info("listening on http://%s:%s", host, port)
    try:
        server.serve_forever()
    finally:
        stop.set()
        server.server_close()
    return 0


def _periodic(library: Library, interval: float, stop: threading.Event) -> None:
    while not stop.wait(interval):
        try:
            library.reconcile()
        except Exception:
            log.exception("periodic reconcile failed")


def _split(raw: str) -> tuple[str, str]:
    parsed = urllib.parse.urlsplit(raw)
    return urllib.parse.unquote(parsed.path), parsed.query


def _path(raw: str) -> str:
    return _split(raw)[0]


def _query_one(query: str, key: str) -> str | None:
    values = urllib.parse.parse_qs(query, keep_blank_values=False).get(key)
    if not values:
        return None
    return values[0]


def _limit_text(max_bytes: int) -> str:
    mebibyte = 1024 * 1024
    if max_bytes % mebibyte == 0:
        return f"{max_bytes // mebibyte} MB"
    return f"{max_bytes} bytes"
