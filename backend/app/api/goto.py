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

POST /center (Feinzentrieren, "Delta-Nudge"): löst nach einem GoTo das
verbleibende kleine Restproblem empirisch statt über das Kalibriermodell.
Hintergrund (siehe Chat vom 2026-08-06/07): reale Feldtests zeigten einen
systematischen Restfehler, der auch mit vielen zusätzlichen Kalibrierpunkten
nicht kleiner wurde - Verdacht: mechanischer Schrittverlust (schlechte
Balance -> Motor verliert unter Last vereinzelt Schritte), was die
Teleskop-RA/DEC selbst (die Grundlage JEDES Kalibriermodells) verfälscht,
bevor sie überhaupt in den Fit eingeht. Kein Rotationsmodell kann das
reparieren. Der Ausweg: nach dem GoTo ein Bild aufnehmen, per ASTAP lösen,
den realen Restfehler (Soll- vs. Ist-Himmelsposition) direkt 1:1 als
Teleskop-RA/DEC-Delta anfahren (`mount.move_relative`) - ohne nochmal durchs
Rotationsmodell zu gehen. Für die kleinen Restwinkel (typischerweise wenige
Bogenminuten) ist die Näherung "Delta in echten Koordinaten ==  Delta in
Teleskop-Koordinaten" mehr als gut genug, und sie ist unabhängig davon, ob
der Restfehler von Polfehler, Backlash, Schrittverlust oder sonst etwas
kommt - sie korrigiert das tatsächlich beobachtete Ergebnis, nicht ein
Modell davon. Wiederholt das bis zur Toleranz oder max_iterations, weil ein
einzelner Korrekturschritt bei mechanischem Schrittverlust selbst wieder
ungenau sein kann.

POST /series/start, /series/stop, GET /series/status (Serienaufnahme): wie
Feinzentrieren, aber OHNE max_iterations/Toleranz-Abbruch - läuft als
Hintergrund-Thread unbegrenzt weiter (Aufnahme -> Solve -> Delta-Nudge ->
von vorn), bis POST /series/stop aufgerufen wird. Deckt BACKLOG.md Phase 5
("Nachführung", "Periodische Korrektur/Re-Kalibrierung") ab: gleicht nicht
nur die anfängliche Positionierung aus, sondern auch die zeitliche Drift,
die durch unvollkommene Poleinnordung/Nachführung entsteht, indem einfach
immer wieder nachgemessen und nachjustiert wird - eine Art Autoguiding ohne
Guidingkamera, nur mit dem Hauptbild und Plate-Solving statt Sternverfolgung
(entsprechend langsamer, aber ohne zusätzliche Hardware). Sinnvoll auch für
Tests ohne Sternhimmel (z. B. tagsüber): die Montierung fährt bei
fehlschlagendem Solve einfach nicht nach, versucht es aber in der nächsten
Runde erneut - kein Absturz, nur kein Fortschritt, bis wieder etwas lösbar
ist.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone

from astropy.coordinates import SkyCoord
from astropy import units as u
from fastapi import APIRouter, Depends, HTTPException

from backend.app.api.calibration import _model_path
from backend.app.api.camera import _do_capture, _do_solve, get_camera
from backend.app.api.mount import get_mount
from backend.app.astro.catalog import resolve_target
from backend.app.astro.site import location_from_config, now_utc
from backend.app.calibration.roboscope import CalibrationModel
from backend.app.config import get_config
from backend.app.drivers.camera_asi import AsiCamera
from backend.app.drivers.mount_exos2 import Exos2Mount
from backend.app.models.schemas import (
    CenteringStepInfo,
    GotoCenterRequest,
    GotoCenterResult,
    GotoTargetRequest,
    GotoTargetResult,
    SeriesStartRequest,
    SeriesStatus,
)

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


def _resolve_target_radec(name: str | None, ra_hours: float | None, dec_deg: float | None) -> tuple[float, float]:
    """Zielobjekt (Katalogname ODER direkte RA/DEC) -> reale RA/DEC (J2000).
    Gemeinsame Auflösung für /target und /center."""
    if name:
        try:
            return resolve_target(name)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Zielobjekt '{name}' nicht auflösbar: {exc}") from exc
    return ra_hours, dec_deg


