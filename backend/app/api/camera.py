"""Kamera-Endpunkte: Gain/Belichtungszeit einstellen, Foto aufnehmen,
Vorschau liefern, FITS-Download, Live-Vorschau zum Fokussieren.

Nutzt backend/app/drivers/camera_asi.py (AsiCamera). Aufnahmen landen als
FITS in data/captures/<id>.fits, id = UTC-Zeitstempel der Aufnahme. Die
Einzelbild-Vorschau wird bei Bedarf aus dem FITS-Rohbild gestreckt
(Perzentil-Stretch) und als PNG ausgeliefert, statt zusätzlich gespeichert
zu werden. Die Live-Vorschau (/live) nimmt fortlaufend Bilder mit den
aktuellen Gain/Belichtungs-Einstellungen auf und streamt sie als MJPEG –
für schnelles Fokussieren empfiehlt sich eine kurze Belichtungszeit
(siehe Frontend: Kurzbelichtung-Button).
"""

from __future__ import annotations

import logging
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from astropy.io import fits
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response, StreamingResponse

from backend.app import imaging
from backend.app.api.mount import get_mount
from backend.app.config import CAPTURES_DIR, get_config
from backend.app.drivers.camera_asi import AsiCamera
from backend.app.astro.coordinates import j2000_to_date
from backend.app.astro.site import now_utc, parse_capture_time
from backend.app.drivers.mount_exos2 import Exos2Mount, separation_arcsec
from backend.app.models.schemas import CameraSettingsRequest, CameraStatus, CaptureInfo, PlateSolveResult
from backend.app.platesolve import astap
from backend.app.api.guard import no_series
from backend.app.series import get_series

logger = logging.getLogger(__name__)
router = APIRouter()

_camera: AsiCamera | None = None


def get_camera() -> AsiCamera:
    """FastAPI-Dependency, liefert die (lazy erzeugte) Kamera-Treiberinstanz.

    In Tests per app.dependency_overrides[get_camera] gegen eine Fake-Kamera
    austauschbar, ohne echte Hardware zu benötigen.
    """
    global _camera
    if _camera is None:
        _camera = AsiCamera()
    return _camera


def _status(cam: AsiCamera) -> CameraStatus:
    return CameraStatus(connected=cam.is_connected, gain=cam.gain, exposure_s=cam.exposure_s)


def _capture_path(capture_id: str) -> Path:
    return CAPTURES_DIR / f"{capture_id}.fits"


