"""GoTo-Endpunkte: Zielobjekt anfahren unter Nutzung des RoboScope-
Kalibriermodells (Phase 5, siehe docs/roboscope_algorithm.md Schritt 5).

Ablauf für POST /target:
    1. Zielobjekt -> reale RA/DEC (J2000): entweder direkt angegeben, oder
       per Katalogname über astro/catalog.py (Sesame-Namensauflösung,
       braucht Internet - im Gegensatz zum lokalen Plate-Solving).
    2. Reale RA/DEC + aktueller Standort/Zeitpunkt -> Teleskop-RA/DEC über
       das zuletzt gespeicherte Kalibriermodell (`CalibrationModel.
       real_to_scope()`, siehe calibration/roboscope.py - kehrt die beim
       Fit gefundene Achsfehlstellung + den RA-Offset um).
    3. Montierung fährt die berechnete Teleskop-RA/DEC an (`mount.slew_to`).

Ohne vorherige Kalibrierung (siehe api/calibration.py) lehnt der Endpunkt
mit einer klaren Fehlermeldung ab, statt naiv RA/DEC 1:1 an die Montierung
durchzureichen - genau das unkalibrierte Verhalten war ja der Ausgangspunkt
des ganzen Projekts.

Nachführung/periodische Korrektur/Verifikation per erneutem Plate-Solve
(BACKLOG.md Phase 5, weitere Punkte) sind noch nicht implementiert - dieser
Endpunkt fährt einmalig an, wie ein klassisches GoTo.
"""

from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, HTTPException

from backend.app.api.calibration import _model_path
from backend.app.api.mount import get_mount
from backend.app.astro.catalog import resolve_target
from backend.app.astro.site import location_from_config, now_utc
from backend.app.calibration.roboscope import CalibrationModel
from backend.app.config import get_config
from backend.app.drivers.mount_exos2 import Exos2Mount
from backend.app.models.schemas import GotoTargetRequest, GotoTargetResult

logger = logging.getLogger(__name__)
router = APIRouter()


def _load_calibration() -> CalibrationModel:
    path = _model_path()
    if not path.exists():
        raise HTTPException(
            status_code=409,
            detail=(
                "Noch keine RoboScope-Kalibrierung vorhanden. Erst über "
                "POST /api/calibration/fit kalibrieren (siehe Kalibrierungs-"
                "Sektion im Web-Interface) - ohne Kalibriermodell wüssten wir "
                "nicht, wie Teleskop-RA/DEC und reale RA/DEC zusammenhängen."
            ),
        )
    return CalibrationModel.from_dict(json.loads(path.read_text()))


@router.post("/target", response_model=GotoTargetResult)
def goto_target(body: GotoTargetRequest, mount: Exos2Mount = Depends(get_mount)):
    if not mount.is_connected:
        raise HTTPException(status_code=409, detail="Montierung nicht verbunden")

    if body.name:
        try:
            ra_hours, dec_deg = resolve_target(body.name)
        except Exception as exc:
            raise HTTPException(
                status_code=422, detail=f"Zielobjekt '{body.name}' nicht auflösbar: {exc}"
            ) from exc
    else:
        ra_hours, dec_deg = body.ra_hours, body.dec_deg

    model = _load_calibration()
    location = location_from_config(get_config().site)
    time = now_utc()
    scope_ra, scope_dec = model.real_to_scope(ra_hours, dec_deg, location, time)

    if not mount.validate_coordinates(scope_ra, scope_dec):
        raise HTTPException(
            status_code=422,
            detail=(
                f"Berechnete Teleskop-Koordinaten (RA {scope_ra:.3f}h, DEC {scope_dec:.2f}°) "
                "liegen außerhalb des gültigen Bereichs - Ziel evtl. unterhalb des Horizonts "
                "oder Kalibriermodell (noch) unplausibel."
            ),
        )

    try:
        mount.slew_to(scope_ra, scope_dec)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"GoTo fehlgeschlagen: {exc}") from exc

    logger.info(
        "GoTo %s: reale RA/DEC %.4fh/%.3f° -> Teleskop-RA/DEC %.4fh/%.3f° (Kalibrierung vom %s, RMS %.1f\")",
        body.name or "(direkte Koordinaten)", ra_hours, dec_deg, scope_ra, scope_dec,
        model.fitted_at_utc, model.rms_error_deg * 3600.0,
    )

    return GotoTargetResult(
        target_name=body.name,
        real_ra_hours=ra_hours,
        real_dec_deg=dec_deg,
        scope_ra_hours=scope_ra,
        scope_dec_deg=scope_dec,
        calibration_fitted_at_utc=model.fitted_at_utc,
        calibration_rms_arcsec=model.rms_error_deg * 3600.0,
    )
