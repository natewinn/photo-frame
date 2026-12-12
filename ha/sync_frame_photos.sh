#!/bin/sh
# Pull rendered Samsung Frame photos from the Mac mini onto Home Assistant.
# POSIX sh plus the Python 3 standard library (no curl or jq). The Home
# Assistant container provides python3. The bearer token is read from a file
# and is never placed on the command line.
set -eu

if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif command -v python >/dev/null 2>&1; then
  PY=python
else
  echo "photo-frame: python3 is required" >&2
  exit 1
fi

exec "$PY" - "$@" <<'PY'
import hashlib
import json
import os
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = os.environ.get("PHOTO_FRAME_URL", "https://winn-mac-mini.tail528611.ts.net:8443").rstrip("/")
TOKEN_FILE = Path(os.environ.get("PHOTO_FRAME_TOKEN_FILE", "/config/.photo_frame_token"))
DEST = Path(os.environ.get("PHOTO_FRAME_DEST", "/media/frame"))


def fail(message):
    print("photo-frame: " + message, file=sys.stderr)
    sys.exit(1)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def safe_name(name):
    if not name or name.startswith(".") or name != Path(name).name:
        return False
    if "/" in name or "\\" in name or "\x00" in name:
        return False
    return True


def main():
    if not TOKEN_FILE.is_file():
        fail("token file missing: %s" % TOKEN_FILE)
    token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    if not token:
        fail("token file is empty")

    opener = urllib.request.build_opener(_NoRedirect)

    def fetch(url):
        request = urllib.request.Request(
            url,
            headers={"Authorization": "Bearer " + token, "User-Agent": "WinnPhotoFrameSync/1.0"},
        )
        try:
            with opener.open(request, timeout=120) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            fail("request failed (%s) for %s" % (exc.code, url.split("?", 1)[0]))

    try:
        manifest = json.loads(fetch(BASE + "/manifest.json").decode("utf-8"))
    except json.JSONDecodeError:
        fail("manifest was not valid JSON")
    if not isinstance(manifest, list):
        fail("manifest is not a list")

    DEST.mkdir(parents=True, exist_ok=True)
    keep = set()
    for item in manifest:
        if not isinstance(item, dict):
            fail("manifest entry is not an object")
        name = item.get("filename")
        digest = item.get("sha256")
        if not isinstance(name, str) or not isinstance(digest, str):
            fail("manifest entry is missing filename or sha256")
        if not safe_name(name):
            fail("unsafe filename in manifest")
        digest = digest.lower()
        keep.add(name)
        target = DEST / name
        if target.is_file() and not target.is_symlink() and sha256_file(target) == digest:
            continue
        data = fetch(BASE + "/photos/" + urllib.parse.quote(name))
        if sha256_bytes(data) != digest:
            fail("checksum mismatch for %s" % name)
        fd, tmpname = tempfile.mkstemp(prefix=".frame-", dir=str(DEST))
        tmpname = Path(tmpname)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmpname, 0o644)
            os.replace(tmpname, target)
            tmpname = None
        finally:
            if tmpname is not None:
                try:
                    os.unlink(tmpname)
                except OSError:
                    pass

    for path in list(DEST.iterdir()):
        if path.name in keep:
            continue
        if path.is_symlink() or path.is_file():
            path.unlink()


if __name__ == "__main__":
    main()
PY
