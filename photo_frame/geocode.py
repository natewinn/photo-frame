"""Reverse-geocode GPS points with a throttled, cached Nominatim lookup."""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from photo_frame.files import atomic_write

log = logging.getLogger(__name__)

USER_AGENT = "WinnPhotoFrame/1.0"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/reverse"

# City-level fields, most specific first. County is intentionally absent:
# Nominatim's default zoom already reaches a place, and county is too coarse.
_CITY_KEYS = ("city", "town", "village", "hamlet", "municipality", "city_district", "suburb")

_US_STATES = {
    "Alabama": "AL",
    "Alaska": "AK",
    "Arizona": "AZ",
    "Arkansas": "AR",
    "California": "CA",
    "Colorado": "CO",
    "Connecticut": "CT",
    "Delaware": "DE",
    "District of Columbia": "DC",
    "Florida": "FL",
    "Georgia": "GA",
    "Hawaii": "HI",
    "Idaho": "ID",
    "Illinois": "IL",
    "Indiana": "IN",
    "Iowa": "IA",
    "Kansas": "KS",
    "Kentucky": "KY",
    "Louisiana": "LA",
    "Maine": "ME",
    "Maryland": "MD",
    "Massachusetts": "MA",
    "Michigan": "MI",
    "Minnesota": "MN",
    "Mississippi": "MS",
    "Missouri": "MO",
    "Montana": "MT",
    "Nebraska": "NE",
    "Nevada": "NV",
    "New Hampshire": "NH",
    "New Jersey": "NJ",
    "New Mexico": "NM",
    "New York": "NY",
    "North Carolina": "NC",
    "North Dakota": "ND",
    "Ohio": "OH",
    "Oklahoma": "OK",
    "Oregon": "OR",
    "Pennsylvania": "PA",
    "Rhode Island": "RI",
    "South Carolina": "SC",
    "South Dakota": "SD",
    "Tennessee": "TN",
    "Texas": "TX",
    "Utah": "UT",
    "Vermont": "VT",
    "Virginia": "VA",
    "Washington": "WA",
    "Washington, D.C.": "DC",
    "Washington, DC": "DC",
    "Washington DC": "DC",
    "West Virginia": "WV",
    "Wisconsin": "WI",
    "Wyoming": "WY",
}


@dataclass(frozen=True)
class Place:
    city: str
    state: str
    country: str
    country_code: str

    def label(self) -> str:
        """Caption place: 'City, ST' in the US, 'City, Country' elsewhere."""
        if not self.city:
            return ""
        if self.country_code == "us" and self.state:
            return f"{self.city}, {self.state}"
        if self.country_code != "us" and self.country:
            return f"{self.city}, {self.country}"
        return self.city


def cache_key(lat: float, lon: float) -> str:
    """Round to 3 decimal degrees, about 110 meters."""
    return f"{lat:.3f},{lon:.3f}"


def nominatim_url(key: str) -> str:
    """Build a reverse lookup. Zoom is omitted so the reply is not stuck at county."""
    lat, lon = key.split(",", 1)
    query = urllib.parse.urlencode({"format": "jsonv2", "lat": lat, "lon": lon})
    return f"{NOMINATIM_URL}?{query}"


def place_from_payload(payload: object) -> Place | None:
    if not isinstance(payload, dict) or payload.get("error"):
        return None
    address = payload.get("address")
    if not isinstance(address, dict):
        return None
    return place_from_address(address)


def place_from_address(address: dict) -> Place | None:
    city = ""
    for key in _CITY_KEYS:
        value = address.get(key)
        if value:
            city = str(value).strip()
            break
    country = str(address.get("country") or "").strip()
    country_code = str(address.get("country_code") or "").strip().lower()
    if country_code == "us" or country in {"United States", "United States of America", "USA"}:
        country_code = "us"
        state = _us_state(address)
    else:
        state = ""
    if not city and not state:
        return None
    return Place(city=city, state=state, country=country, country_code=country_code)


class Geocoder:
    """Nominatim client. Lookups are at most one per second and are cached on disk."""

    def __init__(
        self,
        cache_path: Path,
        *,
        min_interval: float = 1.0,
        timeout: float = 8.0,
        transport=None,
        sleep=time.sleep,
        now=time.monotonic,
    ):
        self.cache_path = Path(cache_path)
        self.min_interval = min_interval
        self.timeout = timeout
        self.transport = transport
        self.sleep = sleep
        self.now = now
        self._lock = threading.Lock()
        self._next_ok = None
        self._cache = self._load()

    def reverse(self, lat: float, lon: float) -> Place | None:
        key = cache_key(lat, lon)
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                return cached
            self._wait()
            try:
                payload = self._fetch(nominatim_url(key))
            except Exception as exc:
                log.warning("nominatim lookup failed for %s: %s", key, exc)
                return None
            place = place_from_payload(payload)
            if place is None or not place.label():
                return None
            self._cache[key] = place
            self._save()
            return place

    def _wait(self) -> None:
        if self.min_interval <= 0:
            return
        now = self.now()
        if self._next_ok is not None:
            delay = self._next_ok - now
            if delay > 0:
                self.sleep(delay)
                now = self.now()
        self._next_ok = now + self.min_interval

    def _fetch(self, url: str) -> dict:
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if self.transport is not None:
            return self.transport(url, headers)
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("nominatim response was not an object")
        return payload

    def _load(self) -> dict[str, Place]:
        if not self.cache_path.is_file():
            return {}
        try:
            raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            log.warning("ignoring unreadable geocode cache %s", self.cache_path)
            return {}
        if not isinstance(raw, dict):
            return {}
        loaded = {}
        for key, value in raw.items():
            if not isinstance(value, dict):
                continue
            loaded[str(key)] = Place(
                city=str(value.get("city") or ""),
                state=str(value.get("state") or ""),
                country=str(value.get("country") or ""),
                country_code=str(value.get("country_code") or "").lower(),
            )
        return loaded

    def _save(self) -> None:
        data = {
            key: {
                "city": place.city,
                "state": place.state,
                "country": place.country,
                "country_code": place.country_code,
            }
            for key, place in sorted(self._cache.items())
        }
        atomic_write(self.cache_path, json.dumps(data, indent=2).encode("utf-8"))


def _us_state(address: dict) -> str:
    for iso_key in ("ISO3166-2-lvl4", "ISO3166-2-lvl3"):
        iso = str(address.get(iso_key) or "")
        if "-" not in iso:
            continue
        prefix, abbr = iso.split("-", 1)
        if prefix.upper() == "US" and len(abbr) == 2 and abbr.isalpha():
            return abbr.upper()
    name = str(address.get("state") or "").strip()
    if name in _US_STATES:
        return _US_STATES[name]
    if len(name) == 2 and name.isalpha():
        return name.upper()
    return ""
