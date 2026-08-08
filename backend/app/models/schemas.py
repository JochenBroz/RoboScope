"""Pydantic-Schemas für die API (Request-/Response-Modelle)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class CameraStatus(BaseModel):
    connected: bool
    gain: int
    exposure_s: float


class CameraSettingsRequest(BaseModel):
    gain: int | None = None
    exposure_s: float | None = None


class CaptureBatchRequest(BaseModel):
    """Body für POST /api/camera/capture-batch - mehrere Aufnahmen desselben
    Frame-Typs hintereinander, für Dark-/Flat-Serien (siehe api/camera.py-
    Moduldoc). frame_type=LIGHT funktioniert auch, ist aber normalerweise
    unnötig - dafür reicht POST /capture (count implizit 1)."""

    frame_type: Literal["LIGHT", "DARK", "FLAT"] = "LIGHT"
    count: int = Field(default=1, ge=1, le=100)


class CaptureInfo(BaseModel):
    id: str
    gain: int
    exposure_s: float
    timestamp: str
    width: int
    height: int
    # LIGHT (Aufnahme eines echten Himmelsziels, der Normalfall und einzige
    # Typ vor dieser Erweiterung), DARK (Objektivdeckel drauf, gleiche
    # Belichtung/Gain wie die zu kalibrierenden Lights) oder FLAT (gegen eine
    # gleichmäßig beleuchtete Fläche, meist bei Tageslicht) - siehe
    # api/camera.py-Moduldoc. Aus dem FITS-Header IMAGETYP gelesen, fehlt er
    # (ältere Aufnahmen), wird LIGHT angenommen.
    frame_type: str = "LIGHT"
    # Teleskop-RA/DEC (Mount-Rohwert, noch NICHT die reale Himmelsposition -
    # siehe docs/roboscope_algorithm.md), zum Aufnahmezeitpunkt von der
    # Montierung gemeldet, falls sie beim Capture verbunden war. None, wenn
    # die Montierung zum Zeitpunkt der Aufnahme nicht verbunden war, ihre
    # Position gerade nicht bekannt war, oder es sich um eine Dark-/Flat-
    # Aufnahme handelt (dort bewusst nie eingebettet, siehe api/camera.py).
    scope_ra_hours: float | None = None
    scope_dec_deg: float | None = None
    # Reale Himmelsposition (J2000) aus einem erfolgreichen Plate-Solve
    # (siehe astap.py: der WCS-Header wird bei Erfolg ins Original
    # übernommen). None, solange die Aufnahme noch nicht (erfolgreich)
    # gelöst wurde.
    solved_ra_hours: float | None = None
    solved_dec_deg: float | None = None
    # Aus dem FITS-Header SESSION gelesen (siehe backend/app/session.py) -
    # None, wenn zum Aufnahmezeitpunkt keine Session aktiv war (u. a. alle
    # Aufnahmen von vor Einführung dieses Features).
    session_id: str | None = None


class PlateSolveResult(BaseModel):
    success: bool
    ra_hours: float | None = None
    dec_deg: float | None = None
    rotation_deg: float | None = None
    pixel_scale_arcsec: float | None = None
    message: str = ""


class CalibrationSampleInfo(BaseModel):
    """Eine Aufnahme, die als RoboScope-Kalibrierpunkt taugt (Teleskop-RA/DEC
    UND eine erfolgreiche Plate-Solve-Lösung sind vorhanden)."""

    capture_id: str
    timestamp: str
    exposure_s: float
    scope_ra_hours: float
    scope_dec_deg: float
    solved_ra_hours: float
    solved_dec_deg: float


class SessionInfo(BaseModel):
    """Aktuelle Beobachtungs-Session (siehe backend/app/session.py und
    api/calibration.py: POST /session/new, GET /session)."""

    session_id: str
    started_at_utc: str
    # Wie viele aktuell vorhandene Aufnahmen als Kalibrierpunkt für DIESE
    # Session taugen (Teleskop-RA/DEC + Solve-Lösung + passende SESSION-ID) -
    # direkt nach POST /session/new immer 0, da noch keine Aufnahme mit der
    # neuen ID existiert.
    usable_samples: int


class CalibrationResult(BaseModel):
    rotation_matrix: list[list[float]]
    n_samples: int
    rms_error_deg: float
    pole_error_alt_deg: float
    pole_error_az_deg: float
    ra_offset_hours: float
    site_latitude_deg: float
    site_longitude_deg: float
    fitted_at_utc: str
    sample_capture_ids: list[str] = []
    sample_residuals_arcsec: list[float] = []


class AutoCalibrationPointResult(BaseModel):
    """Ergebnis eines einzelnen angefahrenen Punkts im automatischen
    Kalibrier-Workflow (siehe api/calibration.py: POST /auto-run)."""

    label: str
    target_alt_deg: float
    target_az_deg: float
    # Teleskop-RA/DEC, die für den GoTo tatsächlich berechnet/angefahren
    # wurde (Alt/Az -> reale RA/DEC -> per aktuellem/angenommenem
    # Kalibriermodell -> Teleskop-RA/DEC).
    scope_ra_hours: float
    scope_dec_deg: float
    capture_id: str | None = None
    solved: bool = False
    message: str = ""


class AutoCalibrationRunResult(BaseModel):
    points: list[AutoCalibrationPointResult] = []
    n_solved: int = 0
    # Neu berechnetes Kalibriermodell, falls genug Punkte (aus diesem Lauf
    # UND ggf. bereits vorhandenen tauglichen Aufnahmen) erfolgreich gelöst
    # wurden - None, wenn dafür nicht genug Punkte zusammenkamen.
    fit: CalibrationResult | None = None
    message: str = ""


class MountStatus(BaseModel):
    connected: bool
    ra_hours: float | None = None
    dec_deg: float | None = None
    site_longitude_deg: float | None = None
    site_latitude_deg: float | None = None


class MountGotoRequest(BaseModel):
    ra_hours: float
    dec_deg: float


class MountMoveRequest(BaseModel):
    dra_deg: float
    ddec_deg: float


class GotoTargetRequest(BaseModel):
    # Entweder Katalogname (z. B. "Deneb", "M31" - Online-Namensauflösung via
    # astro/catalog.py, braucht Internet) ODER direkte reale RA/DEC (J2000),
    # nicht beides/keins.
    name: str | None = None
    ra_hours: float | None = None
    dec_deg: float | None = None

    @model_validator(mode="after")
    def _exactly_one_target_spec(self) -> "GotoTargetRequest":
        has_name = bool(self.name and self.name.strip())
        has_coords = self.ra_hours is not None and self.dec_deg is not None
        if has_name == has_coords:  # beide oder keins gesetzt
            raise ValueError("Entweder 'name' ODER 'ra_hours' + 'dec_deg' angeben (nicht beides, nicht keins).")
        return self


class GotoTargetResult(BaseModel):
    target_name: str | None = None
    real_ra_hours: float
    real_dec_deg: float
    # Was der Montierung tatsächlich als Ziel geschickt wurde (nach
    # Anwendung des inversen Kalibriermodells, siehe calibration/roboscope.py).
    scope_ra_hours: float
    scope_dec_deg: float
    calibration_fitted_at_utc: str
    calibration_rms_arcsec: float


class GotoCenterRequest(BaseModel):
    """Wie GotoTargetRequest, aber für POST /api/goto/center (Feinzentrieren,
    siehe api/goto.py-Moduldoc): iteratives Solve-und-Nachjustieren, das den
    Restfehler nach einem (groben) GoTo direkt per Delta-RA/DEC ausgleicht -
    unabhängig vom Kalibriermodell, rein empirisch aus dem Plate-Solve-
    Ergebnis."""

    name: str | None = None
    ra_hours: float | None = None
    dec_deg: float | None = None
    max_iterations: int = 3
    tolerance_arcsec: float = 90.0

    @model_validator(mode="after")
    def _exactly_one_target_spec(self) -> "GotoCenterRequest":
        has_name = bool(self.name and self.name.strip())
        has_coords = self.ra_hours is not None and self.dec_deg is not None
        if has_name == has_coords:
            raise ValueError("Entweder 'name' ODER 'ra_hours' + 'dec_deg' angeben (nicht beides, nicht keins).")
        return self


class CenteringStepInfo(BaseModel):
    iteration: int
    capture_id: str
    solved_ra_hours: float
    solved_dec_deg: float
    residual_arcsec: float
    applied_dra_deg: float
    applied_ddec_deg: float


class GotoCenterStepRequest(BaseModel):
    """Wie GotoCenterRequest, aber für POST /api/goto/center-step: EIN
    Feinzentrier-Schritt pro Aufruf (Aufnahme -> Solve -> ggf. Korrektur
    senden -> sofort antworten), kein max_iterations/internes Warten - siehe
    api/goto.py-Moduldoc (Bug 3, 2026-08-09) für den Hintergrund. Der
    Aufrufer (Web-Interface) löst den nächsten Schritt erst aus, nachdem
    visuell bestätigt wurde, dass die Montierung stillsteht."""

    name: str | None = None
    ra_hours: float | None = None
    dec_deg: float | None = None
    tolerance_arcsec: float = 90.0

    @model_validator(mode="after")
    def _exactly_one_target_spec(self) -> "GotoCenterStepRequest":
        has_name = bool(self.name and self.name.strip())
        has_coords = self.ra_hours is not None and self.dec_deg is not None
        if has_name == has_coords:
            raise ValueError("Entweder 'name' ODER 'ra_hours' + 'dec_deg' angeben (nicht beides, nicht keins).")
        return self


class GotoCenterStepResult(BaseModel):
    target_name: str | None = None
    real_ra_hours: float
    real_dec_deg: float
    converged: bool
    residual_arcsec: float
    capture_id: str
    solved_ra_hours: float
    solved_dec_deg: float
    # Ungleich 0, falls eine Korrektur gesendet wurde (converged=False und
    # die Zielposition gültig war) - 0/0, wenn bereits konvergiert oder die
    # Korrekturbewegung fehlgeschlagen ist (siehe message).
    applied_dra_deg: float = 0.0
    applied_ddec_deg: float = 0.0
    message: str = ""


class GotoCenterResult(BaseModel):
    target_name: str | None = None
    real_ra_hours: float
    real_dec_deg: float
    converged: bool
    final_residual_arcsec: float | None = None
    steps: list[CenteringStepInfo] = []
    message: str = ""


class SeriesStartRequest(BaseModel):
    """Startet die Serienaufnahme (siehe api/goto.py: unbegrenzte Wiederholung
    von Aufnahme -> Solve -> Delta-Nudge gegen ein festes Ziel, bis gestoppt -
    wie Feinzentrieren, aber ohne max_iterations/Abbruch bei erreichter
    Toleranz). Wie bei GotoCenterRequest entweder Katalogname ODER RA/DEC."""

    name: str | None = None
    ra_hours: float | None = None
    dec_deg: float | None = None
    # Ab welcher Restabweichung noch nachjustiert wird - unterhalb bleibt die
    # Montierung stehen, es wird aber trotzdem weiter aufgenommen/gelöst
    # (damit spätere Drift wieder erkannt wird).
    tolerance_arcsec: float = 90.0

    @model_validator(mode="after")
    def _exactly_one_target_spec(self) -> "SeriesStartRequest":
        has_name = bool(self.name and self.name.strip())
        has_coords = self.ra_hours is not None and self.dec_deg is not None
        if has_name == has_coords:
            raise ValueError("Entweder 'name' ODER 'ra_hours' + 'dec_deg' angeben (nicht beides, nicht keins).")
        return self


class SeriesStatus(BaseModel):
    running: bool
    target_name: str | None = None
    real_ra_hours: float | None = None
    real_dec_deg: float | None = None
    tolerance_arcsec: float | None = None
    started_at_utc: str | None = None
    iteration: int = 0
    last_residual_arcsec: float | None = None
    last_error: str | None = None
    # Nur die letzten paar Schritte (siehe _SeriesRunner.MAX_HISTORY) - eine
    # unbegrenzt laufende Serie soll nicht unbegrenzt Speicher/Antwortgröße
    # anhäufen.
    steps: list[CenteringStepInfo] = []
