"""GoTo-Endpunkte: Zielobjekt anfahren unter Nutzung des Kalibriermodells.

Geplante Endpunkte (siehe BACKLOG.md, Phase 5):
    POST /api/goto/target    (RA, DEC oder Katalogname) -> berechnet Teleskop-
                              RA/DEC via Kalibriermodell, fährt an
    GET  /api/goto/status    -> läuft GoTo noch, Zielabweichung etc.

Nutzt backend/app/calibration/roboscope.py (inverses Modell),
backend/app/astro/, backend/app/drivers/mount_exos2.py.
"""

from fastapi import APIRouter

router = APIRouter()
