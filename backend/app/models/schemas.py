"""Pydantic-Schemas für die API (Request-/Response-Modelle)."""

from __future__ import annotations

from pydantic import BaseModel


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
