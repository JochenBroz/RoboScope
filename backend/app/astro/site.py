"""Standort- und Zeitangaben als gemeinsame Datenstruktur für astro/calibration.

Nichts Kompliziertes hier - nur zwei kleine Helfer, damit `SiteConfig`
(config.py) und Zeitstempel-Strings aus FITS-Headern (DATE-OBS) nicht an
jeder Aufrufstelle einzeln in astropy-Objekte umgewandelt werden müssen.
"""

from __future__ import annotations

from datetime import datetime, timezone

from astropy.coordinates import EarthLocation
from astropy.time import Time
from astropy import units as u

from backend.app.config import SiteConfig


def location_from_config(site: SiteConfig) -> EarthLocation:
    """Baut ein astropy `EarthLocation` aus der Standort-Konfiguration
    (config/telescopes.yaml, Abschnitt `site`)."""
    return EarthLocation(
        lat=site.latitude_deg * u.deg,
        lon=site.longitude_deg * u.deg,
        height=site.elevation_m * u.m,
    )


def parse_capture_time(date_obs: str) -> Time:
    """Parst den DATE-OBS-Header-Wert einer Aufnahme (ISO-8601, siehe
    camera_asi.py: `datetime.now(timezone.utc).isoformat()`) zu einer
    astropy `Time`. Fehlt eine Zeitzone, wird UTC angenommen."""
    dt = datetime.fromisoformat(date_obs)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return Time(dt)


def now_utc() -> Time:
    return Time(datetime.now(timezone.utc))
