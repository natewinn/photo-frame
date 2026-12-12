"""Holiday and personal-date captions.

Personal names and dates stay in the optional JSON file. They are not
hardcoded here.
"""

from __future__ import annotations

import calendar
import json
import logging
from dataclasses import dataclass
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

from photo_frame.imaging import caption_for

log = logging.getLogger(__name__)

# Bump when caption text changes so cached renders are rebuilt.
CAPTION_VERSION = 1


@dataclass(frozen=True)
class PersonalDate:
    month: int
    day: int
    emoji: str
    label: str
    start_year: int | None


def ordinal(number: int) -> str:
    """1st, 2nd, 3rd, 4th, with 11th/12th/13th staying irregular."""
    value = int(number)
    if 10 <= value % 100 <= 13:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")
    return f"{value}{suffix}"


def render_label(label: str, year: int, start_year: int | None) -> str | None:
    """Fill `{year}`, `{age}`, and `{ordinal}`.

    None means the caller should use the plain date caption. That happens when
    the label needs an age and `start_year` is missing, or when the age would
    be zero or negative.
    """
    needs_age = "{age}" in label or "{ordinal}" in label
    if start_year is None:
        if needs_age:
            return None
        return label.replace("{year}", str(year))
    age = year - start_year
    if age <= 0:
        return None
    return (
        label.replace("{year}", str(year))
        .replace("{age}", str(age))
        .replace("{ordinal}", ordinal(age))
    )


def easter_sunday(year: int) -> date:
    """Easter Sunday for a Gregorian year (Anonymous Gregorian algorithm)."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month = (h + ell - 7 * m + 114) // 31
    day = ((h + ell - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """The nth weekday in a month. Monday is 0 and Sunday is 6. n starts at 1."""
    days = [day for day, wd in calendar.Calendar().itermonthdays2(year, month) if day and wd == weekday]
    return date(year, month, days[n - 1])


def last_weekday(year: int, month: int, weekday: int) -> date:
    days = [day for day, wd in calendar.Calendar().itermonthdays2(year, month) if day and wd == weekday]
    return date(year, month, days[-1])


@lru_cache(maxsize=32)
def holidays_for(year: int) -> dict[tuple[int, int], tuple[str, str]]:
    """The eleven built-in US holidays, keyed by (month, day)."""
    easter = easter_sunday(year)
    mothers = nth_weekday(year, 5, 6, 2)
    memorial = last_weekday(year, 5, 0)
    fathers = nth_weekday(year, 6, 6, 3)
    thanksgiving = nth_weekday(year, 11, 3, 4)
    rows = (
        (1, 1, "🎉", "New Year's Day {year}"),
        (2, 14, "❤️", "Valentine's Day {year}"),
        (easter.month, easter.day, "🐣", "Easter {year}"),
        (mothers.month, mothers.day, "💐", "Mother's Day {year}"),
        (memorial.month, memorial.day, "🇺🇸", "Memorial Day {year}"),
        (fathers.month, fathers.day, "👔", "Father's Day {year}"),
        (7, 4, "🎆", "4th of July {year}"),
        (thanksgiving.month, thanksgiving.day, "🦃", "Thanksgiving {year}"),
        (12, 24, "🎄", "Christmas Eve {year}"),
        (12, 25, "🎄", "Christmas {year}"),
        (12, 31, "🥂", "New Year's Eve {year}"),
    )
    return {(month, day): (emoji, label) for month, day, emoji, label in rows}


class Occasions:
    """Captions from built-in holidays and an optional personal dates file."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._entries: list[PersonalDate] = []
        self._loaded_mtime = -1

    def caption(self, taken: datetime | None, place: str | None) -> str:
        """Occasion line, plain date, or empty when the photo has no capture date.

        A personal date wins over a holiday on the same month and day. An age
        of zero or less falls back to the plain date, not the holiday.
        """
        if taken is None:
            return ""
        self._reload()
        personal = self._personal(taken.month, taken.day)
        if personal is not None:
            label = render_label(personal.label, taken.year, personal.start_year)
            if label is None:
                return caption_for(taken, place)
            return _with_place(f"{personal.emoji} {label}", place)
        holiday = holidays_for(taken.year).get((taken.month, taken.day))
        if holiday is not None:
            emoji, template = holiday
            return _with_place(f"{emoji} {template.replace('{year}', str(taken.year))}", place)
        return caption_for(taken, place)

    def mtime_ns(self) -> int:
        """Nanosecond mtime, or 0 when the dates file is absent."""
        try:
            if self.path.is_file():
                return self.path.stat().st_mtime_ns
        except OSError:
            return 0
        return 0

    def _personal(self, month: int, day: int) -> PersonalDate | None:
        for entry in self._entries:
            if entry.month == month and entry.day == day:
                return entry
        return None

    def _reload(self) -> None:
        mtime = self.mtime_ns()
        if mtime == self._loaded_mtime:
            return
        if mtime == 0:
            self._entries = []
            self._loaded_mtime = 0
            return
        try:
            self._entries = read_entries(self.path)
        except (OSError, ValueError) as exc:
            log.warning("ignoring dates file %s: %s", self.path, exc)
            self._entries = []
        self._loaded_mtime = mtime


def read_entries(path: Path) -> list[PersonalDate]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("dates file must be a list")
    entries: list[PersonalDate] = []
    skipped = 0
    for item in raw:
        entry = _entry(item)
        if entry is None:
            skipped += 1
            continue
        entries.append(entry)
    if skipped:
        log.warning("skipped %s invalid date entries in %s", skipped, path)
    return entries


def _entry(item: object) -> PersonalDate | None:
    if not isinstance(item, dict):
        return None
    month = _int_in(item.get("month"), 1, 12)
    day = _int_in(item.get("day"), 1, 31)
    emoji = item.get("emoji")
    label = item.get("label")
    if month is None or day is None or not isinstance(emoji, str) or not isinstance(label, str):
        return None
    emoji = emoji.strip()
    label = label.strip()
    if not emoji or not label or len(emoji) > 32 or len(label) > 200:
        return None
    start_year = None
    if "start_year" in item and item.get("start_year") is not None:
        start_year = _int_in(item.get("start_year"), 1, 9999)
        if start_year is None:
            return None
    return PersonalDate(month, day, emoji, label, start_year)


def _int_in(value: object, low: int, high: int) -> int | None:
    if type(value) is not int or value < low or value > high:
        return None
    return value


def _with_place(text: str, place: str | None) -> str:
    if place:
        return f"{text} \u00b7 {place}"
    return text
