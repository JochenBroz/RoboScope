"""Pydantic-Schemas für die API (Request-/Response-Modelle)."""

from __future__ import annotations

from pydantic import AwareDatetime, BaseModel, model_validator


class CameraStatus(BaseModel):
    connected: bool
    gain: int
    exposure_s: float


class CameraSettingsRequest(BaseModel):
    gain: int | None = None
    exposure_s: float | None = None


class CaptureInfo(BaseModel):
    id: str
    gain: int
    exposure_s: float
    timestamp: str
    width: int
    height: int
    # Teleskop-RA/DEC (Mount-Rohwert, noch NICHT die reale Himmelsposition -
    # siehe docs/roboscope_algorithm.md), zum Aufnahmezeitpunkt von der
    # Montierung gemeldet, falls sie beim Capture verbunden war. None, wenn
    # die Montierung zum Zeitpunkt der Aufnahme nicht verbunden war oder
    # ihre Position gerade nicht bekannt war.
    scope_ra_hours: float | None = None
    scope_dec_deg: float | None = None
    # Reale Himmelsposition (J2000) aus einem erfolgreichen Plate-Solve
    # (siehe astap.py: der WCS-Header wird bei Erfolg ins Original
    # übernommen). None, solange die Aufnahme noch nicht (erfolgreich)
    # gelöst wurde.
    solved_ra_hours: float | None = None
    solved_dec_deg: float | None = None
    # True: Position stammt von einer Handbox, die ihre Aufstellung selbst
    # korrigiert (Firmware K4b) - taugt nicht als RoboScope-Kalibrierpunkt.
    handbox_sync: bool = False


class PlateSolveResult(BaseModel):
    success: bool
    ra_hours: float | None = None
    dec_deg: float | None = None
    rotation_deg: float | None = None
    pixel_scale_arcsec: float | None = None
    message: str = ""
    # Nur mit Handbox-Firmware K4b: wurde die Lösung als Sync übernommen?
    # None = nicht gesendet (Grund in sync_message).
    sync_accepted: bool | None = None
    sync_message: str = ""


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


class MountStatus(BaseModel):
    connected: bool
    ra_hours: float | None = None
    dec_deg: float | None = None
    site_longitude_deg: float | None = None
    site_latitude_deg: float | None = None
    # Handbox-Firmware K4b erkannt: Die Handbox korrigiert die Aufstellung selbst.
    handbox_sync: bool = False
    # Uhr der Handbox, gemessen an der Sternzeit: off, ok, wrong, unknown, confirmed
    clock_state: str = "off"
    clock_text: str = ""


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
    # Anwendung des inversen Kalibriermodells, siehe calibration/roboscope.py;
    # mit Handbox-Firmware K4b: Himmelskoordinaten für das Datum von heute).
    scope_ra_hours: float
    scope_dec_deg: float
    # None mit Handbox-Firmware K4b (Kalibriermodell unbenutzt).
    calibration_fitted_at_utc: str | None = None
    calibration_rms_arcsec: float | None = None
    handbox_sync: bool = False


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
    sync_accepted: bool | None = None  # nur mit Handbox-Firmware K4b


class GotoCenterResult(BaseModel):
    target_name: str | None = None
    real_ra_hours: float
    real_dec_deg: float
    converged: bool
    final_residual_arcsec: float | None = None
    steps: list[CenteringStepInfo] = []
    message: str = ""


class PlaceRequest(BaseModel):
    place: str


class DaytimeRequest(BaseModel):
    cap_is_on: bool


class LimitsStatus(BaseModel):
    places: dict[str, str]  # Kennung -> Bezeichnung; leer: keine Plätze eingerichtet
    place: str | None = None
    sun_altitude_deg: float
    sun_up: bool
    sun_separation_deg: float
    daytime_released_until: str | None = None


class TargetCheckRequest(GotoTargetRequest):
    at: AwareDatetime | None = None  # Prüfung für diesen Zeitpunkt statt für jetzt


class TargetCheck(BaseModel):
    """Prüfung eines Ziels gegen die Grenzen, ohne Bewegung"""

    target_name: str | None = None
    ra_hours: float  # J2000
    dec_deg: float
    altitude_deg: float
    azimuth_deg: float
    allowed: bool
    reason: str = ""
    required_altitude_deg: float | None = None
    meridian_minutes: float | None = None  # bis zum Meridian; None, wenn das Ziel schon westlich steht
    free_minutes: float | None = None  # bis das Ziel hinter dem Horizont des Platzes verschwindet
