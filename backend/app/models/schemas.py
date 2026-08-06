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
