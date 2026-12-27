"""RoboScope-Kalibrierung: aus vorhandenen Aufnahmen (Teleskop-RA/DEC beim
Capture + reale RA/DEC aus Plate-Solving, siehe camera.py) die tatsächliche
Achsfehlstellung der Montierung + einen RA-Nullpunkt-Offset schätzen.

Nutzt backend/app/calibration/roboscope.py (Ausgleichsrechnung) und
backend/app/astro/ (Koordinatentransformationen). Siehe
docs/roboscope_algorithm.md für die Herleitung.

Aktueller Umfang (siehe BACKLOG.md Phase 4): Fit über bereits vorhandene,
manuell aufgenommene und gelöste Bilder. Eine automatisierte Kalibrier-
serie (Montierung fährt selbständig eine Reihe von Richtungen an,
fotografiert, löst) ist noch nicht implementiert - dafür reichen die
Endpunkte hier aber schon als Grundlage.

Endpunkte:
    GET  /api/calibration/samples -> welche vorhandenen Aufnahmen taugen
                                      als Kalibrierpunkt (Teleskop-RA/DEC UND
                                      erfolgreiche Solve-Lösung vorhanden)?
    POST /api/calibration/fit     -> Ausgleichsrechnung über die tauglichen
                                      Aufnahmen (oder eine per capture_ids
                                      eingeschränkte Auswahl), speichert das
                                      Ergebnis unter data/calibration/model.json
    GET  /api/calibration/result  -> zuletzt gespeichertes Kalibriermodell
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.app.api.camera import _list_capture_ids, _read_capture_info
from backend.app.astro.site import location_from_config
from backend.app.calibration.roboscope import CalibrationSample, fit_calibration
from backend.app.config import CALIBRATION_DIR, get_config
from backend.app.models.schemas import CalibrationResult, CalibrationSampleInfo

logger = logging.getLogger(__name__)
router = APIRouter()


def _model_path():
    # Als Funktion statt Modul-Konstante, damit Tests CALIBRATION_DIR per
    # monkeypatch umleiten können (siehe camera.py: _capture_path()-Muster).
    return CALIBRATION_DIR / "model.json"


class CalibrationFitRequest(BaseModel):
    # Optional: nur diese Aufnahmen verwenden (z. B. Ausreißer manuell
    # ausschließen). Ohne Angabe: alle tauglichen Aufnahmen verwenden.
    capture_ids: list[str] | None = None


def _usable_samples() -> list[CalibrationSampleInfo]:
    """Alle Aufnahmen, die Teleskop-RA/DEC UND eine erfolgreiche
    Plate-Solve-Lösung haben - siehe camera.py: SCOPERA/SCOPEDEC werden
    beim Capture geschrieben (falls Montierung verbunden war), CRVAL1/2
    beim erfolgreichen Solve (astap.py, persist_wcs)."""
    samples = []
    for capture_id in _list_capture_ids():
        try:
            info = _read_capture_info(capture_id)
        except HTTPException:
            continue  # Datei zwischen glob() und Lesen verschwunden o.ä. - überspringen
        if (
            not info.handbox_sync
            and info.scope_ra_hours is not None
            and info.scope_dec_deg is not None
            and info.solved_ra_hours is not None
            and info.solved_dec_deg is not None
        ):
            samples.append(
                CalibrationSampleInfo(
                    capture_id=capture_id,
                    timestamp=info.timestamp,
                    exposure_s=info.exposure_s,
                    scope_ra_hours=info.scope_ra_hours,
                    scope_dec_deg=info.scope_dec_deg,
                    solved_ra_hours=info.solved_ra_hours,
                    solved_dec_deg=info.solved_dec_deg,
                )
            )
    return samples


@router.get("/samples", response_model=list[CalibrationSampleInfo])
def list_samples():
    return _usable_samples()


@router.post("/fit", response_model=CalibrationResult)
def fit(body: CalibrationFitRequest | None = None):
    body = body or CalibrationFitRequest()
    usable = _usable_samples()
    if body.capture_ids is not None:
        wanted = set(body.capture_ids)
        usable = [s for s in usable if s.capture_id in wanted]
        missing = wanted - {s.capture_id for s in usable}
        if missing:
            raise HTTPException(
                status_code=422,
                detail=f"Nicht als Kalibrierpunkt tauglich (keine Solve-Lösung?): {sorted(missing)}",
            )

    if len(usable) < 3:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Mindestens 3 taugliche Aufnahmen nötig (Teleskop-RA/DEC + erfolgreicher Solve), "
                f"aktuell {len(usable)} verfügbar. Siehe GET /api/calibration/samples."
            ),
        )

    samples = [
        CalibrationSample(
            scope_ra_hours=s.scope_ra_hours,
            scope_dec_deg=s.scope_dec_deg,
            real_ra_hours=s.solved_ra_hours,
            real_dec_deg=s.solved_dec_deg,
            # DATE-OBS ist der Belichtungsbeginn (siehe camera_asi.py), die
            # Plate-Solve-Lösung beschreibt aber näherungsweise die Mitte
            # der Belichtung (Sterne über die ganze Belichtungsdauer
            # integriert) - für die Zeitreferenz der RA/DEC<->Alt/Az-
            # Umrechnung daher die Belichtungsmitte verwenden, nicht den
            # rohen DATE-OBS-Wert. Bei 15-30s Belichtungen macht das einen
            # spürbaren Unterschied (mehrere hundert Bogensekunden).
            timestamp_utc=_parse_timestamp(s.timestamp) + timedelta(seconds=s.exposure_s / 2.0),
            capture_id=s.capture_id,
        )
        for s in usable
    ]

    location = location_from_config(get_config().site)
    try:
        model = fit_calibration(samples, location)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    CALIBRATION_DIR.mkdir(parents=True, exist_ok=True)
    _model_path().write_text(json.dumps(model.to_dict(), indent=2))
    logger.info(
        "RoboScope-Kalibrierung: %d Punkte, Polfehler Alt=%.3f° Az=%.3f°, RA-Offset=%.4fh, RMS=%.4f°",
        model.n_samples, model.pole_error_alt_deg, model.pole_error_az_deg, model.ra_offset_hours,
        model.rms_error_deg,
    )
    return CalibrationResult(**model.to_dict())


@router.get("/result", response_model=CalibrationResult)
def result():
    path = _model_path()
    if not path.exists():
        raise HTTPException(status_code=404, detail="Noch keine Kalibrierung durchgeführt")
    data = json.loads(path.read_text())
    return CalibrationResult(**data)


def _parse_timestamp(iso: str) -> datetime:
    dt = datetime.fromisoformat(iso)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt
