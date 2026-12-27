"""Grenzen für alle Fahrbefehle: Horizont des Beobachtungsplatzes und Sonne.

Geprüft wird im Treiber (`Exos2Mount.slew_to()`, durch das jeder GoTo, jede
Korrektur und jedes erneute Senden läuft), nicht in der Oberfläche oder beim
Aufrufer. Stop und Parken sind immer erlaubt. Eine Fahrt wird abgelehnt, wenn

* das Ziel hinter dem Horizont des gewählten Platzes liegt (Bäume, Häuser,
  mit Sicherheitsabstand) oder kein Platz gewählt ist, obwohl welche
  eingerichtet sind,
* das Ziel näher als `sun_separation_deg` an der Sonne liegt, solange sie über
  dem Horizont steht,
* die Sonne über dem Horizont steht und der Tagbetrieb nicht freigegeben ist:
  Auch auf dem Weg zu einem sicheren Ziel kann das Rohr über die Sonne
  schwenken. Die Freigabe bedeutet „Deckel ist auf dem Teleskop“, gilt befristet
  und nie über einen Neustart hinaus.

Koordinaten: RA/DEC für das Datum von heute, wie sie an die Montierung gehen.
Mit Original-Firmware sind das Teleskop-Koordinaten, die Prüfung ist dann um
den Aufstellungsfehler ungenau. Die Formeln brauchen weder Internet noch
IERS-Daten (Sternzeit auf rund 1 s, Sonne auf rund 0,01°).

Ein Platz ist eine Textdatei im Format der Horizontlinien von Stellarium
(„Azimut Höhe“ in Grad, Nord 0, Ost 90), siehe config/telescopes.example.yaml.
"""

from __future__ import annotations

import json
import logging
import math
import threading
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app.config import (
    CONFIG_DIR,
    DATA_DIR,
    LimitsConfig,
    SiteConfig,
    get_config,
)

logger = logging.getLogger(__name__)

OPEN_PLACE = "frei"  # immer wählbar: nur Mindesthöhe, keine Horizontlinie
DAYTIME_RELEASE = timedelta(hours=1)
_SUN_UP_ALT_DEG = -1.0  # Refraktion und Sonnenradius


class LimitError(ValueError):
    """Fahrt abgelehnt; die Meldung nennt den Grund."""


def _jd(when: datetime) -> float:
    return when.timestamp() / 86400.0 + 2440587.5


def sidereal_hours(when: datetime, longitude_deg: float) -> float:
    return ((280.46061837 + 360.98564736629 * (_jd(when) - 2451545.0) + longitude_deg) % 360.0) / 15.0


def sun_radec(when: datetime) -> tuple[float, float]:
    """Sonne, Datum von heute (Astronomical Almanac, Näherung)"""
    n = _jd(when) - 2451545.0
    g = math.radians(357.528 + 0.9856003 * n)
    lam = math.radians(280.460 + 0.9856474 * n + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g))
    eps = math.radians(23.439 - 0.0000004 * n)
    ra = math.degrees(math.atan2(math.cos(eps) * math.sin(lam), math.cos(lam))) / 15.0 % 24.0
    return ra, math.degrees(math.asin(math.sin(eps) * math.sin(lam)))


def altaz(ra_hours: float, dec_deg: float, when: datetime, site: SiteConfig) -> tuple[float, float]:
    """(Höhe, Azimut von Nord über Ost) in Grad, ohne Refraktion"""
    h = math.radians((sidereal_hours(when, site.longitude_deg) - ra_hours) * 15.0)
    d, f = math.radians(dec_deg), math.radians(site.latitude_deg)
    alt = math.asin(max(-1.0, min(1.0, math.sin(f) * math.sin(d) + math.cos(f) * math.cos(d) * math.cos(h))))
    az = math.atan2(-math.cos(d) * math.sin(h), math.sin(d) * math.cos(f) - math.cos(d) * math.sin(f) * math.cos(h))
    return math.degrees(alt), math.degrees(az) % 360.0


