"""Auflösen von Objektnamen (Messier/NGC/Sternname/...) zu RA/DEC.

Übernommen aus dem ursprünglichen Exos2-Repo (github.com/JochenBroz/Exos2,
target.py). Nutzt astropy.coordinates.SkyCoord.from_name, das online bei
Sesame/SIMBAD/NED nachschlägt – benötigt Internetzugang (im Gegensatz zum
lokalen Plate-Solving).
"""

from astropy.coordinates import SkyCoord

from backend.app.astro.transits import find_target, load_exoclock


def resolve_target(name: str) -> tuple[float, float]:
    """Gibt (RA in Stunden, DEC in Grad, J2000) für einen Objektnamen zurück,
    z. B. resolve_target("M31") oder resolve_target("Vega")."""
    known = find_target(name, load_exoclock())  # Planeten und Übungssterne gehen ohne Internet
    if known is not None:
        return known.ra_deg / 15.0, known.dec_deg
    coord = SkyCoord.from_name(name)
    return coord.ra.hourangle, coord.dec.deg
