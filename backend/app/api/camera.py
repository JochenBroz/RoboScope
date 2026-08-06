"""Kamera-Endpunkte: Gain/Belichtungszeit einstellen, Foto aufnehmen,
Vorschau liefern, FITS-Download.

Geplante Endpunkte (siehe BACKLOG.md, Phase 1):
    GET  /api/camera/status
    POST /api/camera/settings   (gain, exposure_s)
    POST /api/camera/capture    -> löst Aufnahme aus
    GET  /api/camera/preview/{id}   -> gestrecktes PNG/JPEG für Anzeige
    GET  /api/camera/fits/{id}      -> RAW-Download (FITS)

Nutzt backend/app/drivers/camera_asi.py.
"""

from fastapi import APIRouter

router = APIRouter()
