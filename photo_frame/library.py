"""Originals, rendered JPEGs, and the startup reconcile."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import unicodedata
import urllib.parse
import uuid
from datetime import datetime
from pathlib import Path

from photo_frame.config import Config
from photo_frame.errors import BadRequest, PayloadTooLarge
from photo_frame.files import atomic_write
from photo_frame.geocode import Geocoder
from photo_frame.imaging import FRAME_SIZE, RENDER_VERSION, InvalidImage, inspect_image, render_frame
from photo_frame.occasions import CAPTION_VERSION, Occasions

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
        self.occasions = Occasions(config.dates_file)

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
            location = place.label() if place else ""
            caption = self.occasions.caption(capture.taken, location or None)
            rendered = self._write_render(final, caption, capture.taken, location)
            log.info("stored %s caption %r", final.name, caption)
            return {"filename": final.name, "caption": caption, "rendered": rendered.name}

    def reconcile(self, force: bool = False) -> dict:
        """Render anything new or updated, and delete renders whose original is gone.

        `force` re-renders every original. The original files are not modified.
        A newer dates file, a caption-logic version bump, or a render-logic
        version bump also invalidates the cache on a normal rescan.
        """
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
                if not force and self._current(src, dest, self._meta_path(src.stem)):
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

    def rebuild(self) -> dict:
        """Re-render every cached photo. Original files are not modified."""
        return self.reconcile(force=True)

    def list_photos(self) -> list[dict]:
        """Gallery rows, newest capture date first. Undated photos sort last."""
        with self._lock:
            if not self.config.cache_dir.is_dir():
                return []
            rows = []
            for jpg in self.config.cache_dir.glob("*.jpg"):
                if not jpg.is_file() or jpg.is_symlink():
                    continue
                meta = self._read_meta(jpg.stem)
                stat = jpg.stat()
                taken = meta.get("taken") if isinstance(meta.get("taken"), str) else ""
                location = meta.get("location") if isinstance(meta.get("location"), str) else ""
                caption = meta.get("caption") if isinstance(meta.get("caption"), str) else ""
                rows.append(
                    {
                        "filename": jpg.name,
                        "render_url": "/photos/"
                        + urllib.parse.quote(jpg.name)
                        + "?v="
                        + str(int(stat.st_mtime)),
                        "caption": caption,
                        "date": taken,
                        "location": location,
                        "size_bytes": stat.st_size,
                        "_mtime": stat.st_mtime,
                    }
                )
            rows.sort(
                key=lambda row: (row["date"] != "", row["date"], row["_mtime"], row["filename"]),
                reverse=True,
            )
            for row in rows:
                del row["_mtime"]
            return rows

    def delete_photo(self, name: str) -> str:
        """Delete one rendered JPEG, its meta, and the original it came from."""
        with self._lock:
            path = self.photo_path(name)
            original = self._read_meta(path.stem).get("original") or ""
            self._unlink_named(self.config.originals_dir, original if isinstance(original, str) else "")
            path.unlink(missing_ok=True)
            self._meta_path(path.stem).unlink(missing_ok=True)
            return path.name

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
        location = place.label() if place else ""
        caption = self.occasions.caption(capture.taken, location or None)
        self._write_render(src, caption, capture.taken, location)

    def _write_render(self, src: Path, caption: str, taken: datetime | None, location: str) -> Path:
        dest = self.config.cache_dir / f"{src.stem}.jpg"
        render_frame(src, dest, caption, self.config.font_path, self.frame_size)
        stat = src.stat()
        payload = {
            "original": src.name,
            "caption": caption,
            "taken": taken.date().isoformat() if taken else "",
            "location": location or "",
            "original_mtime_ns": stat.st_mtime_ns,
            "original_size": stat.st_size,
            "dates_mtime_ns": self.occasions.mtime_ns(),
            "caption_version": CAPTION_VERSION,
            "render_version": RENDER_VERSION,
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
            and data.get("dates_mtime_ns") == self.occasions.mtime_ns()
            and data.get("caption_version") == CAPTION_VERSION
            and data.get("render_version") == RENDER_VERSION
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

    def _read_meta(self, stem: str) -> dict:
        path = self._meta_path(stem)
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _unlink_named(self, root: Path, name: str) -> None:
        if not name or Path(name).name != name or name in {".", ".."}:
            return
        path = root / name
        if path.is_symlink() or path.is_file():
            path.unlink()

    def _meta_path(self, stem: str) -> Path:
        return self.config.cache_dir / f"{stem}.meta.json"

    def _ensure_dirs(self) -> None:
        self.config.originals_dir.mkdir(parents=True, exist_ok=True)
        self.config.cache_dir.mkdir(parents=True, exist_ok=True)
