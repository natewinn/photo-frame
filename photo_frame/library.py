"""Originals, rendered JPEGs, and the startup reconcile."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path

from photo_frame.config import Config
from photo_frame.errors import BadRequest, PayloadTooLarge
from photo_frame.files import atomic_write
from photo_frame.geocode import Geocoder
from photo_frame.imaging import FRAME_SIZE, InvalidImage, caption_for, inspect_image, render_frame

log = logging.getLogger(__name__)

SOURCE_EXTS = {".jpg", ".jpeg", ".heic", ".heif", ".mpo"}
_SAFE_JPG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._()'-]{0,180}\.jpg$")
_SLUG = re.compile(r"[^a-z0-9]+")


def slugify(value: str, max_len: int = 48) -> str:
    """Lowercase ascii slug, empty when the text has no usable characters."""
    text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    text = _SLUG.sub("-", text.lower()).strip("-")
    if len(text) > max_len:
        text = text[:max_len].rstrip("-")
    return text


def extension_for(filename: str | None, fmt: str) -> str:
    fmt = fmt.upper()
    defaults = {"JPEG": ".jpg", "MPO": ".jpg", "HEIF": ".heic", "HEIC": ".heic"}
    compatible = {
        "JPEG": {".jpg", ".jpeg"},
        "MPO": {".jpg", ".jpeg", ".mpo"},
        "HEIF": {".heic", ".heif"},
        "HEIC": {".heic", ".heif"},
    }
    default = defaults.get(fmt, ".jpg")
    if not filename:
        return default
    ext = Path(filename).suffix.lower()
    if ext in compatible.get(fmt, set()):
        return ext
    return default


def allocate_name(directory: Path, stem: str, ext: str) -> Path:
    """Return a free path, appending -2, -3, ... when the name is taken."""
    candidate = directory / f"{stem}{ext}"
    if not candidate.exists():
        return candidate
    number = 2
    while number <= 10000:
        candidate = directory / f"{stem}-{number}{ext}"
        if not candidate.exists():
            return candidate
        number += 1
    raise RuntimeError(f"could not allocate a unique name for {stem}{ext}")


class Library:
    """Owns the originals directory and the rendered-JPEG cache."""

    def __init__(self, config: Config, geocoder: Geocoder | None = None, today=None, frame_size=FRAME_SIZE):
        self.config = config
        self.frame_size = frame_size
        self.today = today or (lambda: datetime.now().astimezone().date())
        self._lock = threading.Lock()
        self._ensure_dirs()
        self.geocoder = geocoder or Geocoder(config.cache_dir / "geocode-cache.json")

    def ingest_bytes(self, data: bytes, *, filename: str | None, description: str | None) -> dict:
        """Store original bytes unchanged, render a captioned JPEG, and name the file."""
        if not data:
            raise BadRequest("empty upload")
        if len(data) > self.config.max_bytes:
            raise PayloadTooLarge()
        with self._lock:
            self._ensure_dirs()
            tmp = self.config.originals_dir / f".upload-{uuid.uuid4().hex}.part"
            tmp.write_bytes(data)
            try:
                capture = inspect_image(tmp)
            except InvalidImage as exc:
                tmp.unlink(missing_ok=True)
                raise BadRequest(str(exc)) from exc
            except Exception:
                tmp.unlink(missing_ok=True)
                raise
            when = capture.taken.date() if capture.taken else self.today()
            place = self._lookup_place(capture, for_slug=not slugify(description or ""))
            stem = f"{when.isoformat()}_{self._slug(description, place, filename)}"
            final = allocate_name(self.config.originals_dir, stem, extension_for(filename, capture.fmt))
            os.replace(tmp, final)
            caption = caption_for(capture.taken, place.label() if place else None)
            rendered = self._write_render(final, caption)
            log.info("stored %s caption %r", final.name, caption)
            return {"filename": final.name, "caption": caption, "rendered": rendered.name}

    def reconcile(self) -> dict:
        """Render anything new or updated, and delete renders whose original is gone."""
        with self._lock:
            self._ensure_dirs()
            self._cleanup_parts()
            originals = self._list_originals()
            stems = {path.stem for path in originals}
            rendered = pruned = kept = failed = 0
            seen: set[str] = set()
            for src in originals:
                if src.stem in seen:
                    log.warning("skipping %s; another original already uses this name", src.name)
                    continue
                seen.add(src.stem)
                dest = self.config.cache_dir / f"{src.stem}.jpg"
                if self._current(src, dest, self._meta_path(src.stem)):
                    kept += 1
                    continue
                try:
                    self._render_source(src)
                    rendered += 1
                except Exception:
                    log.exception("failed to render %s", src.name)
                    failed += 1
            for jpg in list(self.config.cache_dir.glob("*.jpg")):
                if jpg.stem not in stems:
                    jpg.unlink(missing_ok=True)
                    self._meta_path(jpg.stem).unlink(missing_ok=True)
                    pruned += 1
            for meta in list(self.config.cache_dir.glob("*.meta.json")):
                stem = meta.name[: -len(".meta.json")]
                if stem not in stems or not (self.config.cache_dir / f"{stem}.jpg").is_file():
                    meta.unlink(missing_ok=True)
            stats = {"rendered": rendered, "pruned": pruned, "kept": kept, "failed": failed}
            log.info("reconcile %s", stats)
            return stats

    def manifest(self) -> list[dict]:
        with self._lock:
            if not self.config.cache_dir.is_dir():
                return []
            items = []
            for jpg in sorted(self.config.cache_dir.glob("*.jpg"), key=lambda path: path.name):
                if jpg.is_symlink():
                    continue
                caption = ""
                meta = self._meta_path(jpg.stem)
                if meta.is_file():
                    try:
                        caption = json.loads(meta.read_text(encoding="utf-8")).get("caption") or ""
                    except (OSError, json.JSONDecodeError):
                        caption = ""
                data = jpg.read_bytes()
                stat = jpg.stat()
                items.append(
                    {
                        "filename": jpg.name,
                        "sha256": hashlib.sha256(data).hexdigest(),
                        "size": stat.st_size,
                        "mtime": int(stat.st_mtime),
                        "caption": caption,
                    }
                )
            return items

    def photo_bytes(self, name: str) -> bytes:
        path = self.photo_path(name)
        try:
            return path.read_bytes()
        except FileNotFoundError:
            raise FileNotFoundError(name) from None

    def photo_path(self, name: str) -> Path:
        if not _SAFE_JPG.fullmatch(name):
            raise BadRequest("invalid filename")
        root = self.config.cache_dir.resolve()
        path = (root / name).resolve()
        if path.parent != root:
            raise BadRequest("invalid filename")
        if not path.is_file():
            raise FileNotFoundError(name)
        return path

    def _render_source(self, src: Path) -> None:
        capture = inspect_image(src)
        place = self._lookup_place(capture, for_slug=False)
        caption = caption_for(capture.taken, place.label() if place else None)
        self._write_render(src, caption)

    def _write_render(self, src: Path, caption: str) -> Path:
        dest = self.config.cache_dir / f"{src.stem}.jpg"
        render_frame(src, dest, caption, self.config.font_path, self.frame_size)
        stat = src.stat()
        payload = {
            "original": src.name,
            "caption": caption,
            "original_mtime_ns": stat.st_mtime_ns,
            "original_size": stat.st_size,
        }
        atomic_write(self._meta_path(src.stem), json.dumps(payload).encode("utf-8"))
        return dest

    def _lookup_place(self, capture, *, for_slug: bool):
        if capture.lat is None or capture.lon is None:
            return None
        if capture.taken is None and not for_slug:
            return None
        return self.geocoder.reverse(capture.lat, capture.lon)

    def _slug(self, description: str | None, place, filename: str | None) -> str:
        city = place.city if place else ""
        stem = Path(filename).stem if filename else ""
        for candidate in (description or "", city, stem):
            slug = slugify(candidate)
            if slug:
                return slug
        return "photo"

    def _current(self, src: Path, dest: Path, meta: Path) -> bool:
        if not dest.is_file() or not meta.is_file():
            return False
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        stat = src.stat()
        return (
            data.get("original") == src.name
            and data.get("original_mtime_ns") == stat.st_mtime_ns
            and data.get("original_size") == stat.st_size
        )

    def _list_originals(self) -> list[Path]:
        files = []
        for path in sorted(self.config.originals_dir.iterdir(), key=lambda item: item.name):
            if not path.is_file() or path.name.startswith("."):
                continue
            if path.suffix.lower() in SOURCE_EXTS:
                files.append(path)
        return files

    def _cleanup_parts(self) -> None:
        for path in self.config.originals_dir.glob(".upload-*.part"):
            path.unlink(missing_ok=True)

    def _meta_path(self, stem: str) -> Path:
        return self.config.cache_dir / f"{stem}.meta.json"

    def _ensure_dirs(self) -> None:
        self.config.originals_dir.mkdir(parents=True, exist_ok=True)
        self.config.cache_dir.mkdir(parents=True, exist_ok=True)