def separation_deg(ra1_h: float, dec1: float, ra2_h: float, dec2: float) -> float:
    a, d1, d2 = math.radians((ra1_h - ra2_h) * 15.0), math.radians(dec1), math.radians(dec2)
    s = math.sin((d1 - d2) / 2) ** 2 + math.cos(d1) * math.cos(d2) * math.sin(a / 2) ** 2
    return math.degrees(2 * math.asin(math.sqrt(min(1.0, s))))


class Horizon:
    """Horizontlinie, zwischen den Stützpunkten geradlinig"""

    def __init__(self, points: list[tuple[float, float]]):
        if len(points) < 3:
            raise ValueError("Horizontlinie braucht mindestens 3 Punkte")
        for az, alt in points:
            if not (math.isfinite(az) and 0 <= az <= 360 and math.isfinite(alt) and -90 <= alt <= 90):
                raise ValueError(f"Horizontlinie: ungültiger Punkt {az} {alt}")
        by_az = sorted({az % 360.0: alt for az, alt in points}.items())
        self._az = [by_az[-1][0] - 360.0] + [a for a, _ in by_az] + [by_az[0][0] + 360.0]
        self._alt = [by_az[-1][1]] + [h for _, h in by_az] + [by_az[0][1]]

    @classmethod
    def load(cls, path: Path) -> Horizon:
        points = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.split("#")[0].split(";")[0].strip()
            if line:
                az, alt = line.split()[:2]
                points.append((float(az), float(alt)))
        return cls(points)

    def altitude(self, az_deg: float) -> float:
        az = az_deg % 360.0
        i = min(bisect_right(self._az, az), len(self._az) - 1)
        a0, a1, h0, h1 = self._az[i - 1], self._az[i], self._alt[i - 1], self._alt[i]
        return h0 if a1 == a0 else h0 + (h1 - h0) * (az - a0) / (a1 - a0)

    def highest(self, az_deg: float, margin_deg: float) -> float:
        """höchster Wert im Umkreis: deckt eine ungenaue Nordrichtung ab"""
        n = max(1, math.ceil(margin_deg / 0.5))
        return max(self.altitude(az_deg + margin_deg * k / n) for k in range(-n, n + 1))


