from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from tests.conftest import jpeg_bytes, request, serve

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ha" / "sync_frame_photos.sh"


def test_sync_downloads_changes_and_prunes(tmp_path):
    data = jpeg_bytes(taken="2026:11:19 15:04:00", lat=33.014, lon=-97.097)
    dest = tmp_path / "media"
    with serve(tmp_path / "server") as ctx:
        status, raw = request(
            "POST",
            ctx.base + "/upload",
            token=ctx.token,
            data=data,
            headers={"X-Filename": "IMG_3744.JPG"},
        )
        assert status == 200
        uploaded = json.loads(raw)

        first = _run(ctx, dest)
        assert first.returncode == 0, first.stderr
        saved = dest / uploaded["rendered"]
        assert saved.read_bytes() == (ctx.cache / uploaded["rendered"]).read_bytes()
        stamp = saved.stat().st_mtime_ns

        stray = dest / "stray.jpg"
        stray.write_bytes(b"not-a-real-photo")
        kept = dest / "notes"
        kept.mkdir()
        (kept / "keep.txt").write_text("leave me", encoding="utf-8")

        second = _run(ctx, dest)
        assert second.returncode == 0, second.stderr
        assert saved.stat().st_mtime_ns == stamp
        assert not stray.exists()
        assert (kept / "keep.txt").read_text(encoding="utf-8") == "leave me"

        (ctx.originals / uploaded["filename"]).unlink()
        status, _ = request("POST", ctx.base + "/rescan", token=ctx.token, data=b"")
        assert status == 200
        third = _run(ctx, dest)
        assert third.returncode == 0, third.stderr
        assert not saved.exists()
        assert (kept / "keep.txt").is_file()


def test_missing_token_file_fails(tmp_path):
    proc = subprocess.run(
        ["sh", str(SCRIPT)],
        env={
            **os.environ,
            "PHOTO_FRAME_TOKEN_FILE": str(tmp_path / "missing"),
            "PHOTO_FRAME_DEST": str(tmp_path / "out"),
            "PHOTO_FRAME_URL": "http://127.0.0.1:9",
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode != 0
    assert "token file missing" in proc.stderr


def test_auth_failure_does_not_print_the_token(tmp_path):
    secret = "super-secret-token-value"
    token_file = tmp_path / "token"
    token_file.write_text(secret + "\n", encoding="utf-8")
    dest = tmp_path / "media"
    with serve(tmp_path / "server") as ctx:
        proc = _run(ctx, dest, token_file=token_file)
    assert proc.returncode != 0
    assert secret not in proc.stderr
    assert secret not in proc.stdout
    assert "401" in proc.stderr


def _run(ctx, dest: Path, token_file: Path | None = None):
    env = os.environ.copy()
    env["PHOTO_FRAME_URL"] = ctx.base
    env["PHOTO_FRAME_TOKEN_FILE"] = str(token_file or ctx.token_file)
    env["PHOTO_FRAME_DEST"] = str(dest)
    return subprocess.run(
        ["sh", str(SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=60,
    )
