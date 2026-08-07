"""Auflösen von Objektnamen (Messier/NGC/Sternname/Sonnensystem-Objekt/...)
zu RA/DEC (ICRS, J2000).

Zwei grundverschiedene Wege, je nach Objekt:
- Sterne/Deep-Sky-Objekte (Messier/NGC/IC/Eigennamen): ortsfest am Himmel,
  daher genügt eine einmalige Namensauflösung. Übernommen aus dem
  ursprünglichen Exos2-Repo (github.com/JochenBroz/Exos2, target.py) -
  astropy.coordinates.SkyCoord.from_name fragt online bei Sesame/SIMBAD/NED
  nach, braucht also Internetzugang (im Gegensatz zum lokalen Plate-Solving).
- Sonne, Mond, Planeten: bewegen sich relativ zum Fixsternhimmel, brauchen
  also eine zeit- (und beim Mond wegen Parallaxe auch standort-)abhängige
  Positionsberechnung (Ephemeride) statt einer einmaligen Namensauflösung.
  astropy.coordinates.get_body() mit der eingebauten "builtin"-Ephemeride
  liefert das OHNE Netzwerkzugriff (kein Download nötig, im Gegensatz zu den
  präziseren JPL-DE-Ephemeriden) - Genauigkeit ca. 1 Bogenminute, für GoTo +
  anschließendes Feinzentrieren (api/goto.py) ausreichend. Deckt Sonne, Mond
  und alle acht Planeten ab; NICHT Pluto (bräuchte eine heruntergeladene
  JPL-Ephemeride) und NICHT Asteroiden/Kometen (bräuchten Bahnelemente +
  Ephemeridenrechnung, üblicherweise über JPL Horizons/astroquery - eigene
  Abhängigkeit, braucht Internet, hier (noch) nicht umgesetzt).
"""

from __future__ import annotations

from astropy.coordinates import EarthLocation, SkyCoord, get_body
from astropy.time import Time

# Deutsche UND englische Namen, da das Web-Interface deutschsprachig ist,
# astropy.coordinates.get_body() aber die englischen Bezeichner erwartet.
_SOLAR_SYSTEM_BODIES = {
    "sonne": "sun", "sun": "sun",
    "mond": "moon", "moon": "moon",
    "merkur": "mercury", "mercury": "mercury",
    "venus": "venus",
    "mars": "mars",
    "jupiter": "jupiter",
    "saturn": "saturn",
    "uranus": "uranus",
    "neptun": "neptune", "neptune": "neptune",
}


def resolve_target(
    name: str, location: EarthLocation | None = None, time: Time | None = None
) -> tuple[float, float]:
    """Gibt (RA in Stunden, DEC in Grad, ICRS/J2000) für einen Objektnamen
    zurück, z. B. resolve_target("M31"), resolve_target("Vega") oder
    resolve_target("Jupiter").

    location/time werden nur für Sonnensystem-Objekte gebraucht (siehe
    Moduldoc) - ohne Angabe wird der aktuelle Standort/Zeitpunkt aus der
    Config verwendet (Lazy-Import von config/astro.site, damit dieses Modul
    wie der Rest von astro/ grundsätzlich mit übergebenen Parametern
    arbeiten kann, siehe astro/coordinates.py, ohne dass bestehende Aufrufer
    Standort/Zeit explizit durchreichen müssen)."""
    body = _SOLAR_SYSTEM_BODIES.get(name.strip().lower())
    if body is not None:
        if location is None or time is None:
            from backend.app.astro.site import location_from_config, now_utc
            from backend.app.config import get_config

            if location is None:
                location = location_from_config(get_config().site)
            if time is None:
                time = now_utc()
        # transform_to("icrs"): get_body() liefert je nach Aufruf eine leicht
        # andere Frame-Variante (GCRS-artig, Epoche = time) - hier explizit
        # nach ICRS/J2000 umrechnen, damit resolve_target() für JEDES Objekt
        # (Stern oder Sonnensystemkörper) denselben Koordinatenrahmen liefert
        # und nachgelagerter Code (astro/coordinates.py: radec_to_altaz()
        # nimmt IMMER ICRS an) nicht zwischen den beiden Fällen unterscheiden muss.
        coord = get_body(body, time, location).transform_to("icrs")
        return coord.ra.hourangle, coord.dec.deg

    coord = SkyCoord.from_name(name)
    return coord.ra.hourangle, coord.dec.deg