class Limits:
    def __init__(self, config: LimitsConfig, site: SiteConfig, state_file: Path | None = None, config_dir: Path = CONFIG_DIR):
        self.config, self.site = config, site
        self._state_file, self._config_dir = state_file, config_dir
        self._lock = threading.Lock()
        self._released_until: datetime | None = None
        self.place: str | None = None
        self._horizon: Horizon | None = None
        saved = self._read_state()
        if saved is not None:
            try:
                self.select_place(saved, save=False)
            except Exception as exc:
                logger.warning("Gespeicherter Beobachtungsplatz '%s' nicht benutzbar: %s", saved, exc)

    def _read_state(self) -> str | None:
        if self._state_file is None or not self._state_file.exists():
            return None
        try:
            return json.loads(self._state_file.read_text()).get("place")
        except Exception as exc:
            logger.warning("%s nicht lesbar: %s", self._state_file, exc)
            return None

    @staticmethod
    def now() -> datetime:
        return datetime.now(timezone.utc)

    # -- Einstellungen ------------------------------------------------------------
    def places(self) -> dict[str, str]:
        """Kennung -> Bezeichnung; leer, wenn keine Plätze eingerichtet sind"""
        if not self.config.places:
            return {}
        return {**{k: p.label for k, p in self.config.places.items()}, OPEN_PLACE: "ohne Horizontlinie"}

    def select_place(self, place: str, save: bool = True) -> None:
        if place not in self.places():
            raise LimitError(f"Beobachtungsplatz '{place}' ist nicht eingerichtet")
        horizon = None
        if place != OPEN_PLACE:
            horizon = Horizon.load(self._config_dir / self.config.places[place].horizon)
        with self._lock:
            self.place, self._horizon = place, horizon
        if save and self._state_file is not None:
            self._state_file.write_text(json.dumps({"place": place}))
        logger.info("Beobachtungsplatz: %s", self.places()[place])

    def release_daytime(self, on: bool) -> None:
        """Freigabe „Deckel ist drauf“ für Fahrten bei Tageslicht"""
        self._released_until = self.now() + DAYTIME_RELEASE if on else None
        logger.warning("Tagbetrieb %s", "freigegeben bis %s" % self._released_until if on else "gesperrt")

    def daytime_released_until(self) -> datetime | None:
        until = self._released_until
        return until if until is not None and self.now() < until else None

    def sun_altitude(self, when: datetime | None = None) -> float:
        when = when or self.now()
        return altaz(*sun_radec(when), when, self.site)[0]

    # -- Prüfung ------------------------------------------------------------------
    def required_altitude(self, az_deg: float) -> float | None:
        """Mindesthöhe in dieser Richtung; None ohne eingerichtete Plätze"""
        with self._lock:
            place, horizon = self.place, self._horizon
        if not self.config.places:
            return None
        if place is None:
            raise LimitError("Erst den Beobachtungsplatz wählen")
        if horizon is None:
            return self.config.min_altitude_deg
        m = self.config.horizon_margin_deg
        return max(self.config.min_altitude_deg, horizon.highest(az_deg, m) + m)

    def _check_place(self, ra_hours: float, dec_deg: float, when: datetime) -> None:
        alt, az = altaz(ra_hours, dec_deg, when, self.site)
        need = self.required_altitude(az)
        if need is not None and alt < need:
            raise LimitError(
                f"Ziel steht {alt:.1f}° hoch in Azimut {az:.0f}°, am Platz „{self.places()[self.place]}“ ist der Himmel dort erst ab {need:.1f}° frei"
            )

    def check(self, ra_hours: float, dec_deg: float, when: datetime | None = None) -> None:
        """LimitError, wenn die Fahrt nicht erlaubt ist. Lässt sich das nicht
        feststellen, ist sie es auch nicht."""
        try:
            when = when or self.now()
            if not (math.isfinite(ra_hours) and math.isfinite(dec_deg)):
                raise LimitError("Koordinaten ungültig")
            if self.sun_altitude(when) > _SUN_UP_ALT_DEG:
                sep = separation_deg(ra_hours, dec_deg, *sun_radec(when))
                if sep < self.config.sun_separation_deg:
                    raise LimitError(f"Ziel steht nur {sep:.0f}° neben der Sonne (mindestens {self.config.sun_separation_deg:.0f}°)")
                if self.daytime_released_until() is None:
                    raise LimitError("Die Sonne steht über dem Horizont. Fahren nur mit Deckel auf dem Teleskop und freigegebenem Tagbetrieb")
            self._check_place(ra_hours, dec_deg, when)
        except LimitError:
            raise
        except Exception as exc:
            logger.exception("Grenzen nicht prüfbar")
            raise LimitError(f"Grenzen nicht prüfbar, Fahrt gesperrt: {exc}") from exc

    def free_minutes(
        self, ra_hours: float, dec_deg: float, start: datetime | None = None, max_hours: float = 12.0, step_min: float = 2.0
    ) -> float | None:
        """Wie lange das Ziel ab `start` (sonst jetzt) über dem Horizont des Platzes bleibt.
        None ohne eingerichtete Plätze."""
        if not self.config.places:
            return None
        start, t = start or self.now(), 0.0
        while t <= max_hours * 60.0:
            when = start + timedelta(minutes=t)
            alt, az = altaz(ra_hours, dec_deg, when, self.site)
            if alt < self.required_altitude(az):
                return t
            t += step_min
        return max_hours * 60.0


_limits: Limits | None = None
_create_lock = threading.Lock()


def get_limits() -> Limits:
    global _limits
    with _create_lock:
        if _limits is None:
            cfg = get_config()
            _limits = Limits(cfg.limits, cfg.site, DATA_DIR / "limits.json")
        return _limits


def check_slew(ra_hours: float, dec_deg: float) -> None:
    """Für `Exos2Mount.limit_check`"""
    try:
        limits = get_limits()
    except Exception as exc:
        raise LimitError(f"Grenzen nicht prüfbar, Fahrt gesperrt: {exc}") from exc
    try:
        limits.check(ra_hours, dec_deg)
    except LimitError as exc:
        logger.warning("Fahrt auf RA %.4fh/DEC %.3f° abgelehnt: %s", ra_hours, dec_deg, exc)
        raise
