"""Montierungs-Endpunkte: Verbindung, Positionsabfrage, GoTo, Stop, Park,
Sync, kleine Korrekturbewegungen (Nudge).

Nutzt backend/app/drivers/mount_exos2.py (Exos2Mount). Koordinaten sind
durchgehend Teleskop-RA/DEC (RA in Stunden, DEC in Grad) – siehe
docs/roboscope_algorithm.md für den Unterschied zu realen Himmels-RA/DEC;
die Umrechnung dazwischen kommt erst mit der RoboScope-Kalibrierung
(Phase 4/5).
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException

from backend.app.api.guard import no_series
from backend.app.config import get_config
from backend.app.drivers.mount_exos2 import Exos2Mount, HandboxError
from backend.app.limits import LimitError, check_slew
from backend.app.models.schemas import MountGotoRequest, MountMoveRequest, MountStatus

logger = logging.getLogger(__name__)
router = APIRouter()

_mount: Exos2Mount | None = None


def get_mount() -> Exos2Mount:
    """FastAPI-Dependency, liefert die (lazy erzeugte) Montierungs-Treiber-
    instanz. In Tests per app.dependency_overrides[get_mount] gegen eine
    Fake-Montierung austauschbar, ohne echte Hardware zu benötigen.
    """
    global _mount
    if _mount is None:
        configured_port = get_config().mount.port
        port = None if configured_port in (None, "auto") else configured_port
        _mount = Exos2Mount(port=port, limit_check=check_slew, site=get_config().site)
    return _mount


def _status(m: Exos2Mount) -> MountStatus:
    ra, dec = (None, None)
    if m.is_connected:
        try:
            ra, dec = m.get_position()
        except Exception as exc:
            # Verbindung kann zwischen is_connected-Check und Positions-
            # abfrage sterben (z. B. USB-Adapter gezogen) - dann sauber als
            # "getrennt" melden statt den Request mit 500 crashen zu lassen.
            logger.warning("Positionsabfrage fehlgeschlagen: %s", exc)
    clock_state, clock_text = m.clock_state()
    return MountStatus(
        connected=m.is_connected,
        ra_hours=ra,
        dec_deg=dec,
        site_longitude_deg=m.site_lon,
        site_latitude_deg=m.site_lat,
        handbox_sync=m.is_connected and m.handbox_sync,
        clock_state=clock_state,
        clock_text=clock_text,
    )


def _require_connected(m: Exos2Mount) -> None:
    if not m.is_connected:
        raise HTTPException(status_code=409, detail="Montierung nicht verbunden")


def _run_command(action: str, fn, *args) -> None:
    """Führt einen Montierungsbefehl aus und übersetzt Kommunikationsfehler
    (z. B. USB-Verbindung verloren) in eine saubere 500-Antwort statt eines
    unbehandelten Absturzes."""
    try:
        fn(*args)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"{action} fehlgeschlagen: {exc}") from exc


@router.get("/status", response_model=MountStatus)
def status(m: Exos2Mount = Depends(get_mount)):
    return _status(m)


@router.post("/connect", response_model=MountStatus)
def connect(m: Exos2Mount = Depends(get_mount)):
    if not m.is_connected:
        try:
            m.connect()
        except Exception as exc:  # Hardware-/Treiberfehler in eine saubere HTTP-Antwort übersetzen
            raise HTTPException(status_code=500, detail=f"Montierung-Verbindung fehlgeschlagen: {exc}") from exc
    return _status(m)


@router.post("/disconnect", response_model=MountStatus, dependencies=[Depends(no_series)])
def disconnect(m: Exos2Mount = Depends(get_mount)):
    m.disconnect()
    return _status(m)


@router.post("/clock/set", response_model=MountStatus, dependencies=[Depends(no_series)])
def set_clock(m: Exos2Mount = Depends(get_mount)):
    """Datum, Uhrzeit und Standort an die Handbox senden (Firmware K4b, nur in Grundstellung)"""
    _require_connected(m)
    try:
        m.set_clock_and_site()
    except HandboxError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Uhr stellen fehlgeschlagen: {exc}") from exc
    return _status(m)


@router.post("/clock/confirm", response_model=MountStatus)
def confirm_clock(m: Exos2Mount = Depends(get_mount)):
    """Der Nutzer hat Datum, Uhrzeit und Standort an der Handbox angesehen, weil sie nicht messbar sind"""
    _require_connected(m)
    try:
        m.confirm_clock()
    except LimitError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Bestätigen fehlgeschlagen: {exc}") from exc
    return _status(m)


@router.post("/goto", response_model=MountStatus, dependencies=[Depends(no_series)])
def goto(body: MountGotoRequest, m: Exos2Mount = Depends(get_mount)):
    _require_connected(m)
    try:
        m.slew_to(body.ra_hours, body.dec_deg)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"GoTo fehlgeschlagen: {exc}") from exc
    return _status(m)


@router.post("/stop", response_model=MountStatus)
def stop(m: Exos2Mount = Depends(get_mount)):
    _require_connected(m)
    _run_command("Stop", m.stop)
    return _status(m)


@router.post("/park", response_model=MountStatus)
def park(m: Exos2Mount = Depends(get_mount)):
    _require_connected(m)
    _run_command("Parken", m.park)
    return _status(m)


@router.post("/sync", response_model=MountStatus, dependencies=[Depends(no_series)])
def sync(body: MountGotoRequest, m: Exos2Mount = Depends(get_mount)):
    """Setzt die aktuelle Teleskopposition auf die angegebene RA/DEC –
    für die manuelle Erstausrichtung (z. B. nachdem ein bekannter Stern
    zentriert wurde)."""
    _require_connected(m)
    _run_command("Sync", m.sync, body.ra_hours, body.dec_deg)
    return _status(m)


@router.post("/move", response_model=MountStatus, dependencies=[Depends(no_series)])
def move(body: MountMoveRequest, m: Exos2Mount = Depends(get_mount)):
    """Kleine Korrekturbewegung relativ zur aktuellen Position (Nudge),
    z. B. zum Zentrieren eines Objekts nach einem GoTo."""
    _require_connected(m)
    try:
        ra, _dec, ra_new, _dec_new = m.move_relative(body.dra_deg, body.ddec_deg)
    except LimitError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Bewegung fehlgeschlagen: {exc}") from exc
    if ra is None:
        raise HTTPException(status_code=502, detail="Aktuelle Position konnte nicht von der Montierung gelesen werden")
    if ra_new is None:
        raise HTTPException(status_code=422, detail="Bewegung würde ungültige Koordinaten ergeben")
    return _status(m)
