"""Transitplaner: Welche Exoplaneten-Transite und Minima von Bedeckungsveränderlichen
sind an den eingerichteten Beobachtungsplätzen ganz zu sehen?

Bahnelemente der Planeten: ExoClock (https://www.exoclock.space/database/planets_json,
BJD_TDB). Der Standort geht in keine Abfrage ein, gerechnet wird nur hier.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import numpy as np
from astropy import units as u
from astropy.coordinates import FK5, SkyCoord, get_body, get_body_barycentric
from astropy.time import Time

from backend.app.config import DATA_DIR, SiteConfig
from backend.app.limits import Limits, altaz, separation_deg, sidereal_hours, sun_radec

_AU_DAYS = 499.004784 / 86400.0  # Lichtlaufzeit für 1 AE


@dataclass(frozen=True)
class Target:
    name: str
    ra_deg: float  # J2000
    dec_deg: float
    mag: float
    depth_mmag: float
    duration_h: float
    t0: float  # BJD bzw. HJD der Mitte
    period_d: float
    t0_err_d: float = 0.0
    period_err_d: float = 0.0
    kind: str = "planet"  # oder "stern"
    tdb: bool = True  # t0 in TDB (sonst UTC)
    note: str = ""


# Übungssterne: Ephemeriden aus GCVS (RZ Cas, U Cep) und Kreiner 2004, Acta Astron. 54, 207. Dauer ist das
# beobachtete Fenster um das Minimum, nicht die ganze Bedeckung. Periodenänderungen
# verschieben die Minima um etliche Minuten, daher die großzügige Unsicherheit.
STARS = (
    Target("RZ Cas", 42.2314, 69.6345, 6.2, 1500, 3.0, 2456529.766, 1.1952503, 0.002, 4e-6, "stern", False, "6,2 bis 7,7 mag"),
    Target("U Cep", 15.5735, 81.8756, 6.8, 2400, 3.0, 2457278.782, 2.493091, 0.002, 1e-5, "stern", False, "6,8 bis 9,2 mag"),
    Target("W UMa", 145.9396, 55.9529, 7.8, 700, 3.0, 2452500.196, 0.33363207, 0.002, 5e-7, "stern", False, "7,8 bis 8,5 mag, ändert sich ständig"),
    Target("AB And", 347.8848, 36.8928, 9.5, 900, 3.0, 2452500.071, 0.33188967, 0.002, 1e-6, "stern", False, "9,5 bis 10,4 mag, ändert sich ständig"),
)


def _sexagesimal(text: str) -> float:
    m = re.fullmatch(r"\s*([+-]?)(\d+):(\d+):([\d.]+)\s*", text)
    if m is None:
        raise ValueError(f"Koordinate nicht lesbar: {text!r}")
    value = int(m[2]) + int(m[3]) / 60.0 + float(m[4]) / 3600.0
    return -value if m[1] == "-" else value


def planets_from_exoclock(data: dict, max_mag: float = 12.7, min_depth_mmag: float = 12.0) -> list[Target]:
    out = []
    for p in data.values():
        try:
            if p["ephem_mid_time_format"] != "BJD_TDB":
                continue
            t = Target(
                name=str(p["name"]),
                ra_deg=_sexagesimal(p["ra_j2000"]) * 15.0,
                dec_deg=_sexagesimal(p["dec_j2000"]),
                mag=float(p["r_mag"] or p["v_mag"]),
                depth_mmag=float(p["depth_r_mmag"]),
                duration_h=float(p["duration_hours"]),
                t0=float(p["ephem_mid_time"]),
                period_d=float(p["ephem_period"]),
                t0_err_d=abs(float(p["ephem_mid_time_e1"] or 0)),
                period_err_d=abs(float(p["ephem_period_e1"] or 0)),
            )
        except (KeyError, TypeError, ValueError):
            continue
        if t.mag <= max_mag and t.depth_mmag >= min_depth_mmag and t.period_d > 0 and t.duration_h > 0:
            out.append(t)
    return out


# -- Zeiten ----------------------------------------------------------------------
def light_time_days(ra_deg: float, dec_deg: float, jd: np.ndarray) -> np.ndarray:
    """Um so viel früher kommt das Licht bei der Erde an als im Schwerpunkt des Sonnensystems"""
    earth = get_body_barycentric("earth", Time(jd, format="jd", scale="tdb")).xyz.to_value(u.au)
    a, d = math.radians(ra_deg), math.radians(dec_deg)
    n = np.array([math.cos(d) * math.cos(a), math.cos(d) * math.sin(a), math.sin(d)])
    return n @ earth * _AU_DAYS


def mid_times(t: Target, start: datetime, end: datetime) -> list[datetime]:
    """Mitten der Ereignisse zwischen start und end, UTC, wie auf der Erde gesehen"""
    jd0, jd1 = Time(start).jd, Time(end).jd
    n = np.arange(math.floor((jd0 - t.t0) / t.period_d) - 1, math.ceil((jd1 - t.t0) / t.period_d) + 2)
    bjd = t.t0 + n * t.period_d
    times = Time(bjd - light_time_days(t.ra_deg, t.dec_deg, bjd), format="jd", scale="tdb" if t.tdb else "utc").utc
    out = [w.replace(tzinfo=timezone.utc) if w.tzinfo is None else w for w in times.to_datetime()]
    return [w for w in out if start <= w <= end]


# -- Messgenauigkeit ----------------------------------------------------------------
@dataclass(frozen=True)
class Scope:
    label: str
    aperture_cm: float
    obstruction_cm: float
    arcsec_per_px: float
    throughput: float


SCOPES = (Scope("70/420", 7.0, 0.0, 1.18, 0.90), Scope("150/750", 15.0, 5.0, 0.66, 0.75))
SYSTEMATIC_MMAG = 3.0  # langsame Fehler (Schleier, Wandern über die Pixel), angenommen


def noise_mmag(mag: float, scope: Scope, seconds: float = 120.0, airmass: float = 1.3, sky_mag: float = 20.6) -> float:
    """Erwartetes Rauschen eines Messpunkts, ASI178MM ohne Filter. Angenommene Werte, nicht gemessen."""
    area = math.pi / 4 * (scope.aperture_cm**2 - scope.obstruction_cm**2)
    rate = 1.6e6 * area * scope.throughput * 0.8**airmass  # e/s für 0 mag
    star = rate * 10 ** (-0.4 * mag) * seconds
    sky = rate * 10 ** (-0.4 * sky_mag) * math.pi * 8.0**2 * seconds  # Blende 8"
    pixels = math.pi * (8.0 / scope.arcsec_per_px) ** 2
    detector = pixels * (0.05 * seconds + 4.0 * max(1.0, seconds / 30.0))
    photons = math.sqrt(star + 1.3 * (sky + detector)) / star
    scintillation = 0.135 * scope.aperture_cm ** (-2 / 3) * airmass**1.75 * (2 * seconds) ** -0.5
    return 1085.7 * math.hypot(photons, scintillation)


def depth_snr(t: Target, scope: Scope, airmass: float, sky_mag: float, outside_h: float) -> float:
    """Tiefe geteilt durch ihre erwartete Unsicherheit"""
    n = noise_mmag(t.mag, scope, 120.0, airmass, sky_mag)
    return t.depth_mmag / math.sqrt(n * n / (t.duration_h * 30) + n * n / (outside_h * 30) + SYSTEMATIC_MMAG**2)


# -- Sichtbarkeit -------------------------------------------------------------------
@dataclass
class Event:
    target: Target
    start: datetime  # Beginn der Aufnahmen
    ingress: datetime
    mid: datetime
    egress: datetime
    end: datetime
    uncertainty_min: float
    places: list[str]
    altitude: tuple[float, float, float]  # Beginn, Mitte, Ende
    side: str  # "west", "ost", "meridian", "pol"
    crossing: datetime | None  # Durchgang durch den Meridian bzw. unter dem Pol
    moon_percent: float
    moon_distance: float
    moon_up: bool
    snr: dict[str, float] = field(default_factory=dict)


def _hour_angle(ra_h: float, when: datetime, site: SiteConfig) -> float:
    return (sidereal_hours(when, site.longitude_deg) - ra_h) % 24.0


def _side(ra_h: float, times: list[datetime], site: SiteConfig) -> tuple[str, datetime | None]:
    ha = [_hour_angle(ra_h, w, site) for w in times]
    for a, b, w in zip(ha, ha[1:], times[1:]):
        if b < a:
            return "meridian", w - timedelta(hours=b / 1.0027379)
        if a < 12.0 <= b:
            return "pol", w - timedelta(hours=(b - 12.0) / 1.0027379)
    return ("west" if ha[0] < 12.0 else "ost"), None


def find_events(
    targets,
    places: dict[str, Limits],
    site: SiteConfig,
    start: datetime,
    end: datetime,
    margin_min: float = 45.0,
    min_altitude: float = 25.0,
    sun_max: float = -12.0,
) -> list[Event]:
    """Ereignisse, die samt margin_min davor und danach bei Dunkelheit über der
    Horizontlinie wenigstens eines Platzes liegen."""
    out = []
    for t in targets:
        now = SkyCoord(t.ra_deg * u.deg, t.dec_deg * u.deg, frame=FK5(equinox="J2000")).transform_to(FK5(equinox=Time(start)))
        ra_h, dec = now.ra.hour, now.dec.deg
        margin = 0.0 if t.kind == "stern" else margin_min
        half = timedelta(hours=t.duration_h / 2)
        for mid in mid_times(t, start, end):
            t1, t2 = mid - half - timedelta(minutes=margin), mid + half + timedelta(minutes=margin)
            steps = max(2, math.ceil((t2 - t1).total_seconds() / 300))
            times = [t1 + (t2 - t1) * i / steps for i in range(steps + 1)]
            if any(altaz(*sun_radec(w), w, site)[0] > sun_max for w in (t1, mid, t2)):
                continue
            pos = [altaz(ra_h, dec, w, site) for w in times]
            if min(p[0] for p in pos) < min_altitude:
                continue
            good = [k for k, lim in places.items() if all(alt >= (lim.required_altitude(az) or 0.0) for alt, az in pos)]
            if not good:
                continue
            side, crossing = _side(ra_h, times, site)
            when = Time(mid)
            moon, sun = get_body("moon", when), get_body("sun", when)
            lit = (1 - math.cos(moon.separation(sun).rad)) / 2
            m_ra, m_dec = moon.ra.hour, moon.dec.deg
            up = altaz(m_ra, m_dec, mid, site)[0] > 0
            airmass = 1.0 / math.sin(math.radians(sum(p[0] for p in pos) / len(pos)))
            sky = 20.6 - (2.6 * lit if up else 0.0)
            n = abs((mid - datetime(2000, 1, 1, 12, tzinfo=timezone.utc)).total_seconds() / 86400 + 2451545.0 - t.t0) / t.period_d
            out.append(
                Event(
                    t, t1, mid - half, mid, mid + half, t2,
                    1440.0 * math.hypot(t.t0_err_d, n * t.period_err_d),
                    good, (pos[0][0], altaz(ra_h, dec, mid, site)[0], pos[-1][0]), side, crossing,
                    100.0 * lit, separation_deg(ra_h, dec, m_ra, m_dec), up,
                    {s.label: depth_snr(t, s, airmass, sky, 2 * margin / 60) for s in SCOPES} if t.kind == "planet" else {},
                )
            )  # fmt: skip
    return sorted(out, key=lambda e: e.mid)


def find_target(name: str, exoclock: dict | None) -> Target | None:
    """Planet oder Übungsstern nach Namen, ohne Internet ("HAT-P-32 b", "rz cas")"""

    def key(text: str) -> str:
        return re.sub(r"[^a-z0-9]", "", text.lower())

    for s in STARS:
        if key(s.name) == key(name):
            return s
    for t in planets_from_exoclock(exoclock or {}, max_mag=99.0, min_depth_mmag=0.0):
        if key(name) in (key(t.name), key(t.name[:-1])):
            return t
    return None


def load_exoclock() -> dict | None:
    """Zuletzt vom Transitplaner geladene Planetenliste"""
    try:
        return json.loads((DATA_DIR / "plan" / "exoclock.json").read_text())
    except (OSError, ValueError):
        return None


def nearest_mid(t: Target, when: datetime) -> datetime:
    span = timedelta(days=t.period_d)
    return min(mid_times(t, when - span, when + span), key=lambda m: abs(m - when))
