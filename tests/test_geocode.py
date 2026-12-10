import json
import urllib.error

from photo_frame.geocode import Geocoder, cache_key, place_from_address, place_from_payload


class Clock:
    def __init__(self):
        self.t = 0.0
        self.slept = []

    def now(self):
        return self.t

    def sleep(self, delay):
        self.slept.append(delay)
        self.t += delay


def test_us_place_uses_state_abbreviation_from_iso_or_name():
    iso = place_from_payload(
        {
            "address": {
                "town": "Flower Mound",
                "county": "Denton County",
                "state": "Texas",
                "ISO3166-2-lvl4": "US-TX",
                "country": "United States",
                "country_code": "us",
            }
        }
    )
    assert iso.label() == "Flower Mound, TX"
    assert iso.state == "TX"

    named = place_from_address(
        {
            "town": "Flower Mound",
            "state": "Texas",
            "country": "United States",
            "country_code": "us",
        }
    )
    assert named.label() == "Flower Mound, TX"


def test_non_us_place_is_city_and_country():
    place = place_from_address(
        {
            "city": "Lyon",
            "state": "Auvergne-Rhône-Alpes",
            "country": "France",
            "country_code": "fr",
        }
    )
    assert place.label() == "Lyon, France"
    assert place.state == ""


def test_county_alone_is_not_a_caption_place():
    place = place_from_address(
        {
            "county": "Denton County",
            "state": "Texas",
            "ISO3166-2-lvl4": "US-TX",
            "country": "United States",
            "country_code": "us",
        }
    )
    assert place.label() == ""


def test_cache_rounds_to_three_decimals_and_does_not_repeat(tmp_path):
    calls = []

    def transport(url, headers):
        calls.append((url, headers))
        return {
            "address": {
                "town": "Flower Mound",
                "state": "Texas",
                "ISO3166-2-lvl4": "US-TX",
                "country": "United States",
                "country_code": "us",
            }
        }

    geocoder = Geocoder(tmp_path / "geocode-cache.json", min_interval=0, transport=transport)
    first = geocoder.reverse(33.01412, -97.0966)
    second = geocoder.reverse(33.0144, -97.0968)
    assert first.label() == second.label() == "Flower Mound, TX"
    assert calls and len(calls) == 1
    url, headers = calls[0]
    assert headers["User-Agent"] == "WinnPhotoFrame/1.0"
    assert "zoom=" not in url
    assert "lat=33.014" in url
    assert "lon=-97.097" in url
    assert cache_key(33.01412, -97.0966) == cache_key(33.0144, -97.0968) == "33.014,-97.097"


def test_cache_persists_across_instances(tmp_path):
    path = tmp_path / "geocode-cache.json"

    def transport(url, headers):
        return {"address": {"city": "Lyon", "country": "France", "country_code": "fr"}}

    Geocoder(path, min_interval=0, transport=transport).reverse(45.764, 4.835)

    def boom(url, headers):
        raise AssertionError("cached lookup hit the network")

    place = Geocoder(path, min_interval=0, transport=boom).reverse(45.7644, 4.8354)
    assert place.label() == "Lyon, France"
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored[cache_key(45.764, 4.835)]["city"] == "Lyon"


def test_distinct_cells_are_throttled(tmp_path):
    clock = Clock()
    calls = []

    def transport(url, headers):
        calls.append(url)
        return {"address": {"city": "Paris", "country": "France", "country_code": "fr"}}

    geocoder = Geocoder(
        tmp_path / "geocode-cache.json",
        min_interval=1,
        transport=transport,
        sleep=clock.sleep,
        now=clock.now,
    )
    assert geocoder.reverse(48.0, 2.0).label() == "Paris, France"
    assert geocoder.reverse(49.0, 2.0).label() == "Paris, France"
    assert len(calls) == 2
    assert clock.slept == [1]


def test_cache_hit_does_not_sleep_or_fetch(tmp_path):
    clock = Clock()
    calls = []

    def transport(url, headers):
        calls.append(url)
        return {"address": {"city": "Paris", "country": "France", "country_code": "fr"}}

    geocoder = Geocoder(
        tmp_path / "geocode-cache.json",
        min_interval=1,
        transport=transport,
        sleep=clock.sleep,
        now=clock.now,
    )
    geocoder.reverse(48.1111, 2.1111)
    geocoder.reverse(48.1114, 2.1114)
    assert len(calls) == 1
    assert clock.slept == []


def test_offline_lookup_falls_back_without_caching(tmp_path):
    calls = []

    def transport(url, headers):
        calls.append(url)
        raise urllib.error.URLError("offline")

    path = tmp_path / "geocode-cache.json"
    geocoder = Geocoder(path, min_interval=0, transport=transport)
    assert geocoder.reverse(33.01, -97.09) is None
    assert geocoder.reverse(33.01, -97.09) is None
    assert len(calls) == 2
    assert not path.exists()