def _wrapped_ra_delta_hours(target_ra_hours: float, current_ra_hours: float) -> float:
    """Kürzester Weg von current nach target auf dem 24h-Ring, in (-12, 12]."""
    return (target_ra_hours - current_ra_hours + 12.0) % 24.0 - 12.0


def _angular_separation_arcsec(ra1_hours: float, dec1_deg: float, ra2_hours: float, dec2_deg: float) -> float:
    """Echter Winkelabstand zweier RA/DEC-Positionen (Großkreis, nicht die
    naive Differenz - RA-Grad schrumpfen mit cos(DEC), das muss korrekt mit
    rein). astropy übernimmt das."""
    c1 = SkyCoord(ra=ra1_hours * u.hourangle, dec=dec1_deg * u.deg)
    c2 = SkyCoord(ra=ra2_hours * u.hourangle, dec=dec2_deg * u.deg)
    return float(c1.separation(c2).arcsec)


def _wait_for_settle(
    mount: Exos2Mount,
    target_ra_hours: float | None = None,
    target_dec_deg: float | None = None,
    timeout_s: float = 20.0,
    poll_interval_s: float = 1.0,
    stable_reads_required: int = 2,
    target_tolerance_arcsec: float = 1800.0,
) -> None:
    """Wartet, bis die Montierung eine Korrekturbewegung/ein GoTo tatsächlich
    physisch abgeschlossen hat (oder bis zum Timeout) - bevor wir ein neues
    Bild aufnehmen. Ohne das würde ein Solve mitten in der Bewegung ausgelöst
    (Bewegungsunschärfe -> Solve schlägt fehl oder liefert Unsinn), analog
    zum DATE-OBS-Timing-Bug bei der Kalibrierung.

    WICHTIG (Bug gefunden 2026-08-08, Feldtest mit Taghimmel-Testlauf des
    automatischen Kalibrier-Workflows): "eingeschwungen" NUR daran
    festzumachen, dass zwei aufeinanderfolgende gemeldete Positionen exakt
    gleich sind, reicht nicht - die Montierung sendet ihre Position laut
    Protokoll nur ca. 1x/s "von sich aus" (siehe mount_exos2.py-Moduldoc).
    Kommt zwischen dem Absetzen des GoTo-Kommandos (Fire-and-Forget, siehe
    dort) und der ersten Positionsmeldung, die die neue Bewegung
    widerspiegelt, eine spürbare Verzögerung, lesen die ersten ein oder zwei
    Abfragen hier noch den alten, alten (unveränderten) Positions-Cache -
    das sieht fälschlich schon "stabil" aus, obwohl das Teleskop gerade erst
    losfährt ("Shoot-and-forget": Aufnahme startet, bevor überhaupt eine
    Bewegung stattgefunden hat). Deshalb zusätzlich zur reinen
    Stabilitätsprüfung: falls ein Zielpunkt angegeben ist, muss die
    gemeldete Position auch tatsächlich (grob) in dessen Nähe liegen -
    target_tolerance_arcsec ist bewusst großzügig (Default 0.5°, nicht
    Bogensekunden-genau), das übernimmt danach ohnehin das Feinzentrieren/
    Plate-Solving; hier geht es nur darum, ein "stabil, aber noch an der
    alten oder einer falschen Position" zuverlässig auszuschließen. Ohne
    target_ra_hours/target_dec_deg (z. B. wenn kein Zielpunkt bekannt ist)
    fällt die Funktion auf die reine Stabilitätsprüfung zurück wie bisher.

    Best-effort: kein Fehler bei Timeout, nur eine Log-Warnung - lieber mit
    einem eventuell noch leicht unscharfen oder nicht ganz erreichten Bild
    weitermachen (der nächste Solve schlägt dann halt fehl oder das nächste
    Feinzentrieren korrigiert nach) als den ganzen Zentrier-Vorgang daran
    scheitern zu lassen."""
    has_target = target_ra_hours is not None and target_dec_deg is not None
    last: tuple[float, float] | None = None
    stable_count = 0
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        time.sleep(poll_interval_s)
        ra, dec = mount.get_position()
        if ra is None or dec is None:
            continue
        is_stable = last is not None and abs(ra - last[0]) < 0.001 and abs(dec - last[1]) < 0.001
        is_near_target = (
            not has_target
            or _angular_separation_arcsec(target_ra_hours, target_dec_deg, ra, dec) <= target_tolerance_arcsec
        )
        if is_stable and is_near_target:
            stable_count += 1
            if stable_count >= stable_reads_required:
                return
        else:
            stable_count = 0
        last = (ra, dec)
    logger.warning(
        "Montierung nach Korrekturbewegung nicht als eingeschwungen%s erkannt (Timeout %.0fs) - fahre trotzdem fort.",
        " bzw. nicht in Zielnähe" if has_target else "",
        timeout_s,
    )


