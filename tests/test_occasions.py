from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

import pytest

from photo_frame.occasions import Occasions, ordinal

ROOT = Path(__file__).resolve().parents[1]

FIXED = (
    (1, 1, "🎉", "New Year's Day"),
    (2, 14, "❤️", "Valentine's Day"),
    (7, 4, "🎆", "4th of July"),
    (12, 24, "🎄", "Christmas Eve"),
    (12, 25, "🎄", "Christmas"),
    (12, 31, "🥂", "New Year's Eve"),
)

MOVABLE = {
    2020: {"easter": (4, 12), "mother": (5, 10), "memorial": (5, 25), "father": (6, 21), "thanksgiving": (11, 26)},
    2024: {"easter": (3, 31), "mother": (5, 12), "memorial": (5, 27), "father": (6, 16), "thanksgiving": (11, 28)},
    2025: {"easter": (4, 20), "mother": (5, 11), "memorial": (5, 26), "father": (6, 15), "thanksgiving": (11, 27)},
    2026: {"easter": (4, 5), "mother": (5, 10), "memorial": (5, 25), "father": (6, 21), "thanksgiving": (11, 26)},
    2027: {"easter": (3, 28), "mother": (5, 9), "memorial": (5, 31), "father": (6, 20), "thanksgiving": (11, 25)},
    2028: {"easter": (4, 16), "mother": (5, 14), "memorial": (5, 29), "father": (6, 18), "thanksgiving": (11, 23)},
    2030: {"easter": (4, 21), "mother": (5, 12), "memorial": (5, 27), "father": (6, 16), "thanksgiving": (11, 28)},
    2033: {"easter": (4, 17), "mother": (5, 8), "memorial": (5, 30), "father": (6, 19), "thanksgiving": (11, 24)},
}

MOVABLE_TEXT = (
    ("easter", "🐣", "Easter"),
    ("mother", "💐", "Mother's Day"),
    ("memorial", "🇺🇸", "Memorial Day"),
    ("father", "👔", "Father's Day"),
    ("thanksgiving", "🦃", "Thanksgiving"),
)


def _occasions(path: Path) -> Occasions:
    return Occasions(path)


def _caption(path: Path, year: int, month: int, day: int, place: str | None = None) -> str:
    return _occasions(path).caption(datetime(year, month, day, 12, 0), place)


def test_named_2026_holidays_and_city(tmp_path):
    path = tmp_path / "dates.json"
    assert _caption(path, 2026, 4, 5) == "🐣 Easter 2026"
    assert _caption(path, 2026, 5, 10) == "💐 Mother's Day 2026"
    assert _caption(path, 2026, 5, 25) == "🇺🇸 Memorial Day 2026"
    assert _caption(path, 2026, 6, 21) == "👔 Father's Day 2026"
    assert _caption(path, 2026, 11, 26, "Plano, TX") == "🦃 Thanksgiving 2026 \u00b7 Plano, TX"
    assert _caption(path, 2026, 11, 26) == "🦃 Thanksgiving 2026"
    assert _caption(path, 2026, 1, 1) == "🎉 New Year's Day 2026"
    assert _caption(path, 2026, 2, 14) == "❤️ Valentine's Day 2026"
    assert _caption(path, 2026, 7, 4) == "🎆 4th of July 2026"
    assert _caption(path, 2026, 12, 24) == "🎄 Christmas Eve 2026"
    assert _caption(path, 2026, 12, 25) == "🎄 Christmas 2026"
    assert _caption(path, 2026, 12, 31) == "🥂 New Year's Eve 2026"


def test_holidays_across_years_and_neighbor_days(tmp_path):
    path = tmp_path / "missing.json"
    for year, days in MOVABLE.items():
        for key, emoji, label in MOVABLE_TEXT:
            month, day = days[key]
            assert _caption(path, year, month, day) == f"{emoji} {label} {year}"
        for month, day, emoji, label in FIXED:
            assert _caption(path, year, month, day) == f"{emoji} {label} {year}"
    assert _caption(path, 2026, 11, 19) == "Nov 19, 2026"
    assert _caption(path, 2026, 11, 25) == "Nov 25, 2026"
    assert _caption(path, 2026, 11, 27) == "Nov 27, 2026"
    assert _caption(path, 2026, 6, 14) == "Jun 14, 2026"
    assert _caption(path, 2027, 5, 24) == "May 24, 2027"
    assert _caption(path, 2027, 5, 31) == "🇺🇸 Memorial Day 2027"
    assert _caption(path, 2033, 5, 1) == "May 1, 2033"
    assert _caption(path, 2025, 4, 5) == "Apr 5, 2025"
    assert _caption(path, 2026, 4, 4) == "Apr 4, 2026"
    assert _caption(path, 2026, 4, 6) == "Apr 6, 2026"


def test_only_eleven_days_match_and_not_patrick_or_halloween(tmp_path):
    occasions = Occasions(tmp_path / "none.json")
    matched = []
    for month in range(1, 13):
        for day in range(1, 32):
            try:
                when = datetime(2026, month, day)
            except ValueError:
                continue
            text = occasions.caption(when, None)
            if text[:1].isascii():
                continue
            matched.append((month, day))
    assert len(matched) == 11
    assert (3, 17) not in matched
    assert (10, 31) not in matched
    for year in (2020, 2024, 2026, 2028, 2033):
        assert occasions.caption(datetime(year, 3, 17), None) == f"Mar 17, {year}"
        assert occasions.caption(datetime(year, 10, 31), "Plano, TX") == f"Oct 31, {year} \u00b7 Plano, TX"
    assert occasions.caption(None, "Plano, TX") == ""


