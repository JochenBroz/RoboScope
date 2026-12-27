"""Grenzen (siehe backend/app/limits.py): Platz wählen, Tagbetrieb freigeben,
Ziel prüfen, ohne es anzufahren."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from backend.app.api.goto import _resolve_target_radec
from backend.app.astro.coordinates import j2000_to_date
from backend.app.astro.site import now_utc
from backend.app.limits import LimitError, Limits, altaz, get_limits, sidereal_hours
from backend.app.models.schemas import (
    DaytimeRequest,
    LimitsStatus,
    PlaceRequest,
    TargetCheck,
    TargetCheckRequest,
)

router = APIRouter()


def _status(limits: Limits) -> LimitsStatus:
    until = limits.daytime_released_until()
    sun = limits.sun_altitude()
    return LimitsStatus(
        places=limits.places(), place=limits.place, sun_altitude_deg=sun, sun_up=sun > -1.0,
        daytime_released_until=until.isoformat() if until else None,
        sun_separation_deg=limits.config.sun_separation_deg,
    )


@router.get("", response_model=LimitsStatus)
def status(limits: Limits = Depends(get_limits)):
    return _status(limits)


@router.post("/place", response_model=LimitsStatus)
def place(body: PlaceRequest, limits: Limits = Depends(get_limits)):
    try:
        limits.select_place(body.place)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=f"Platz nicht wählbar: {exc}") from exc
    return _status(limits)


@router.post("/daytime", response_model=LimitsStatus)
def daytime(body: DaytimeRequest, limits: Limits = Depends(get_limits)):
    """Fahrten bei Tageslicht freigeben. Nur setzen, wenn ein Mensch bestätigt
    hat, dass der Deckel auf dem Teleskop ist."""
    limits.release_daytime(body.cap_is_on)
    return _status(limits)


@router.post("/check", response_model=TargetCheck)
def check(body: TargetCheckRequest, limits: Limits = Depends(get_limits)):
    ra, dec = _resolve_target_radec(body.name, body.ra_hours, body.dec_deg)
    ra_now, dec_now = j2000_to_date(ra, dec, now_utc())
    when = body.at or limits.now()
    alt, az = altaz(ra_now, dec_now, when, limits.site)
    result = TargetCheck(target_name=body.name, ra_hours=ra, dec_deg=dec, altitude_deg=alt, azimuth_deg=az, allowed=True)
    hours = (ra_now - sidereal_hours(when, limits.site.longitude_deg)) % 24.0
    if hours < 12.0:
        result.meridian_minutes = hours * 60.0 / 1.00274
    try:
        result.required_altitude_deg = limits.required_altitude(az)
        result.free_minutes = limits.free_minutes(ra_now, dec_now, when)
        limits.check(ra_now, dec_now, when)
    except LimitError as exc:
        result.allowed, result.reason = False, str(exc)
    return result