@router.post("/target", response_model=GotoTargetResult)
def goto_target(body: GotoTargetRequest, mount: Exos2Mount = Depends(get_mount)):
    if not mount.is_connected:
        raise HTTPException(status_code=409, detail="Montierung nicht verbunden")

    ra_hours, dec_deg = _resolve_target_radec(body.name, body.ra_hours, body.dec_deg)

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


@router.post("/center", response_model=GotoCenterResult)
def goto_center(
    body: GotoCenterRequest,
    mount: Exos2Mount = Depends(get_mount),
    cam: AsiCamera = Depends(get_camera),
):
    if not mount.is_connected:
        raise HTTPException(status_code=409, detail="Montierung nicht verbunden")
    if not cam.is_connected:
        raise HTTPException(status_code=409, detail="Kamera nicht verbunden")

    ra_hours, dec_deg = _resolve_target_radec(body.name, body.ra_hours, body.dec_deg)

    steps: list[CenteringStepInfo] = []
    for iteration in range(1, body.max_iterations + 1):
        capture_id = _do_capture(cam, mount)
        solve_result = _do_solve(capture_id)

        if not solve_result.success:
            message = f"Solve fehlgeschlagen bei Iteration {iteration}: {solve_result.message}"
            if steps:
                # Wir haben schon mindestens einen erfolgreichen Korrekturschritt
                # gemacht - besser als nichts, also als (nicht konvergiertes)
                # Teilergebnis zurückgeben statt hart zu scheitern.
                logger.warning(message)
                return GotoCenterResult(
                    target_name=body.name, real_ra_hours=ra_hours, real_dec_deg=dec_deg,
                    converged=False, final_residual_arcsec=steps[-1].residual_arcsec,
                    steps=steps, message=message,
                )
            raise HTTPException(status_code=422, detail=message)

        residual_arcsec = _angular_separation_arcsec(
            ra_hours, dec_deg, solve_result.ra_hours, solve_result.dec_deg
        )

        if residual_arcsec <= body.tolerance_arcsec:
            steps.append(
                CenteringStepInfo(
                    iteration=iteration, capture_id=capture_id,
                    solved_ra_hours=solve_result.ra_hours, solved_dec_deg=solve_result.dec_deg,
                    residual_arcsec=residual_arcsec, applied_dra_deg=0.0, applied_ddec_deg=0.0,
                )
            )
            logger.info("Feinzentrieren konvergiert nach %d Iteration(en), Restfehler %.1f\"", iteration, residual_arcsec)
            return GotoCenterResult(
                target_name=body.name, real_ra_hours=ra_hours, real_dec_deg=dec_deg,
                converged=True, final_residual_arcsec=residual_arcsec, steps=steps,
                message=f"Konvergiert nach {iteration} Iteration(en).",
            )

        # Restfehler direkt als Teleskop-RA/DEC-Delta anfahren (kein Umweg
        # über das Kalibriermodell - siehe Moduldoc oben). RA-Delta über den
        # 24h-Ring kürzest umgerechnet, DEC-Delta direkt.
        dra_deg = _wrapped_ra_delta_hours(ra_hours, solve_result.ra_hours) * 15.0
        ddec_deg = dec_deg - solve_result.dec_deg

        steps.append(
            CenteringStepInfo(
                iteration=iteration, capture_id=capture_id,
                solved_ra_hours=solve_result.ra_hours, solved_dec_deg=solve_result.dec_deg,
                residual_arcsec=residual_arcsec, applied_dra_deg=dra_deg, applied_ddec_deg=ddec_deg,
            )
        )

        _, _, ra_new, dec_new = mount.move_relative(dra_deg, ddec_deg)
        if ra_new is None:
            message = f"Korrekturbewegung bei Iteration {iteration} fehlgeschlagen (ungültige Zielposition oder Montierungsposition unbekannt)."
            logger.warning(message)
            return GotoCenterResult(
                target_name=body.name, real_ra_hours=ra_hours, real_dec_deg=dec_deg,
                converged=False, final_residual_arcsec=residual_arcsec, steps=steps, message=message,
            )

        _wait_for_settle(mount, target_ra_hours=ra_new, target_dec_deg=dec_new)

    logger.info(
        "Feinzentrieren nach %d Iterationen nicht konvergiert, letzter Restfehler %.1f\"",
        body.max_iterations, steps[-1].residual_arcsec,
    )
    return GotoCenterResult(
        target_name=body.name, real_ra_hours=ra_hours, real_dec_deg=dec_deg,
        converged=False, final_residual_arcsec=steps[-1].residual_arcsec, steps=steps,
        message=f"Nicht konvergiert nach {body.max_iterations} Iteration(en) (Toleranz {body.tolerance_arcsec}\").",
    )


