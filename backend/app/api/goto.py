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
den realen Restfehler (Soll- vs. Ist-Himmelsposition) als Teleskop-RA/DEC-
Delta anfahren (`mount.move_relative`). Wiederholt das bis zur Toleranz oder
max_iterations, weil ein einzelner Korrekturschritt bei mechanischem
Schrittverlust selbst wieder ungenau sein kann.

WICHTIG (Bugfix 2026-08-09, mehrere Feldtests an M13): ursprünglich wurde
das reale RA/DEC-Delta (Ziel minus Solve-Ergebnis, beide im ECHTEN
Himmelskoordinatensystem) direkt 1:1 als Teleskop-RA/DEC-Delta an
`mount.move_relative()` übergeben, mit der Begründung "für kleine
Restwinkel ist die Näherung Delta-in-echten-Koordinaten == Delta-in-
Teleskop-Koordinaten gut genug". Das stimmt nur, wenn die Restwinkel
tatsächlich klein sind UND/ODER die Achsfehlstellung zwischen beiden
Systemen klein ist - bei einer noch groben Kalibrierung (im Feldtest: ~1.6°
Polfehler) sind die nötigen Korrekturen selbst schon >1°, in der
Größenordnung der Achsfehlstellung. Die Näherung bricht dann nicht nur
ungenau, sondern systematisch falsch zusammen: die Montierung fuhr
reproduzierbar zu derselben falschen Position, unabhängig vom Startpunkt
(auch nach manueller Zentrierung von Hand) - ein starkes Indiz dafür, dass
die Korrektur in die falsche Richtung/Größe gerechnet wurde, nicht dass ein
Hardware-/Timing-Problem vorlag (das wurde in derselben Nacht mehrfach
fälschlich vermutet und wieder verworfen, siehe BACKLOG.md).

Fix: beide Punkte (Ziel-RA/DEC und Solve-Ergebnis-RA/DEC) werden zuerst
JEWEILS per `CalibrationModel.real_to_scope()` ins Teleskop-System
umgerechnet, und ERST DORT wird die Differenz gebildet (`_scope_frame_
correction()`). Das berücksichtigt die Drehung zwischen beiden Systemen
korrekt, egal wie groß der Restfehler ist - für kleine Restwinkel praktisch
identisch zur alten (jetzt entfernten) naiven Rechnung, für große macht es
den entscheidenden Unterschied. `/center` braucht dafür (anders als vorher)
ein vorhandenes Kalibriermodell, genau wie `/target`.

WICHTIG (Bug 1/2/3 nachgezogen, 2026-08-09): dieser Branch hatte die
`_wait_for_settle()`-Verbesserungen nie bekommen, die andernorts schon
länger bekannt waren (siehe Docstring dort) - `goto_target()` lief bis eben
komplett fire-and-forget durch, `_wait_for_settle()` selbst hatte weder
Ziel-Nähe- noch Bewegungserkennung. Bei den Restfehlern dieser Nacht (>1°)
kann eine einzelne Korrekturbewegung locker über den alten 20s-Timeout
brauchen - das dürfte einen Teil der Nicht-Konvergenz-Symptome erklären,
unabhängig vom Delta-Rechenfehler oben. Beide Fixes (Korrekturrechnung UND
Warten-auf-Einschwingen) sind jetzt zusammen drin.

HANDBOX-FIRMWARE K4b (`mount.handbox_sync`, wird beim Verbinden erkannt): Die
Handbox bestimmt die Aufstellung selbst aus den Syncs. RoboScope rechnet dann nur
J2000 auf das Datum von heute um; das Kalibriermodell wird weder gebraucht noch
angewandt (sonst würde doppelt korrigiert). /center meldet jedes gelöste Bild als
Sync und fährt dasselbe Ziel erneut an. Das Ende des GoTo kommt aus der
Statusabfrage statt aus `_wait_for_settle()`.

