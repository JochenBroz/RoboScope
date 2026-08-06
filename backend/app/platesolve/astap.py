"""Anbindung an ASTAP für lokales Plate-Solving.

TODO: Implementieren. Geplante Schnittstelle:

def solve(fits_path: str, search_radius_deg: float | None = None) -> "SolveResult":
    '''Ruft ASTAP-Kommandozeile auf einem FITS-Bild auf.

    Returns:
        SolveResult mit ra_deg, dec_deg (Bildmitte, J2000), rotation_deg,
        pixel_scale_arcsec, success: bool
    '''

Benötigt astap_cli (oder GUI mit -f Flag) im PATH bzw. Pfad aus
config/telescopes.yaml (platesolve.executable), sowie passende Sternkatalog-
Indexdateien (Bildfeld des 70/420 ED + ASI178MM beachten).
"""
