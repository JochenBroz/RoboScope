"""Kamera-Endpunkte: Gain/Belichtungszeit einstellen, Foto aufnehmen,
Vorschau liefern, FITS-Download.

Nutzt backend/app/drivers/camera_asi.py (AsiCamera). Aufnahmen landen als
FITS in data/captures/<id>.fits, id = UTC-Zeitstempel der Aufnahme. Die
Vorschau wird bei Bedarf aus dem FITS-Rohbild gestreckt (Perzentil-Stretch)
und als PNG ausgeliefert, statt zusätzlich gespeichert zu werden.
"""

from __future__ import annotations

import io
import logging
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from astropy.io import fits
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
from PIL import Image

from backend.app.config import CAPTURES_DIR
from backend.app.drivers.camera_asi import AsiCamera
from backend.app.models.schemas import CameraSettingsRequest, CameraStatus, CaptureInfo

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
    return CaptureInfo(
        id=capture_id,
        gain=int(header.get("GAIN", 0)),
        exposure_s=float(header.get("EXPTIME", 0)),
        timestamp=str(header.get("DATE-OBS", "")),
        width=int(header.get("NAXIS1", 0)),
        height=int(header.get("NAXIS2", 0)),
    )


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


@router.post("/disconnect", response_model=CameraStatus)
def disconnect(cam: AsiCamera = Depends(get_camera)):
    cam.disconnect()
    return _status(cam)


@router.post("/settings", response_model=CameraStatus)
def set_settings(body: CameraSettingsRequest, cam: AsiCamera = Depends(get_camera)):
    if not cam.is_connected:
        raise HTTPException(status_code=409, detail="Kamera nicht verbunden")
    if body.gain is not None:
        cam.set_gain(body.gain)
    if body.exposure_s is not None:
        cam.set_exposure(body.exposure_s)
    return _status(cam)


@router.post("/capture", response_model=CaptureInfo)
def capture(cam: AsiCamera = Depends(get_camera)):
    if not cam.is_connected:
        raise HTTPException(status_code=409, detail="Kamera nicht verbunden")
    capture_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    cam.capture_fits(str(_capture_path(capture_id)))
    return _read_capture_info(capture_id)


@router.get("/captures", response_model=list[CaptureInfo])
def list_captures():
    ids = sorted((p.stem for p in CAPTURES_DIR.glob("*.fits")), reverse=True)
    return [_read_capture_info(cid) for cid in ids]


@router.get("/captures/{capture_id}/fits")
def download_fits(capture_id: str):
    path = _capture_path(capture_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Aufnahme nicht gefunden")
    return FileResponse(path, media_type="application/fits", filename=f"{capture_id}.fits")


@router.get("/captures/{capture_id}/preview")
def preview(capture_id: str):
    path = _capture_path(capture_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Aufnahme nicht gefunden")
    data = fits.getdata(path).astype(np.float32)
    lo, hi = np.percentile(data, [1.0, 99.5])
    if hi <= lo:
        hi = lo + 1.0
    stretched = np.clip((data - lo) / (hi - lo), 0, 1)
    img8 = (stretched * 255).astype(np.uint8)
    buffer = io.BytesIO()
    Image.fromarray(img8, mode="L").save(buffer, format="PNG")
    return Response(content=buffer.getvalue(), media_type="image/png")