Nachführung/periodische Korrektur während des Trackens (BACKLOG.md Phase 5,
weitere Punkte) sind noch nicht implementiert.
"""

from __future__ import annotations

import json
import logging
import time

from astropy.coordinates import SkyCoord
from astropy import units as u
from fastapi import APIRouter, Depends, HTTPException

from backend.app.api.calibration import _model_path
from backend.app.api.camera import _do_capture, _do_solve, get_camera
from backend.app.api.guard import no_series
from backend.app.api.mount import get_mount
from backend.app.astro.catalog import resolve_target
from backend.app.astro.coordinates import j2000_to_date
from backend.app.astro.site import location_from_config, now_utc
from backend.app.calibration.roboscope import CalibrationModel
from backend.app.config import get_config
from backend.app.drivers.camera_asi import AsiCamera
from backend.app.drivers.mount_exos2 import Exos2Mount, HandboxError
from backend.app.limits import LimitError
from backend.app.models.schemas import (
    CenteringStepInfo,
    GotoCenterRequest,
    GotoCenterResult,
    GotoTargetRequest,
    GotoTargetResult,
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


def _scope_frame_correction(
    model: CalibrationModel,
    location,
    time,
    target_real_ra_hours: float,
    target_real_dec_deg: float,
    solved_real_ra_hours: float,
    solved_real_dec_deg: float,
) -> tuple[float, float]:
    """Korrektur-Delta für `mount.move_relative()` - siehe Moduldoc (Bugfix
    2026-08-09) für den Hintergrund. NICHT die naive Differenz der realen
    RA/DEC (Ziel minus Solve-Ergebnis) direkt verwenden - das ignoriert die
    Achsfehlstellung zwischen Teleskop- und realem Koordinatensystem und
    führt bei größeren Restfehlern reproduzierbar in die falsche Richtung.
    Stattdessen: Ziel UND Solve-Ergebnis werden je für sich per
    `CalibrationModel.real_to_scope()` ins Teleskop-System umgerechnet, und
    ERST DORT wird die Differenz gebildet - das berücksichtigt die Drehung
    korrekt, unabhängig von der Größe des Restfehlers. RA-Delta über den
    24h-Ring kürzest umgerechnet (wie beim alten Code), DEC-Delta direkt."""
    scope_target_ra, scope_target_dec = model.real_to_scope(
        target_real_ra_hours, target_real_dec_deg, location, time
    )
    scope_solved_ra, scope_solved_dec = model.real_to_scope(
        solved_real_ra_hours, solved_real_dec_deg, location, time
    )
    dra_deg = _wrapped_ra_delta_hours(scope_target_ra, scope_solved_ra) * 15.0
    ddec_deg = scope_target_dec - scope_solved_dec
    return dra_deg, ddec_deg


def _wait_for_settle(
    mount: Exos2Mount,
    start_ra_hours: float | None = None,
    start_dec_deg: float | None = None,
    target_ra_hours: float | None = None,
    target_dec_deg: float | None = None,
    timeout_s: float = 90.0,
    poll_interval_s: float = 1.0,
    stable_reads_required: int = 2,
    target_tolerance_arcsec: float = 1800.0,
    motion_detect_arcsec: float = 45.0,
) -> None:
    """Wartet, bis die Montierung eine Korrekturbewegung/ein GoTo tatsächlich
    physisch abgeschlossen hat (oder bis zum Timeout) - bevor wir ein neues
    Bild aufnehmen. Ohne das würde ein Solve mitten in der Bewegung ausgelöst
    (Bewegungsunschärfe -> Solve schlägt fehl oder liefert Unsinn), analog
    zum DATE-OBS-Timing-Bug bei der Kalibrierung.

    WICHTIG (Bug 1, gefunden 2026-08-08, Taghimmel-Testlauf): "eingeschwungen"
    NUR daran festzumachen, dass zwei aufeinanderfolgende gemeldete
    Positionen exakt gleich sind, reicht nicht - die Montierung sendet ihre
    Position laut Protokoll nur ca. 1x/s von sich aus (siehe mount_exos2.py-
    Moduldoc). Kommt zwischen dem Absetzen des GoTo-Kommandos (Fire-and-
    Forget) und der ersten Positionsmeldung, die die neue Bewegung
    widerspiegelt, eine spürbare Verzögerung, lesen die ersten ein oder zwei
    Abfragen hier noch den alten, unveränderten Positions-Cache - das sieht
    fälschlich schon "stabil" aus, obwohl das Teleskop gerade erst losfährt
    ("Shoot-and-forget": Aufnahme startet, bevor überhaupt eine Bewegung
    stattgefunden hat). Genau das erklärt vermutlich einen Teil der
    Feldtest-Symptome vom 2026-08-08/09 (Restfehler blieb praktisch
    konstant über mehrere Iterationen) - diese Funktion wurde auf DIESEM
    Branch (BASE, aus einem älteren Checkout) bis dahin nie um diesen Fix
    ergänzt, obwohl er andernorts schon länger bekannt war.

    WICHTIG (Bug 2): ein reiner Ziel-Nähe-Check (target_tolerance_arcsec,
    bewusst großzügig gewählt, um bei normalem Backlash/Schrittverlust nicht
    ständig in Timeout zu laufen) ist bei KLEINEN Korrekturbewegungen
    wirkungslos - die ALTE Position kann schon vor jeder Bewegung innerhalb
    dieser Toleranz liegen. Fix, skalenunabhängig: mit einer angegebenen
    Startposition (start_ra_hours/start_dec_deg, unmittelbar VOR der
    Bewegung) wird zusätzlich verlangt, dass sich die gemeldete Position um
    mehr als motion_detect_arcsec von dieser Startposition entfernt hat,
    BEVOR Stabilität überhaupt gezählt wird. Ohne Start-/Zielposition (z. B.
    unbekannt) fällt die Funktion auf die reine Stabilitätsprüfung zurück.

    WICHTIG (Bug 3, gefunden 2026-08-09, Feldtest): bei größeren Restfehlern
    (>1°, wie bei einer noch groben Kalibrierung) kann eine einzelne
    Korrekturbewegung deutlich länger als der ursprüngliche 20s-Timeout
    brauchen - Default deshalb großzügig auf 90s angehoben.

    Best-effort: kein Fehler bei Timeout, nur eine Log-Warnung - lieber mit
    einem eventuell noch leicht unscharfen oder nicht ganz erreichten Bild
    weitermachen (der nächste Solve schlägt dann halt fehl oder das nächste
    Feinzentrieren korrigiert nach) als den ganzen Zentrier-Vorgang daran
    scheitern zu lassen."""
    has_target = target_ra_hours is not None and target_dec_deg is not None
    has_start = start_ra_hours is not None and start_dec_deg is not None
    motion_confirmed = not has_start  # ohne bekannte Startposition: alte Logik (keine Bewegungsprüfung möglich)

    last: tuple[float, float] | None = None
    stable_count = 0
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        time.sleep(poll_interval_s)
        ra, dec = mount.get_position()
        if ra is None or dec is None:
            continue

        if not motion_confirmed:
            if _angular_separation_arcsec(start_ra_hours, start_dec_deg, ra, dec) > motion_detect_arcsec:
                motion_confirmed = True
            else:
                last = (ra, dec)
                continue  # noch keine Bewegung bestätigt - Stabilität zählt hier nicht

        if has_target and _angular_separation_arcsec(target_ra_hours, target_dec_deg, ra, dec) <= target_tolerance_arcsec:
            return

        if last is not None and abs(ra - last[0]) < 0.001 and abs(dec - last[1]) < 0.001:
            stable_count += 1
            if stable_count >= stable_reads_required:
                return
        else:
            stable_count = 0
        last = (ra, dec)
    logger.warning(
        "Montierung nach Korrekturbewegung nicht als eingeschwungen erkannt (Timeout %.0fs) - fahre trotzdem fort.",
        timeout_s,
    )


_STOPPED = "Abgebrochen: Stop oder Parken während des Feinzentrierens."

# Nach dem Ende des GoTo kurz warten, bis das Rohr ausgeschwungen ist.
_HANDBOX_SETTLE_S = 2.0


def _handbox_goto(mount: Exos2Mount, ra_hours: float, dec_deg: float) -> tuple[float, float]:
    """GoTo auf J2000-Koordinaten mit Handbox-Firmware K4b, wartet auf das
    Ende. Liefert die gesendeten Koordinaten (Datum von heute)."""
    ra_now, dec_now = j2000_to_date(ra_hours, dec_deg, now_utc())
    try:
        mount.goto_and_wait(ra_now, dec_now)
    except (HandboxError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=f"GoTo fehlgeschlagen: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"GoTo fehlgeschlagen: {exc}") from exc
    time.sleep(_HANDBOX_SETTLE_S)
    return ra_now, dec_now


def _handbox_center(
    body: GotoCenterRequest, mount: Exos2Mount, cam: AsiCamera, ra_hours: float, dec_deg: float
) -> GotoCenterResult:
    """Feinzentrieren mit Handbox-Firmware K4b: Bild, Lösung, Sync, GoTo."""
    steps: list[CenteringStepInfo] = []
    stops = mount.stop_count

    def result(converged: bool, message: str) -> GotoCenterResult:
        logger.info("Feinzentrieren (Handbox): %s", message)
        return GotoCenterResult(
            target_name=body.name, real_ra_hours=ra_hours, real_dec_deg=dec_deg, converged=converged,
            final_residual_arcsec=steps[-1].residual_arcsec if steps else None, steps=steps, message=message,
        )

    def failed(message: str) -> GotoCenterResult:
        if not steps:
            raise HTTPException(status_code=422, detail=message)
        return result(False, message)

    for iteration in range(1, body.max_iterations + 1):
        capture_id = _do_capture(cam, mount)
        solved = _do_solve(capture_id)
        if not solved.success:
            return failed(f"Solve fehlgeschlagen bei Iteration {iteration}: {solved.message}")

        residual = _angular_separation_arcsec(ra_hours, dec_deg, solved.ra_hours, solved.dec_deg)
        step = CenteringStepInfo(
            iteration=iteration, capture_id=capture_id, solved_ra_hours=solved.ra_hours, solved_dec_deg=solved.dec_deg,
            residual_arcsec=residual, applied_dra_deg=0.0, applied_ddec_deg=0.0,
        )
        steps.append(step)
        try:
            step.sync_accepted = mount.sync_checked(*j2000_to_date(solved.ra_hours, solved.dec_deg, now_utc()))
        except (HandboxError, ValueError) as exc:
            if residual > body.tolerance_arcsec:
                return result(False, f"Sync bei Iteration {iteration} nicht möglich: {exc}")
            logger.warning("Ziel ist zentriert, aber Sync nicht möglich: %s", exc)

        if residual <= body.tolerance_arcsec:
            return result(True, f"Konvergiert nach {iteration} Iteration(en).")
        if iteration == body.max_iterations:
            break
        if not step.sync_accepted:
            # Widerspruch zu den früheren Messpunkten. Dasselbe Ziel anzufahren
            # bewegt nichts; meldet das nächste Bild denselben Ort, beginnt die
            # Handbox mit ihm neu (z. B. nach verrutschter Achse).
            continue
        if mount.stop_count != stops:
            return result(False, _STOPPED)
        step.applied_dra_deg = _wrapped_ra_delta_hours(ra_hours, solved.ra_hours) * 15.0
        step.applied_ddec_deg = dec_deg - solved.dec_deg
        try:
            _handbox_goto(mount, ra_hours, dec_deg)
        except HTTPException as exc:
            return result(False, str(exc.detail))

    return result(False, f"Nicht konvergiert nach {body.max_iterations} Iteration(en) (Toleranz {body.tolerance_arcsec}\").")


@router.post("/target", response_model=GotoTargetResult, dependencies=[Depends(no_series)])
def goto_target(body: GotoTargetRequest, mount: Exos2Mount = Depends(get_mount)):
    if not mount.is_connected:
        raise HTTPException(status_code=409, detail="Montierung nicht verbunden")

    ra_hours, dec_deg = _resolve_target_radec(body.name, body.ra_hours, body.dec_deg)

    if mount.handbox_sync:
        ra_now, dec_now = _handbox_goto(mount, ra_hours, dec_deg)
        return GotoTargetResult(
            target_name=body.name, real_ra_hours=ra_hours, real_dec_deg=dec_deg,
            scope_ra_hours=ra_now, scope_dec_deg=dec_now, handbox_sync=True,
        )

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

    start_ra, start_dec = mount.get_position()

    try:
        mount.slew_to(scope_ra, scope_dec)
    except LimitError as exc:
        raise HTTPException(status_code=422, detail=f"GoTo abgelehnt: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"GoTo fehlgeschlagen: {exc}") from exc

    # Best-effort auf das tatsächliche Einschwingen warten, bevor die
    # Antwort zurückkommt (siehe _wait_for_settle-Docstring, Bug 1) - vorher
    # lief das GoTo hier komplett fire-and-forget durch, und ein direkt
    # anschließendes Feinzentrieren konnte seine erste Aufnahme mitten in
    # der Bewegung starten.
    _wait_for_settle(
        mount, start_ra_hours=start_ra, start_dec_deg=start_dec, target_ra_hours=scope_ra, target_dec_deg=scope_dec
    )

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


@router.post("/center", response_model=GotoCenterResult, dependencies=[Depends(no_series)])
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
    if mount.handbox_sync:
        return _handbox_center(body, mount, cam, ra_hours, dec_deg)

    # Für die Umrechnung des Korrektur-Deltas ins Teleskop-System (siehe
    # Moduldoc, Bugfix 2026-08-09) - anders als vorher braucht /center damit
    # jetzt ein vorhandenes Kalibriermodell, genau wie /target.
    model = _load_calibration()
    location = location_from_config(get_config().site)

    steps: list[CenteringStepInfo] = []
    stops = getattr(mount, "stop_count", 0)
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

        # Korrektur-Delta ins Teleskop-System umrechnen (siehe Moduldoc,
        # Bugfix 2026-08-09 - NICHT mehr die naive reale Differenz direkt
        # verwenden).
        dra_deg, ddec_deg = _scope_frame_correction(
            model, location, now_utc(), ra_hours, dec_deg, solve_result.ra_hours, solve_result.dec_deg
        )

        steps.append(
            CenteringStepInfo(
                iteration=iteration, capture_id=capture_id,
                solved_ra_hours=solve_result.ra_hours, solved_dec_deg=solve_result.dec_deg,
                residual_arcsec=residual_arcsec, applied_dra_deg=dra_deg, applied_ddec_deg=ddec_deg,
            )
        )

        message = _STOPPED if getattr(mount, "stop_count", 0) != stops else ""
        ra_old = dec_old = ra_new = dec_new = None
        if not message:
            try:
                ra_old, dec_old, ra_new, dec_new = mount.move_relative(dra_deg, ddec_deg)
            except LimitError as exc:
                message = f"Korrektur bei Iteration {iteration} abgelehnt: {exc}"
        if ra_new is None:
            message = message or f"Korrekturbewegung bei Iteration {iteration} fehlgeschlagen (ungültige Zielposition oder Montierungsposition unbekannt)."
            logger.warning(message)
            return GotoCenterResult(
                target_name=body.name, real_ra_hours=ra_hours, real_dec_deg=dec_deg,
                converged=False, final_residual_arcsec=residual_arcsec, steps=steps, message=message,
            )

        _wait_for_settle(
            mount, start_ra_hours=ra_old, start_dec_deg=dec_old, target_ra_hours=ra_new, target_dec_deg=dec_new
        )

    logger.info(
        "Feinzentrieren nach %d Iterationen nicht konvergiert, letzter Restfehler %.1f\"",
        body.max_iterations, steps[-1].residual_arcsec,
    )
    return GotoCenterResult(
        target_name=body.name, real_ra_hours=ra_hours, real_dec_deg=dec_deg,
        converged=False, final_residual_arcsec=steps[-1].residual_arcsec, steps=steps,
        message=f"Nicht konvergiert nach {body.max_iterations} Iteration(en) (Toleranz {body.tolerance_arcsec}\").",
    )
