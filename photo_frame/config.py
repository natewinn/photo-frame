"""Environment configuration. The bearer token is read from a 0600 file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PORT = 8787
DEFAULT_MAX_BYTES = 50 * 1024 * 1024
DEFAULT_RESCAN_INTERVAL = 3600.0


class ConfigError(Exception):
    """The process cannot start with the current settings."""


@dataclass(frozen=True)
class Config:
    port: int
    token: str
    token_file: Path
    originals_dir: Path
    cache_dir: Path
    dates_file: Path
    font_path: Path | None
    max_bytes: int
    rescan_interval: float

    @classmethod
    def from_env(cls, environ: dict | None = None, home: Path | None = None) -> Config:
        env = os.environ if environ is None else environ
        root = Path.home() if home is None else Path(home)
        originals, cache, token_file = default_paths(root)
        if "PHOTO_FRAME_ORIGINALS_DIR" in env:
            originals = Path(os.path.expanduser(env["PHOTO_FRAME_ORIGINALS_DIR"]))
        if "PHOTO_FRAME_CACHE_DIR" in env:
            cache = Path(os.path.expanduser(env["PHOTO_FRAME_CACHE_DIR"]))
        if "PHOTO_FRAME_TOKEN_FILE" in env:
            token_file = Path(os.path.expanduser(env["PHOTO_FRAME_TOKEN_FILE"]))
        font_raw = env.get("PHOTO_FRAME_FONT")
        font_path = Path(os.path.expanduser(font_raw)) if font_raw else None
        dates_file = default_dates_path(root)
        if "PHOTO_FRAME_DATES_FILE" in env:
            dates_file = Path(os.path.expanduser(env["PHOTO_FRAME_DATES_FILE"]))
        return cls(
            port=_port(env.get("PHOTO_FRAME_PORT", str(DEFAULT_PORT))),
            token=read_token(token_file),
            token_file=token_file,
            originals_dir=originals,
            cache_dir=cache,
            dates_file=dates_file,
            font_path=font_path,
            max_bytes=_positive_int(env.get("PHOTO_FRAME_MAX_BYTES", str(DEFAULT_MAX_BYTES)), "PHOTO_FRAME_MAX_BYTES"),
            rescan_interval=_non_negative_float(
                env.get("PHOTO_FRAME_RESCAN_INTERVAL", str(int(DEFAULT_RESCAN_INTERVAL))),
                "PHOTO_FRAME_RESCAN_INTERVAL",
            ),
        )


def default_paths(home: Path) -> tuple[Path, Path, Path]:
    """Originals, render cache, and token file for a home directory."""
    originals = home / "Pictures" / "TV Photos"
    cache = home / "Library" / "Caches" / "frame-photos"
    token_file = home / ".config" / "photo-frame" / "token"
    return originals, cache, token_file


def default_dates_path(home: Path) -> Path:
    """Optional personal-dates file. Missing is fine."""
    return Path(home) / ".config" / "photo-frame" / "dates.json"


def read_token(path: Path) -> str:
    """Load a bearer token. Group and world permissions are rejected."""
    if not path.is_file():
        raise ConfigError(
            f"token file not found: {path} (create it with mode 0600; do not pass the token as an argument)"
        )
    mode = path.stat().st_mode & 0o777
    if mode & 0o077:
        raise ConfigError(
            f"token file {path} is mode {mode:04o}; it must not be readable by group or others"
        )
    token = path.read_text(encoding="utf-8").strip()
    if not token:
        raise ConfigError(f"token file {path} is empty")
    if any(char in token for char in "\r\n\t "):
        raise ConfigError(f"token file {path} must contain a single token with no whitespace")
    return token


def _port(raw: str) -> int:
    port = _positive_int(raw, "PHOTO_FRAME_PORT")
    if port > 65535:
        raise ConfigError("PHOTO_FRAME_PORT must be between 1 and 65535")
    return port


def _positive_int(raw: str, name: str) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} must be an integer") from exc
    if value < 1:
        raise ConfigError(f"{name} must be a positive integer")
    return value


def _non_negative_float(raw: str, name: str) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} must be a number of seconds") from exc
    if value < 0:
        raise ConfigError(f"{name} must be zero or positive")
    return value
