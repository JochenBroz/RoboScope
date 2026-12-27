"""Aufnahmereihe und Lichtkurve, siehe backend/app/series.py"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, Field, model_validator

from backend.app.api.camera import get_camera
from backend.app.api.mount import get_mount
from backend.app.astro.catalog import resolve_target
from backend.app.astro.transits import find_target, load_exoclock
from backend.app.drivers.camera_asi import AsiCamera
from backend.app.drivers.mount_exos2 import Exos2Mount
from backend.app.limits import LimitError
from backend.app.series import Plan, Series, SeriesError, get_series

router = APIRouter()


class SeriesRequest(BaseModel):
    kind: str = Field("stern", pattern="^(stern|dunkel|flat)$")
    name: str = Field("", max_length=60)
    ra_hours: float | None = Field(None, ge=0, lt=24)  # J2000, statt Auflösung des Namens
    dec_deg: float | None = Field(None, ge=-90, le=90)
    exposure_s: float = Field(30.0, ge=0.001, le=300)
    gain: int = Field(0, ge=0, le=600)
    count: int | None = Field(None, ge=1, le=5000)
    until: AwareDatetime | None = None
    hold: bool = False
    hold_arcsec: float = Field(8.0, ge=3, le=60)

    @model_validator(mode="after")
    def _target_needed(self):
        if self.kind == "stern" and not self.name.strip() and (self.ra_hours is None or self.dec_deg is None):
            raise ValueError("Name oder Koordinaten des Ziels angeben")
        return self


@router.post("/start")
def start(
    body: SeriesRequest,
    cam: AsiCamera = Depends(get_camera),
    mount: Exos2Mount = Depends(get_mount),
    series: Series = Depends(get_series),
):
    plan = Plan(**body.model_dump())
    plan.name = body.name.strip()
    if body.kind == "stern":
        plan.target = find_target(plan.name, load_exoclock()) if plan.name else None
        if body.ra_hours is None or body.dec_deg is None:
            if plan.target is not None:
                plan.name, plan.ra_hours, plan.dec_deg = plan.target.name, plan.target.ra_deg / 15.0, plan.target.dec_deg
            else:
                try:
                    plan.ra_hours, plan.dec_deg = resolve_target(plan.name)
                except Exception as exc:
                    raise HTTPException(status_code=422, detail=f"Ziel '{plan.name}' nicht auflösbar: {exc}") from exc
    try:
        series.start(plan, cam, mount)
    except (SeriesError, LimitError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return series.status()


@router.post("/stop")
def stop(series: Series = Depends(get_series)):
    series.stop()
    return series.status()


@router.get("/status")
def status(series: Series = Depends(get_series)):
    return series.status()


@router.get("/curve")
def curve(series: Series = Depends(get_series)):
    return series.curve()
