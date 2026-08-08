"""RoboScope-Kalibrierung: aus vorhandenen Aufnahmen (Teleskop-RA/DEC beim
Capture + reale RA/DEC aus Plate-Solving, siehe camera.py) die tatsächliche
Achsfehlstellung der Montierung + einen RA-Nullpunkt-Offset schätzen.

Nutzt backend/app/calibration/roboscope.py (Ausgleichsrechnung) und
backend/app/astro/ (Koordinatentransformationen). Siehe
docs/roboscope_algorithm.md für die Herleitung.

Umfang (siehe BACKLOG.md Phase 4): Fit über bereits vorhandene, manuell
aufgenommene und gelöste Bilder (POST /fit) UND ein automatisierter
Kalibrier-Workflow (POST /auto-run), der die in config/telescopes.yaml
konfigurierten Alt/Az-Richtungen selbständig anfährt, fotografiert und löst.
Beide Wege landen in derselben Ausgleichsrechnung (_fit_and_persist) und
lassen sich beliebig mischen - z. B. automatisch gesammelte Grundpunkte
später manuell um weitere Richtungen ergänzen.

Endpunkte:
    GET  /api/calibration/samples  -> welche vorhandenen Aufnahmen taugen
                                       als Kalibrierpunkt (Teleskop-RA/DEC UND
                                       erfolgreiche Solve-Lösung vorhanden)?
    POST /api/calibration/fit      -> Ausgleichsrechnung über die tauglichen
                                       Aufnahmen (oder eine per capture_ids
                                       eingeschränkte Auswahl), speichert das
                                       Ergebnis unter data/calibration/model.json
    GET  /api/calibration/result   -> zuletzt gespeichertes Kalibriermodell
    POST /api/calibration/auto-run -> automatisierte Kalibrierserie: fährt die
                                       in config/telescopes.yaml konfigurierten
                                       Alt/Az-Richtungen (auto_calibration.points)
                                       nacheinander an, fotografiert, löst und
                                       fittet am Ende automatisch (siehe
                                       auto_run() weiter unten für den Ablauf).
    POST /api/calibration/session/new -> neue Beobachtungs-Session starten
                                       (z. B. nach Ab-/Wiederaufbau der
                                       Montierung, siehe backend/app/session.py)
                                       - archiviert dabei ein bestehendes
                                       Kalibriermodell, da dessen Achsfehl-
                                       stellung ab dem Wiederaufbau nicht mehr
                                       gültig ist.
    GET  /api/calibration/session  -> aktuelle Session (oder null, falls noch
                                       nie eine gestartet wurde).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.app.api.camera import _do_capture, _do_solve, _list_capture_ids, _read_capture_info, get_camera
from backend.app.api.mount import get_mount
from backend.app.astro.coordinates import altaz_to_radec
from backend.app.astro.site import location_from_config, now_utc
from backend.app.calibration.roboscope import CalibrationModel, CalibrationSample, fit_calibration
from backend.app.config import CALIBRATION_DIR, get_config
from backend.app.drivers.camera_asi import AsiCamera
from backend.app.drivers.mount_exos2 import Exos2Mount
from backend.app.models.schemas import (
    AutoCalibrationPointResult,
    AutoCalibrationRunResult,
    CalibrationResult,
    CalibrationSampleInfo,
    SessionInfo,
)
from backend.app.session import current_session_id, current_session_info, start_new_session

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
    beim erfolgreichen Solve (astap.py, persist_wcs).

    Explizit auf frame_type == LIGHT eingeschränkt: Dark-/Flat-Aufnahmen
    bekommen zwar schon beim Capture nie eine Teleskop-Position eingebettet
    (siehe camera.py: _do_capture()) und würden allein dadurch schon
    rausfallen - dieser zusätzliche Check ist Verteidigung in der Tiefe,
    falls z. B. mal jemand einen FITS-Header manuell nachbearbeitet oder ein
    künftiger Bugfix die erste Absicherung versehentlich aufweicht. Ein
    Dark/Flat als Kalibrierpunkt zu verwenden wäre kein Absturz, aber ein
    sehr schwer zu findender, stiller Fehler in der Ausgleichsrechnung.

    Zusätzlich, falls eine Beobachtungs-Session aktiv ist (siehe
    backend/app/session.py): nur Aufnahmen MIT dieser Session-ID zählen als
    tauglich. Grund: die Montierung wird zwischen Beobachtungen an
    verschiedenen Tagen ab- und wieder aufgebaut - Aufnahmen aus einer
    früheren Session (oder ganz ohne Session-ID) beschreiben dann eine
    andere, nicht mehr gültige Achsfehlstellung und würden die
    Ausgleichsrechnung verfälschen. Wurde noch nie eine Session gestartet
    (current_session_id() is None), ändert sich am bisherigen Verhalten
    nichts - rückwärtskompatibel."""
    active_session = current_session_id()
    samples = []
    for capture_id in _list_capture_ids():
        try:
            info = _read_capture_info(capture_id)
        except HTTPException:
            continue  # Datei zwischen glob() und Lesen verschwunden o.ä. - überspringen
        if active_session is not None and info.session_id != active_session:
            continue
        if (
            info.frame_type == "LIGHT"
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


def _fit_and_persist(usable: list[CalibrationSampleInfo], location) -> CalibrationModel:
    """Gemeinsame Fit-Logik für POST /fit und POST /auto-run: baut aus den
    tauglichen Aufnahmen die CalibrationSample-Liste (inkl. Belichtungsmitte-
    Zeitkorrektur), fittet und speichert das Ergebnis. Wirft ValueError bei
    zu wenigen Punkten (< 3, siehe fit_calibration())."""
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

    model = fit_calibration(samples, location)  # kann ValueError werfen (< 3 Punkte)

    CALIBRATION_DIR.mkdir(parents=True, exist_ok=True)
    _model_path().write_text(json.dumps(model.to_dict(), indent=2))
    logger.info(
        "RoboScope-Kalibrierung: %d Punkte, Polfehler Alt=%.3f° Az=%.3f°, RA-Offset=%.4fh, RMS=%.4f°",
        model.n_samples, model.pole_error_alt_deg, model.pole_error_az_deg, model.ra_offset_hours,
        model.rms_error_deg,
    )
    return model


def _load_existing_or_identity(location) -> CalibrationModel:
    """Für den automatischen Kalibrier-Workflow (auto_run() unten): die
    konfigurierten Alt/Az-Kalibrierpunkte müssen in Teleskop-RA/DEC
    umgerechnet werden, um sie anfahren zu können - dafür wird das zuletzt
    gespeicherte Kalibriermodell verwendet, falls vorhanden. Existiert noch
    keins (allererster Lauf), wird ersatzweise perfekte Poleinnordung
    angenommen (CalibrationModel.identity(), siehe calibration/roboscope.py)
    - eine grobe Näherung nur dafür, die konfigurierten Richtungen überhaupt
    anzufahren; das Ergebnis DIESES Laufs liefert danach die echte, gemessene
    Kalibrierung."""
    path = _model_path()
    if path.exists():
        return CalibrationModel.from_dict(json.loads(path.read_text()))
    return CalibrationModel.identity(location)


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

    location = location_from_config(get_config().site)
    try:
        model = _fit_and_persist(usable, location)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return CalibrationResult(**model.to_dict())


@router.post("/auto-run", response_model=AutoCalibrationRunResult)
def auto_run(
    mount: Exos2Mount = Depends(get_mount),
    cam: AsiCamera = Depends(get_camera),
):
    """Automatisierter Kalibrier-Workflow (BACKLOG.md Phase 4): fährt die in
    config/telescopes.yaml (auto_calibration.points) konfigurierten Alt/Az-
    Richtungen nacheinander an, nimmt jeweils ein Bild auf, löst es per
    Plate-Solving und fittet am Ende automatisch über alle tauglichen
    Aufnahmen (auch bereits vorhandene manuelle Punkte, wie POST /fit).

    Läuft synchron durch (wie auch POST /api/goto/center) - blockiert also
    den Request, bis alle Punkte abgearbeitet sind (mehrere Minuten je nach
    Anzahl Punkte, Belichtungszeit und Solve-Dauer). Einzelne fehlgeschlagene
    Punkte (GoTo/Aufnahme/Solve) brechen den Lauf NICHT ab - sie werden mit
    ihrer Fehlermeldung im Ergebnis vermerkt und übersprungen, damit z. B.
    eine durchziehende Wolke bei einem einzelnen Punkt nicht den ganzen Lauf
    zunichtemacht.
    """
    if not mount.is_connected:
        raise HTTPException(status_code=409, detail="Montierung nicht verbunden")
    if not cam.is_connected:
        raise HTTPException(status_code=409, detail="Kamera nicht verbunden")

    cfg = get_config()
    points_cfg = cfg.auto_calibration.points
    if len(points_cfg) < 3:
        raise HTTPException(
            status_code=422,
            detail=(
                "Mindestens 3 Kalibrierpunkte in config/telescopes.yaml (auto_calibration.points) "
                f"nötig, aktuell {len(points_cfg)} konfiguriert."
            ),
        )

    location = location_from_config(cfg.site)
    model = _load_existing_or_identity(location)

    # Lazy Import statt Modul-Ebene: api/goto.py importiert bereits _model_path
    # aus diesem Modul (backend.app.api.calibration) - ein Import auf
    # Modul-Ebene in umgekehrter Richtung würde einen Zirkular-Import
    # auslösen (calibration.py wird u. a. beim App-Start vor goto.py
    # geladen, siehe main.py).
    from backend.app.api.goto import _wait_for_settle

    results: list[AutoCalibrationPointResult] = []
    for point in points_cfg:
        time_now = now_utc()
        real_ra, real_dec = altaz_to_radec(point.alt_deg, point.az_deg, location, time_now)
        scope_ra, scope_dec = model.real_to_scope(real_ra, real_dec, location, time_now)

        entry = AutoCalibrationPointResult(
            label=point.label or f"Alt {point.alt_deg:.0f}° / Az {point.az_deg:.0f}°",
            target_alt_deg=point.alt_deg,
            target_az_deg=point.az_deg,
            scope_ra_hours=scope_ra,
            scope_dec_deg=scope_dec,
        )

        if not mount.validate_coordinates(scope_ra, scope_dec):
            entry.message = "Berechnete Teleskop-Koordinaten außerhalb des gültigen Bereichs - übersprungen."
            logger.warning("Auto-Kalibrierung: Punkt '%s' übersprungen: %s", entry.label, entry.message)
            results.append(entry)
            continue

        start_ra, start_dec = mount.get_position()

        try:
            mount.slew_to(scope_ra, scope_dec)
        except Exception as exc:
            entry.message = f"GoTo fehlgeschlagen: {exc}"
            logger.warning("Auto-Kalibrierung: Punkt '%s' übersprungen: %s", entry.label, entry.message)
            results.append(entry)
            continue

        _wait_for_settle(
            mount, start_ra_hours=start_ra, start_dec_deg=start_dec,
            target_ra_hours=scope_ra, target_dec_deg=scope_dec, timeout_s=cfg.auto_calibration.settle_timeout_s,
        )

        try:
            capture_id = _do_capture(cam, mount)
        except HTTPException as exc:
            entry.message = f"Aufnahme fehlgeschlagen: {exc.detail}"
            logger.warning("Auto-Kalibrierung: Punkt '%s' übersprungen: %s", entry.label, entry.message)
            results.append(entry)
            continue
        entry.capture_id = capture_id

        solve_result = _do_solve(capture_id)
        entry.solved = solve_result.success
        entry.message = "gelöst" if solve_result.success else f"Solve fehlgeschlagen: {solve_result.message}"
        logger.info("Auto-Kalibrierung: Punkt '%s' -> %s", entry.label, entry.message)
        results.append(entry)

    n_solved = sum(1 for r in results if r.solved)
    message = f"{n_solved}/{len(points_cfg)} Punkte erfolgreich gelöst."

    fit_result: CalibrationResult | None = None
    if n_solved >= 3:
        # Fit über ALLE aktuell tauglichen Aufnahmen (nicht nur die gerade
        # gesammelten) - konsistent mit POST /fit, das ebenfalls bereits
        # vorhandene manuelle Punkte mitverwendet.
        usable = _usable_samples()
        try:
            fitted = _fit_and_persist(usable, location)
        except ValueError as exc:
            message += f" Fit fehlgeschlagen: {exc}"
        else:
            fit_result = CalibrationResult(**fitted.to_dict())
            message += " Kalibrierung aktualisiert."
    else:
        message += " Zu wenige erfolgreiche Punkte für einen Fit (mind. 3 nötig)."

    return AutoCalibrationRunResult(points=results, n_solved=n_solved, fit=fit_result, message=message)


@router.get("/result", response_model=CalibrationResult)
def result():
    path = _model_path()
    if not path.exists():
        raise HTTPException(status_code=404, detail="Noch keine Kalibrierung durchgeführt")
    data = json.loads(path.read_text())
    return CalibrationResult(**data)


@router.post("/session/new", response_model=SessionInfo)
def new_session():
    """Startet eine neue Beobachtungs-Session (siehe backend/app/session.py)
    - z. B. nach Ab-/Wiederaufbau der Montierung an einem neuen
    Beobachtungstag. Ab sofort tragen alle neuen Aufnahmen die neue
    Session-ID; ältere Aufnahmen (egal ob aus einer früheren Session oder
    ganz ohne Session-ID) fallen automatisch aus der Kalibrierpunkte-Auswahl
    (`_usable_samples()`).

    Archiviert dabei zusätzlich ein eventuell bestehendes Kalibriermodell
    (umbenennen, NICHT löschen): die beim letzten Fit gefundene
    Achsfehlstellung beschreibt die Montierung im vorherigen physischen
    Aufbau - nach dem Wiederaufbau ist sie nicht mehr gültig, auch wenn
    rein rechnerisch noch genug alte Kalibrierpunkte für einen Fit da wären.
    GoTo (api/goto.py: `_load_calibration()`) lehnt danach sauber mit 409 ab,
    bis erneut kalibriert wurde, statt mit einem falschen Modell anzufahren;
    der automatische Kalibrier-Workflow (POST /auto-run) fängt in dem Fall
    automatisch wieder bei der Annahme perfekter Poleinnordung an
    (`_load_existing_or_identity()`)."""
    info = start_new_session()
    path = _model_path()
    if path.exists():
        archived_path = CALIBRATION_DIR / f"model_previous_{info['session_id']}.json"
        path.rename(archived_path)
        logger.info(
            "Neue Session '%s' gestartet - bisheriges Kalibriermodell archiviert nach %s.",
            info["session_id"], archived_path.name,
        )
    else:
        logger.info("Neue Session '%s' gestartet (kein bestehendes Kalibriermodell vorhanden).", info["session_id"])
    return SessionInfo(
        session_id=info["session_id"], started_at_utc=info["started_at_utc"], usable_samples=len(_usable_samples())
    )


@router.get("/session", response_model=SessionInfo | None)
def get_session():
    info = current_session_info()
    if info is None:
        return None
    return SessionInfo(
        session_id=info["session_id"], started_at_utc=info["started_at_utc"], usable_samples=len(_usable_samples())
    )


def _parse_timestamp(iso: str) -> datetime:
    dt = datetime.fromisoformat(iso)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt
