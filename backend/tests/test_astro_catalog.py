"""Tests für die Zielobjekt-Auflösung (astro/catalog.py): Sterne/Deep-Sky
über Sesame (SkyCoord.from_name) vs. Sonnensystem-Objekte über die
eingebaute astropy-Ephemeride (get_body(), kein Netzwerk nötig).
"""

from __future__ import annotations

import pytest
from astropy.coordinates import EarthLocation, SkyCoord
from astropy.time import Time
from astropy import units as u

from backend.app.astro.catalog import resolve_target

LOCATION = EarthLocation(lat=48.0 * u.deg, lon=11.0 * u.deg, height=500 * u.m)
TIME = Time("2026-08-07T22:00:00")


@pytest.mark.parametrize("name", ["Jupiter", "jupiter", "JUPITER", "  Jupiter  "])
def test_resolve_target_recognizes_solar_system_body_case_and_whitespace_insensitive(name, monkeypatch):
    import backend.app.astro.catalog as catalog_module

    calls = []

    def _fake_get_body(body, time, location):
        calls.append(body)
        return SkyCoord(ra=100.0 * u.deg, dec=20.0 * u.deg, frame="icrs")

    monkeypatch.setattr(catalog_module, "get_body", _fake_get_body)
    monkeypatch.setattr(
        catalog_module.SkyCoord, "from_name", lambda n: (_ for _ in ()).throw(AssertionError("Sesame sollte nicht aufgerufen werden"))
    )

    ra, dec = resolve_target(name, location=LOCATION, time=TIME)
    assert calls == ["jupiter"]
    assert ra == pytest.approx(100.0 / 15.0)
    assert dec == pytest.approx(20.0)


@pytest.mark.parametrize(
    "german,english",
    [("Sonne", "sun"), ("Mond", "moon"), ("Merkur", "mercury"), ("Neptun", "neptune"), ("Saturn", "saturn")],
)
def test_resolve_target_german_names_map_to_english_body_names(german, english, monkeypatch):
    import backend.app.astro.catalog as catalog_module

    calls = []
    monkeypatch.setattr(
        catalog_module,
        "get_body",
        lambda body, time, location: (calls.append(body), SkyCoord(ra=0 * u.deg, dec=0 * u.deg, frame="icrs"))[1],
    )
    resolve_target(german, location=LOCATION, time=TIME)
    assert calls == [english]


def test_resolve_target_solar_system_uses_explicitly_given_location_and_time(monkeypatch):
    import backend.app.astro.catalog as catalog_module

    seen = {}

    def _fake_get_body(body, time, location):
        seen["time"] = time
        seen["location"] = location
        return SkyCoord(ra=0 * u.deg, dec=0 * u.deg, frame="icrs")

    monkeypatch.setattr(catalog_module, "get_body", _fake_get_body)
    resolve_target("Mars", location=LOCATION, time=TIME)
    assert seen["location"] is LOCATION
    assert seen["time"] is TIME


def test_resolve_target_solar_system_falls_back_to_config_when_not_given(monkeypatch):
    import backend.app.astro.catalog as catalog_module
    import backend.app.astro.site as site_module
    from backend.app import config as config_module

    class _FakeCfg:
        site = "dummy-site"  # location_from_config() unten ignoriert den Wert ohnehin

    seen = {}
    monkeypatch.setattr(
        catalog_module, "get_body",
        lambda body, time, location: (seen.update(time=time, location=location), SkyCoord(ra=0 * u.deg, dec=0 * u.deg, frame="icrs"))[1],
    )
    monkeypatch.setattr(site_module, "location_from_config", lambda site: LOCATION)
    monkeypatch.setattr(site_module, "now_utc", lambda: TIME)
    monkeypatch.setattr(config_module, "get_config", lambda: _FakeCfg())

    resolve_target("Venus")
    assert seen["location"] is LOCATION
    assert seen["time"] is TIME


def test_resolve_target_unknown_solar_system_falls_through_to_sesame(monkeypatch):
    import backend.app.astro.catalog as catalog_module

    calls = []
    monkeypatch.setattr(
        catalog_module.SkyCoord, "from_name",
        classmethod(lambda cls, name: (calls.append(name), SkyCoord(ra=10 * u.deg, dec=41 * u.deg, frame="icrs"))[1]),
    )
    ra, dec = resolve_target("M31")
    assert calls == ["M31"]
    assert ra == pytest.approx(10.0 / 15.0)
    assert dec == pytest.approx(41.0)


def test_resolve_target_pluto_and_unknown_names_are_not_treated_as_solar_system(monkeypatch):
    # Pluto ist bewusst NICHT in _SOLAR_SYSTEM_BODIES (siehe Moduldoc) -
    # muss also (wie jeder andere unbekannte Name) bei Sesame landen.
    import backend.app.astro.catalog as catalog_module

    calls = []
    monkeypatch.setattr(
        catalog_module.SkyCoord, "from_name",
        classmethod(lambda cls, name: (calls.append(name), SkyCoord(ra=0 * u.deg, dec=0 * u.deg, frame="icrs"))[1]),
    )
    resolve_target("Pluto")
    assert calls == ["Pluto"]


def test_resolve_target_real_ephemeris_returns_plausible_coordinates():
    # Kein Mock - echte (eingebaute, netzwerkfreie) astropy-Ephemeride.
    # Keine exakten Werte geprüft (ändern sich mit der Zeit), nur Plausibilität.
    ra, dec = resolve_target("Jupiter", location=LOCATION, time=TIME)
    assert 0.0 <= ra < 24.0
    assert -90.0 <= dec <= 90.0

    ra_moon, dec_moon = resolve_target("Mond", location=LOCATION, time=TIME)
    assert 0.0 <= ra_moon < 24.0
    assert -90.0 <= dec_moon <= 90.0
