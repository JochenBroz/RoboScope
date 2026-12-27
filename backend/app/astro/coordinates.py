"""Koordinatentransformationen RA/DEC <-> Alt/Az für Standort und Zeitpunkt,
plus Alt/Az <-> Einheitsvektor (kartesisch, topozentrisch) für die
RoboScope-Kalibrierungsrechnung (siehe calibration/roboscope.py).

Wichtiger Kniff, der in der ganzen Kalibrierung ausgenutzt wird (siehe
calibration/roboscope.py-Moduldoc für die Herleitung): `radec_to_altaz()`
wird nicht nur auf echte (aus Plate-Solving bestimmte) RA/DEC angewandt,
sondern genau dieselbe Funktion wird auch auf die rohen Teleskop-RA/DEC-
Werte der Montierung angewandt ("so tun, als wären es echte RA/DEC"). Das
ist mathematisch zulässig (Näherung erster Ordnung für kleine
Achsfehlstellungen) und macht eigene Stundenwinkel-Formeln überflüssig -
astropy übernimmt die komplette (getestete, korrekte) Sphärentrigonometrie.
"""

from __future__ import annotations

import math

import numpy as np
from astropy import units as u
from astropy.coordinates import FK5, AltAz, EarthLocation, SkyCoord
from astropy.time import Time


def radec_to_altaz(ra_hours: float, dec_deg: float, location: EarthLocation, time: Time) -> tuple[float, float]:
    """RA/DEC (ICRS, Stunden/Grad) -> (Alt, Az) in Grad für Standort+Zeitpunkt."""
    coord = SkyCoord(ra=ra_hours * u.hourangle, dec=dec_deg * u.deg, frame="icrs")
    altaz = coord.transform_to(AltAz(obstime=time, location=location))
    return float(altaz.alt.deg), float(altaz.az.deg)


def j2000_to_date(ra_hours: float, dec_deg: float, time: Time) -> tuple[float, float]:
    """RA/DEC J2000 -> mittlerer Ort des Datums (nur Präzession, 2026 bis zu
    rund 9'). Diese Koordinaten erwartet die Handbox bei GoTo und Sync; sie
    selbst rechnet ihre Kataloge ebenso um. Braucht keine IERS-Daten, geht
    also auch ohne Internet."""
    coord = SkyCoord(ra=ra_hours * u.hourangle, dec=dec_deg * u.deg, frame=FK5(equinox="J2000"))
    now = coord.transform_to(FK5(equinox=time))
    return float(now.ra.hourangle) % 24.0, float(now.dec.deg)


def altaz_to_radec(alt_deg: float, az_deg: float, location: EarthLocation, time: Time) -> tuple[float, float]:
    """(Alt, Az) in Grad -> RA/DEC (ICRS, Stunden/Grad) für Standort+Zeitpunkt."""
    altaz = SkyCoord(alt=alt_deg * u.deg, az=az_deg * u.deg, frame=AltAz(obstime=time, location=location))
    icrs = altaz.transform_to("icrs")
    return float(icrs.ra.hourangle), float(icrs.dec.deg)


def altaz_to_unit_vector(alt_deg: float, az_deg: float) -> np.ndarray:
    """Topozentrischer Einheitsvektor aus Alt/Az. Konvention: x=Nord,
    y=Ost, z=Zenit (Standard-"ENU"-artiges System, Az von Nord über Ost
    gezählt wie in der Astronomie üblich)."""
    alt = math.radians(alt_deg)
    az = math.radians(az_deg)
    return np.array(
        [math.cos(alt) * math.cos(az), math.cos(alt) * math.sin(az), math.sin(alt)]
    )


def unit_vector_to_altaz(v: np.ndarray) -> tuple[float, float]:
    """Kehrfunktion zu `altaz_to_unit_vector` (normalisiert `v` zuerst,
    falls es (z. B. durch eine gefittete Rotation) nicht exakt normiert ist)."""
    v = v / np.linalg.norm(v)
    alt = math.degrees(math.asin(np.clip(v[2], -1.0, 1.0)))
    az = math.degrees(math.atan2(v[1], v[0])) % 360.0
    return alt, az
