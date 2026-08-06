"""RoboScope-Kalibrierung: Testaufnahmeserie starten, Fortschritt,
Kalibrierergebnis abrufen/speichern.

Geplante Endpunkte (siehe BACKLOG.md, Phase 4, und docs/roboscope_algorithm.md):
    POST /api/calibration/start     -> startet Serie von Testaufnahmen + Plate-Solving
    GET  /api/calibration/status    -> Fortschritt (welche Richtung, Solve ok/fehlgeschlagen)
    GET  /api/calibration/result    -> aktuelles Kalibriermodell (Achsfehler, Offset)

Nutzt backend/app/calibration/roboscope.py, backend/app/platesolve/astap.py,
backend/app/astro/.
"""

from fastapi import APIRouter

router = APIRouter()
