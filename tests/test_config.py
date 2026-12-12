from pathlib import Path

from photo_frame.config import Config, ConfigError, default_paths, read_token
from photo_frame.imaging import FRAME_SIZE
from photo_frame.library import Library
from photo_frame.server import main


def test_default_paths_match_the_mac_layout(tmp_path):
    originals, cache, token = default_paths(tmp_path)
    assert originals == tmp_path / "Pictures" / "TV Photos"
    assert cache == tmp_path / "Library" / "Caches" / "frame-photos"
    assert token == tmp_path / ".config" / "photo-frame" / "token"
    assert cache / "geocode-cache.json" == tmp_path / "Library" / "Caches" / "frame-photos" / "geocode-cache.json"


def test_from_env_reads_a_private_token_and_defaults(tmp_path):
    token_file = tmp_path / "token"
    token_file.write_text("abc\n", encoding="utf-8")
    token_file.chmod(0o600)
    config = Config.from_env({"PHOTO_FRAME_TOKEN_FILE": str(token_file)}, home=tmp_path)
    assert config.token == "abc"
    assert config.port == 8787
    assert config.max_bytes == 50 * 1024 * 1024
    assert config.rescan_interval == 3600
    assert config.originals_dir == tmp_path / "Pictures" / "TV Photos"
    assert config.cache_dir == tmp_path / "Library" / "Caches" / "frame-photos"
    assert config.font_path is None
    assert config.dates_file == tmp_path / ".config" / "photo-frame" / "dates.json"


def test_token_file_must_not_be_group_readable(tmp_path):
    token_file = tmp_path / "token"
    token_file.write_text("secret-token", encoding="utf-8")
    token_file.chmod(0o644)
    try:
        read_token(token_file)
    except ConfigError as exc:
        message = str(exc)
    else:
        raise AssertionError("group-readable token was accepted")
    assert "secret-token" not in message


def test_empty_token_is_rejected(tmp_path):
    token_file = tmp_path / "token"
    token_file.write_text("\n", encoding="utf-8")
    token_file.chmod(0o600)
    try:
        read_token(token_file)
    except ConfigError:
        return
    raise AssertionError("empty token was accepted")


def test_owner_read_only_token_is_accepted(tmp_path):
    token_file = tmp_path / "token"
    token_file.write_text("owner-only", encoding="utf-8")
    token_file.chmod(0o400)
    assert read_token(token_file) == "owner-only"


def test_library_renders_at_4k_by_default(tmp_path):
    token_file = tmp_path / "token"
    token_file.write_text("abc", encoding="utf-8")
    token_file.chmod(0o600)
    config = Config.from_env({"PHOTO_FRAME_TOKEN_FILE": str(token_file)}, home=tmp_path)
    assert Library(config).frame_size == FRAME_SIZE


def test_env_overrides(tmp_path):
    token_file = tmp_path / "token"
    token_file.write_text("abc", encoding="utf-8")
    token_file.chmod(0o600)
    originals = tmp_path / "pics"
    cache = tmp_path / "cache"
    config = Config.from_env(
        {
            "PHOTO_FRAME_TOKEN_FILE": str(token_file),
            "PHOTO_FRAME_ORIGINALS_DIR": str(originals),
            "PHOTO_FRAME_CACHE_DIR": str(cache),
            "PHOTO_FRAME_PORT": "8791",
            "PHOTO_FRAME_MAX_BYTES": "1024",
            "PHOTO_FRAME_RESCAN_INTERVAL": "0",
            "PHOTO_FRAME_FONT": str(tmp_path / "Outfit.ttf"),
            "PHOTO_FRAME_DATES_FILE": str(tmp_path / "dates.json"),
        },
        home=tmp_path,
    )
    assert config.port == 8791
    assert config.originals_dir == originals
    assert config.cache_dir == cache
    assert config.max_bytes == 1024
    assert config.rescan_interval == 0
    assert config.font_path == tmp_path / "Outfit.ttf"
    assert config.dates_file == tmp_path / "dates.json"


def test_main_rejects_arguments_so_the_token_cannot_be_passed():
    assert main(["--token", "secret"]) == 2


def test_main_reports_a_missing_token_file(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTO_FRAME_TOKEN_FILE", str(tmp_path / "missing"))
    assert main([]) == 1


def test_launchagent_has_no_secret_material():
    text = Path("deploy/com.winn.photo-frame.plist").read_text(encoding="utf-8")
    assert "REPLACE_HOME" in text
    assert "photo_frame" in text
    assert ".venv/bin/python" in text
    assert "Bearer" not in text
    assert "Authorization" not in text
    lowered = text.lower()
    assert "token>" not in lowered
    assert "8787" in text