@pytest.mark.parametrize(
    ("number", "text"),
    [
        (1, "1st"),
        (2, "2nd"),
        (3, "3rd"),
        (4, "4th"),
        (11, "11th"),
        (12, "12th"),
        (13, "13th"),
        (15, "15th"),
        (21, "21st"),
        (22, "22nd"),
        (23, "23rd"),
        (111, "111th"),
        (112, "112th"),
        (113, "113th"),
    ],
)
def test_ordinals(number, text):
    assert ordinal(number) == text


def test_personal_dates_templates_priority_and_age_fallback(tmp_path):
    path = tmp_path / "dates.json"
    path.write_text(
        json.dumps(
            [
                {"month": 3, "day": 14, "emoji": "🎂", "label": "Birthday {year}"},
                {"month": 1, "day": 20, "emoji": "🎂", "label": "{ordinal} Birthday", "start_year": 2000},
                {"month": 8, "day": 20, "emoji": "💍", "label": "{ordinal} Anniversary", "start_year": 2014},
                {"month": 6, "day": 2, "emoji": "🎂", "label": "Age {age}", "start_year": 2000},
                {"month": 7, "day": 4, "emoji": "🎂", "label": "Birthday {year}"},
                {"month": 12, "day": 25, "emoji": "🎂", "label": "{ordinal} Birthday", "start_year": 2030},
                {"month": 3, "day": 2, "emoji": "🎂", "label": "{ordinal} Birthday"},
                {"month": 13, "day": 1, "emoji": "🎂", "label": "Nope"},
                {"emoji": "🎂"},
                "nope",
            ]
        ),
        encoding="utf-8",
    )
    occasions = Occasions(path)
    assert occasions.caption(datetime(2026, 3, 14), None) == "🎂 Birthday 2026"
    assert occasions.caption(datetime(2026, 3, 14), "Plano, TX") == "🎂 Birthday 2026 \u00b7 Plano, TX"
    for year, text in (
        (2001, "1st"),
        (2002, "2nd"),
        (2003, "3rd"),
        (2011, "11th"),
        (2012, "12th"),
        (2013, "13th"),
        (2021, "21st"),
    ):
        assert occasions.caption(datetime(year, 1, 20), None) == f"🎂 {text} Birthday"
    assert occasions.caption(datetime(2000, 1, 20), None) == "Jan 20, 2000"
    assert occasions.caption(datetime(1999, 1, 20), "Plano, TX") == "Jan 20, 1999 \u00b7 Plano, TX"
    assert occasions.caption(datetime(2026, 8, 20), None) == "💍 12th Anniversary"
    assert occasions.caption(datetime(2013, 6, 2), None) == "🎂 Age 13"
    assert occasions.caption(datetime(2026, 7, 4), None) == "🎂 Birthday 2026"
    assert occasions.caption(datetime(2026, 12, 25), None) == "Dec 25, 2026"
    assert occasions.caption(datetime(2031, 12, 25), None) == "🎂 1st Birthday"
    assert occasions.caption(datetime(2026, 3, 2), None) == "Mar 2, 2026"
    assert occasions.caption(datetime(2026, 11, 26), None) == "🦃 Thanksgiving 2026"

    _rewrite(path, "{")
    assert occasions.caption(datetime(2026, 11, 26), None) == "🦃 Thanksgiving 2026"
    _rewrite(path, "{}")
    assert occasions.caption(datetime(2026, 7, 4), None) == "🎆 4th of July 2026"


def test_missing_dates_file_uses_holidays_only(tmp_path):
    occasions = Occasions(tmp_path / "does-not-exist.json")
    assert occasions.caption(datetime(2026, 11, 26), "Plano, TX") == "🦃 Thanksgiving 2026 \u00b7 Plano, TX"
    assert occasions.mtime_ns() == 0
    assert occasions.caption(datetime(2026, 10, 30), "South Abaco, The Bahamas") == (
        "Oct 30, 2026 \u00b7 South Abaco, The Bahamas"
    )


def test_dates_file_reloads_when_it_changes(tmp_path):
    path = tmp_path / "dates.json"
    occasions = Occasions(path)
    assert occasions.caption(datetime(2026, 5, 2), None) == "May 2, 2026"
    path.write_text(
        json.dumps([{"month": 5, "day": 2, "emoji": "🎂", "label": "Birthday {year}"}]),
        encoding="utf-8",
    )
    assert occasions.caption(datetime(2026, 5, 2), None) == "🎂 Birthday 2026"


def _rewrite(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    stamp = path.stat().st_mtime_ns + 1_000_000_000
    os.utime(path, ns=(stamp, stamp))


def test_example_dates_file_is_generic():
    example = ROOT / "dates.example.json"
    text = example.read_text(encoding="utf-8")
    assert "Owen" not in text
    assert "Nate" not in text
    occasions = Occasions(example)
    assert occasions.caption(datetime(2026, 3, 14), None) == "🎂 Birthday 2026"
    assert occasions.caption(datetime(2026, 9, 3), None) == "🎂 10th Birthday"
    assert occasions.caption(datetime(2026, 8, 20), None) == "💍 15th Anniversary"
    assert occasions.caption(datetime(2016, 9, 3), None) == "Sep 3, 2016"
    assert occasions.caption(datetime(2026, 11, 26), None) == "🦃 Thanksgiving 2026"
    assert occasions.caption(datetime(2026, 3, 17), None) == "Mar 17, 2026"
