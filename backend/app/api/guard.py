"""Sperre für Endpunkte, die eine laufende Aufnahmereihe stören würden"""

from fastapi import HTTPException

from backend.app.series import get_series


def no_series() -> None:
    """Sperrt Kamera und Fahrten, solange eine Aufnahmereihe läuft. Stop und Parken
    bleiben immer erlaubt und beenden die Reihe."""
    if get_series().active:
        raise HTTPException(status_code=409, detail="Eine Aufnahmereihe läuft. Erst die Reihe beenden")