class _SeriesRunner:
    """Hintergrund-Thread für die Serienaufnahme (siehe Moduldoc oben):
    Aufnahme -> Solve -> Delta-Nudge gegen ein festes Ziel -> von vorn, ohne
    Abbruch durch Toleranz/max_iterations - läuft weiter, bis stop()
    aufgerufen wird. Ein einzelnes Singleton (analog zu _mount/_camera in
    mount.py/camera.py), weil zu jedem Zeitpunkt sinnvollerweise nur eine
    Serie gleichzeitig laufen kann (dieselbe Montierung/Kamera).

    Architektur an mount_exos2.py angelehnt: ein Hintergrund-Thread + ein
    Lock, der den gemeinsamen Zustand schützt (von GET /series/status aus
    einem anderen Thread gelesen, während der Loop-Thread ihn schreibt).
    "Stop" wirkt erst NACH der gerade laufenden Aufnahme/Solve-Runde - die
    Kamera kennt (wie überall sonst in RoboScope) kein Abbruch-Kommando
    mitten in einer Belichtung."""

    MAX_HISTORY = 50
    # Kurze Pause nach einem Fehler (Solve-Fehlschlag, Verbindung verloren
    # o. ä.), bevor die nächste Runde versucht wird - verhindert, dass ein
    # dauerhafter Fehler (z. B. Kamera getrennt) den Thread in eine
    # Busy-Loop ohne jede Wartezeit zwischen den Versuchen laufen lässt.
    ERROR_BACKOFF_S = 2.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._running = False
        self._stop_requested = False
        self.target_name: str | None = None
        self.real_ra_hours: float | None = None
        self.real_dec_deg: float | None = None
        self.tolerance_arcsec: float = 90.0
        self.started_at_utc: str | None = None
        self.iteration = 0
        self.last_residual_arcsec: float | None = None
        self.last_error: str | None = None
        self.steps: list[CenteringStepInfo] = []

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def start(
        self,
        name: str | None,
        ra_hours: float,
        dec_deg: float,
        tolerance_arcsec: float,
        mount: Exos2Mount,
        cam: AsiCamera,
    ) -> None:
        with self._lock:
            if self._running:
                raise RuntimeError("Serienaufnahme läuft bereits - erst POST /api/goto/series/stop aufrufen.")
            self._running = True
            self._stop_requested = False
            self.target_name = name
            self.real_ra_hours = ra_hours
            self.real_dec_deg = dec_deg
            self.tolerance_arcsec = tolerance_arcsec
            self.started_at_utc = datetime.now(timezone.utc).isoformat()
            self.iteration = 0
            self.last_residual_arcsec = None
            self.last_error = None
            self.steps = []
        self._thread = threading.Thread(target=self._run, args=(mount, cam), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._stop_requested = True

    def status(self) -> SeriesStatus:
        with self._lock:
            return SeriesStatus(
                running=self._running,
                target_name=self.target_name,
                real_ra_hours=self.real_ra_hours,
                real_dec_deg=self.real_dec_deg,
                tolerance_arcsec=self.tolerance_arcsec,
                started_at_utc=self.started_at_utc,
                iteration=self.iteration,
                last_residual_arcsec=self.last_residual_arcsec,
                last_error=self.last_error,
                steps=list(self.steps),
            )

    def _run(self, mount: Exos2Mount, cam: AsiCamera) -> None:
        while True:
            with self._lock:
                if self._stop_requested:
                    self._running = False
                    logger.info("Serienaufnahme gestoppt nach %d Runde(n).", self.iteration)
                    return

            try:
                capture_id = _do_capture(cam, mount)
                solve_result = _do_solve(capture_id)
            except Exception as exc:  # HTTPException (Kamera getrennt o. ä.) oder alles andere
                with self._lock:
                    self.last_error = f"Aufnahme/Solve fehlgeschlagen: {exc}"
                logger.warning("Serienaufnahme: %s", self.last_error)
                time.sleep(self.ERROR_BACKOFF_S)
                continue

            if not solve_result.success:
                with self._lock:
                    self.iteration += 1
                    self.last_error = f"Solve fehlgeschlagen: {solve_result.message}"
                logger.info("Serienaufnahme Runde %d: Solve fehlgeschlagen (%s).", self.iteration, solve_result.message)
                continue

            residual_arcsec = _angular_separation_arcsec(
                self.real_ra_hours, self.real_dec_deg, solve_result.ra_hours, solve_result.dec_deg
            )
            dra_deg = 0.0
            ddec_deg = 0.0
            if residual_arcsec > self.tolerance_arcsec:
                dra_deg = _wrapped_ra_delta_hours(self.real_ra_hours, solve_result.ra_hours) * 15.0
                ddec_deg = self.real_dec_deg - solve_result.dec_deg
                _, _, ra_new, dec_new = mount.move_relative(dra_deg, ddec_deg)
                _wait_for_settle(mount, target_ra_hours=ra_new, target_dec_deg=dec_new)

            step = CenteringStepInfo(
                iteration=self.iteration + 1, capture_id=capture_id,
                solved_ra_hours=solve_result.ra_hours, solved_dec_deg=solve_result.dec_deg,
                residual_arcsec=residual_arcsec, applied_dra_deg=dra_deg, applied_ddec_deg=ddec_deg,
            )
            with self._lock:
                self.iteration += 1
                self.last_residual_arcsec = residual_arcsec
                self.last_error = None
                self.steps.append(step)
                if len(self.steps) > self.MAX_HISTORY:
                    self.steps = self.steps[-self.MAX_HISTORY:]
            logger.info("Serienaufnahme Runde %d: Restfehler %.1f\"", self.iteration, residual_arcsec)


_series_runner = _SeriesRunner()


@router.post("/series/start", response_model=SeriesStatus)
def series_start(
    body: SeriesStartRequest,
    mount: Exos2Mount = Depends(get_mount),
    cam: AsiCamera = Depends(get_camera),
):
    if not mount.is_connected:
        raise HTTPException(status_code=409, detail="Montierung nicht verbunden")
    if not cam.is_connected:
        raise HTTPException(status_code=409, detail="Kamera nicht verbunden")

    ra_hours, dec_deg = _resolve_target_radec(body.name, body.ra_hours, body.dec_deg)

    try:
        _series_runner.start(body.name, ra_hours, dec_deg, body.tolerance_arcsec, mount, cam)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    logger.info("Serienaufnahme gestartet: %s (RA %.4fh / DEC %.3f°)", body.name or "(direkte Koordinaten)", ra_hours, dec_deg)
    return _series_runner.status()


@router.post("/series/stop", response_model=SeriesStatus)
def series_stop():
    _series_runner.stop()
    return _series_runner.status()


@router.get("/series/status", response_model=SeriesStatus)
def series_status():
    return _series_runner.status()
