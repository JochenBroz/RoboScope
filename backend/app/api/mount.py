"""Montierungs-Endpunkte: Verbindung, manuelles Slew, Positionsabfrage.

Geplante Endpunkte (siehe BACKLOG.md, Phase 2):
    GET  /api/mount/status          -> aktuelle Teleskop-RA/DEC, Verbindungsstatus
    POST /api/mount/connect
    POST /api/mount/slew            (RA, DEC in Teleskop-Koordinaten)
    POST /api/mount/stop

Nutzt backend/app/drivers/mount_exos2.py.
"""

from fastapi import APIRouter

router = APIRouter()