def _read_capture_info(capture_id: str) -> CaptureInfo:
    path = _capture_path(capture_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Aufnahme nicht gefunden")
    header = fits.getheader(path)
    solved = str(header.get("PLTSOLVD", "")).strip().upper() in ("T", "TRUE", "1")
    return CaptureInfo(
        id=capture_id,
        gain=int(header.get("GAIN", 0)),
        exposure_s=float(header.get("EXPTIME", 0)),
        timestamp=str(header.get("DATE-OBS", "")),
        width=int(header.get("NAXIS1", 0)),
        height=int(header.get("NAXIS2", 0)),
        scope_ra_hours=float(header["SCOPERA"]) if "SCOPERA" in header else None,
        scope_dec_deg=float(header["SCOPEDEC"]) if "SCOPEDEC" in header else None,
        solved_ra_hours=(float(header["CRVAL1"]) / 15.0) % 24.0 if solved and "CRVAL1" in header else None,
        solved_dec_deg=float(header["CRVAL2"]) if solved and "CRVAL2" in header else None,
        handbox_sync=bool(header.get("HBSYNC", False)),
    )


def _mount_position_header(mount: Exos2Mount) -> dict:
    """Liefert die aktuelle Teleskop-RA/DEC als FITS-Header-Zusatzfelder,
    falls die Montierung verbunden ist und eine (nicht zu alte) Position
    gecacht hat - siehe mount_exos2.py: get_position() liefert (None, None),
    wenn noch keine automatische Positionsmeldung eingetroffen ist.

    Best-effort: liefert {} statt einen Fehler zu werfen, falls die
    Montierung nicht verbunden ist oder ihre Position (noch) nicht kennt -
    eine Aufnahme soll auch ohne Montierung möglich sein."""
    if not mount.is_connected:
        return {}
    try:
        ra, dec = mount.get_position()
    except Exception as exc:
        logger.warning("Konnte Montierungsposition nicht für FITS-Header lesen: %s", exc)
        return {}
    if ra is None or dec is None:
        return {}
    extra = {"HBSYNC": (True, "Handbox korrigiert Aufstellung selbst")} if mount.handbox_sync else {}
    return {
        **extra,
        "SCOPERA": (round(ra, 6), "Teleskop-RA [h], unkalibriert"),
        "SCOPEDEC": (round(dec, 6), "Teleskop-DEC [deg], unkalibriert"),
    }


@router.get("/status", response_model=CameraStatus)
def status(cam: AsiCamera = Depends(get_camera)):
    return _status(cam)


@router.post("/connect", response_model=CameraStatus)
def connect(cam: AsiCamera = Depends(get_camera)):
    if not cam.is_connected:
        try:
            cam.connect()
        except Exception as exc:  # Hardware-/Treiberfehler in eine saubere HTTP-Antwort übersetzen
            raise HTTPException(status_code=500, detail=f"Kamera-Verbindung fehlgeschlagen: {exc}") from exc
    return _status(cam)


@router.post("/disconnect", response_model=CameraStatus, dependencies=[Depends(no_series)])
def disconnect(cam: AsiCamera = Depends(get_camera)):
    cam.disconnect()
    return _status(cam)


@router.post("/settings", response_model=CameraStatus, dependencies=[Depends(no_series)])
def set_settings(body: CameraSettingsRequest, cam: AsiCamera = Depends(get_camera)):
    if not cam.is_connected:
        raise HTTPException(status_code=409, detail="Kamera nicht verbunden")
    if body.gain is not None:
        cam.set_gain(body.gain)
    if body.exposure_s is not None:
        cam.set_exposure(body.exposure_s)
    return _status(cam)


def _do_capture(cam: AsiCamera, mount: Exos2Mount) -> str:
    """Nimmt ein FITS auf (inkl. Teleskop-Positions-Header, falls verfügbar)
    und liefert die Aufnahme-ID. Eigene Funktion statt nur Endpunkt-Body,
    damit auch api/goto.py (Feinzentrieren, POST /api/goto/center) dieselbe
    Aufnahmelogik nutzen kann, ohne sie zu duplizieren oder intern über HTTP
    gegen sich selbst zu callen."""
    if not cam.is_connected:
        raise HTTPException(status_code=409, detail="Kamera nicht verbunden")
    capture_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    cam.capture_fits(str(_capture_path(capture_id)), header_extra=_mount_position_header(mount))
    return capture_id


def _do_solve(capture_id: str) -> astap.SolveResult:
    """Wie solve_capture() unten, gibt aber das rohe SolveResult zurück statt
    des Response-Schemas - für die Wiederverwendung aus api/goto.py."""
    path = _capture_path(capture_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Aufnahme nicht gefunden")
    cfg = get_config()
    fov_deg = astap.fov_from_profile(cfg.active)
    return astap.solve(
        str(path),
        executable=cfg.platesolve.executable,
        search_radius_deg=cfg.platesolve.search_radius_deg,
        fov_deg=fov_deg,
        timeout_s=cfg.platesolve.timeout_s,
    )


@router.post("/capture", response_model=CaptureInfo, dependencies=[Depends(no_series)])
def capture(cam: AsiCamera = Depends(get_camera), mount: Exos2Mount = Depends(get_mount)):
    capture_id = _do_capture(cam, mount)
    return _read_capture_info(capture_id)


def _list_capture_ids() -> list[str]:
    return sorted((p.stem for p in CAPTURES_DIR.glob("*.fits")), reverse=True)


@router.get("/captures", response_model=list[CaptureInfo])
def list_captures():
    return [_read_capture_info(cid) for cid in _list_capture_ids()]


@router.delete("/captures/{capture_id}")
def delete_capture(capture_id: str):
    path = _capture_path(capture_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Aufnahme nicht gefunden")
    path.unlink()
    return {"deleted": capture_id}


@router.get("/captures/{capture_id}/fits")
def download_fits(capture_id: str):
    path = _capture_path(capture_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Aufnahme nicht gefunden")
    return FileResponse(path, media_type="application/fits", filename=f"{capture_id}.fits")


@router.post("/captures/{capture_id}/solve", response_model=PlateSolveResult)
def solve_capture(capture_id: str, mount: Exos2Mount = Depends(get_mount)):
    """Plate-Solving einer bestehenden Aufnahme via ASTAP (lokal, kein
    Internetzugang nötig - im Gegensatz zu astro.catalog.resolve_target()).

    Liefert bei Erfolg die reale Himmelsposition (RA/DEC, J2000) der
    Bildmitte sowie Feldrotation und Pixelskala. Das ist der erste Baustein
    der RoboScope-Kalibrierung (Phase 4): erst wenn wir zu einer bekannten
    Teleskop-RA/DEC-Stellung die reale Himmelsposition kennen, können wir
    daraus die tatsächliche Achsausrichtung der Montierung bestimmen.

    Mit Handbox-Firmware K4b geht die Lösung zusätzlich als Sync an die
    Handbox, falls das Rohr noch dort steht, wo die Aufnahme entstand.
    """
    result = _do_solve(capture_id)
    response = PlateSolveResult(**asdict(result))
    if result.success and mount.is_connected and mount.handbox_sync:
        response.sync_accepted, response.sync_message = _sync_solution(capture_id, result, mount)
    return response


# Rohr gilt als unbewegt, wenn die gemeldete Position höchstens so weit von der
# bei der Aufnahme abweicht (die Nachführung hält RA/DEC konstant).
_SYNC_SAME_POSITION_ARCSEC = 30.0
_SYNC_MAX_AGE_S = 600.0


def _sync_solution(capture_id: str, result: astap.SolveResult, mount: Exos2Mount) -> tuple[bool | None, str]:
    """Gelöste Aufnahme als Sync senden. (None, Grund), wenn nicht gesendet."""
    info = _read_capture_info(capture_id)
    if not info.handbox_sync or info.scope_ra_hours is None or info.scope_dec_deg is None:
        return None, "Kein Sync: Aufnahme ohne passende Montierungsposition"
    taken = parse_capture_time(info.timestamp)
    now = now_utc()
    if (now - taken).sec > _SYNC_MAX_AGE_S:
        return None, "Kein Sync: Aufnahme ist zu alt"
    ra, dec = mount.get_position()
    if ra is None or dec is None:
        return None, "Kein Sync: Position der Montierung unbekannt"
    if separation_arcsec(info.scope_ra_hours, info.scope_dec_deg, ra, dec) > _SYNC_SAME_POSITION_ARCSEC:
        return None, "Kein Sync: Montierung steht nicht mehr wie bei der Aufnahme"
    try:
        accepted = mount.sync_checked(*j2000_to_date(result.ra_hours, result.dec_deg, now))
    except Exception as exc:
        logger.warning("Sync nach Plate-Solve nicht möglich: %s", exc)
        return None, f"Kein Sync: {exc}"
    return accepted, "Sync übernommen" if accepted else "Sync von der Handbox abgewiesen"


@router.get("/captures/{capture_id}/preview")
def preview(capture_id: str):
    path = _capture_path(capture_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Aufnahme nicht gefunden")
    return Response(content=imaging.to_png_bytes(fits.getdata(path)), media_type="image/png")


@router.get("/live", dependencies=[Depends(no_series)])
def live_view(cam: AsiCamera = Depends(get_camera)):
    """Fortlaufender MJPEG-Stream (aktuelle Gain/Belichtungs-Einstellungen)
    zum Fokussieren. Einfach als <img src="/api/camera/live"> einbinden.

    Läuft als synchroner Generator in Starlettes Threadpool (siehe
    iterate_in_threadpool), blockiert also nicht den Event-Loop für andere
    Requests (z. B. /status-Polling im Frontend) während einer Belichtung.
    """
    if not cam.is_connected:
        raise HTTPException(status_code=409, detail="Kamera nicht verbunden")

    def frame_generator():
        frame_count = 0
        while not get_series().active:
            try:
                data = cam.capture()
            except Exception as exc:
                logger.warning("Live-Vorschau beendet (Aufnahmefehler): %s", exc)
                return
            frame_count += 1
            if frame_count == 1 or frame_count % 20 == 0:
                # Hilft beim Debuggen von "Bild bleibt schwarz": zeigt, ob
                # überhaupt Signal ankommt (min/max nahe beieinander/niedrig
                # => zu wenig Belichtung/Gain, nicht zwingend ein Softwarefehler).
                logger.info(
                    "Live-Frame %d: min=%s max=%s mean=%.1f gain=%s exposure_s=%s",
                    frame_count, int(data.min()), int(data.max()), float(data.mean()),
                    cam.gain, cam.exposure_s,
                )
            yield (
                b"--frame\r\nContent-Type: image/jpeg\r\n\r\n"
                + imaging.to_jpeg_bytes(data)
                + b"\r\n"
            )

    return StreamingResponse(frame_generator(), media_type="multipart/x-mixed-replace; boundary=frame")
