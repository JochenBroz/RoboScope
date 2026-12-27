"""Grenzen für Fahrbefehle (backend/app/limits.py): Rechnung, Regeln und dass
kein Weg zur Montierung an ihnen vorbeiführt."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from astropy import units as u
from astropy.coordinates import FK5, AltAz, EarthLocation, SkyCoord, get_sun
from astropy.time import Time
from astropy.utils import iers
from fastapi.testclient import TestClient

import backend.app.api.camera as camera_module
import backend.app.api.goto as goto_module
import backend.app.api.mount as mount_module
from backend.app import limits as limits_module
from backend.app.api.camera import get_camera
from backend.app.api.mount import get_mount
from backend.app.config import LimitsConfig, SiteConfig
from backend.app.drivers.mount_exos2 import Exos2Mount, HandboxError
from backend.app.limits import (
    Horizon,
    LimitError,
    Limits,
    altaz,
    get_limits,
    separation_deg,
    sidereal_hours,
    sun_radec,
)
from backend.app.main import app
from backend.app.platesolve.astap import SolveResult

from .test_camera_api import FakeAsiCamera
from .test_handbox_sync import connect  # noqa: F401  (Fixture)

SITE = SiteConfig(latitude_deg=50.0, longitude_deg=11.0)
NIGHT = datetime(2026, 12, 27, 21, 0, tzinfo=timezone.utc)
NOON = datetime(2026, 6, 21, 11, 0, tzinfo=timezone.utc)


def make(tmp_path, monkeypatch, when=NIGHT, places=True, **kw):
    (tmp_path / "wand.txt").write_text("# im Osten hoch\n0 5\n40 5\n50 60\n130 60\n140 5\n359 5\n")
    cfg = {"places": {"garten": {"label": "Garten", "horizon": "wand.txt"}}} if places else {}
    limits = Limits(LimitsConfig(**cfg, **kw), SITE, tmp_path / "limits.json", tmp_path)
    monkeypatch.setattr(Limits, "now", staticmethod(lambda: when))
    return limits


def radec(alt, az, when):
    """Umkehrung von altaz() durch Näherung aus der Kugelformel (Az/Alt -> Stundenwinkel/Dec)"""
    import math

    a, h, f = math.radians(az), math.radians(alt), math.radians(SITE.latitude_deg)
    dec = math.asin(math.sin(f) * math.sin(h) + math.cos(f) * math.cos(h) * math.cos(a))
    ha = math.atan2(-math.cos(h) * math.sin(a), math.sin(h) * math.cos(f) - math.cos(h) * math.sin(f) * math.cos(a))
    return (sidereal_hours(when, SITE.longitude_deg) - math.degrees(ha) / 15.0) % 24.0, math.degrees(dec)


# --- Rechnung ------------------------------------------------------------------


@pytest.mark.parametrize("when", [datetime(2023, 3, 1, 5, tzinfo=timezone.utc), datetime(2023, 8, 9, 20, 30, tzinfo=timezone.utc)])
def test_formulas_agree_with_astropy(when):
    with iers.conf.set_temp("auto_download", False), iers.conf.set_temp("auto_max_age", None):
        t = Time(when)
        loc = EarthLocation(lat=SITE.latitude_deg * u.deg, lon=SITE.longitude_deg * u.deg)
        g = get_sun(t)  # nur die Richtung: mit Entfernung würde astropy sie auf den Schwerpunkt beziehen
        sun = SkyCoord(ra=g.ra, dec=g.dec, frame="icrs").transform_to(FK5(equinox=t))
        assert separation_deg(*sun_radec(when), sun.ra.hourangle, sun.dec.deg) < 0.03
        for ra, dec in ((1.0, 60.0), (8.0, -10.0), (15.0, 20.0), (21.0, 45.0)):
            ref = SkyCoord(ra=ra * u.hourangle, dec=dec * u.deg, frame=FK5(equinox=t)).transform_to(AltAz(obstime=t, location=loc))
            alt, az = altaz(ra, dec, when, SITE)
            assert alt == pytest.approx(ref.alt.deg, abs=0.03)
            assert (az - ref.az.deg + 180) % 360 - 180 == pytest.approx(0, abs=0.06)


def test_horizon_interpolates_and_wraps(tmp_path):
    h = Horizon([(10, 10), (350, 30), (180, 0)])
    assert h.altitude(0) == pytest.approx(20) and h.altitude(360) == pytest.approx(20)
    assert h.altitude(10) == 10 and h.altitude(350) == 30 and h.altitude(95) == pytest.approx(5 * 85 / 85)
    assert h.highest(0, 5) == pytest.approx(25)
    for bad in ([(0, 1)], [(0, 1), (90, float("nan")), (180, 1)], [(0, 1), (400, 1), (180, 1)]):
        with pytest.raises(ValueError):
            Horizon(bad)


# --- Regeln --------------------------------------------------------------------


def test_horizon_of_place(tmp_path, monkeypatch):
    limits = make(tmp_path, monkeypatch)
    with pytest.raises(LimitError, match="Beobachtungsplatz wählen"):
        limits.check(*radec(80, 270, NIGHT))
    limits.select_place("garten")
    limits.check(*radec(20, 270, NIGHT))
    limits.check(*radec(64, 90, NIGHT))
    for alt, az in ((62, 90), (30, 90), (9, 270), (-20, 200), (25, 46)):
        with pytest.raises(LimitError, match="Garten"):
            limits.check(*radec(alt, az, NIGHT))
    # 3 Grad Sicherheit auch seitlich: bei 40 Grad beginnt die Wand
    limits.check(*radec(12, 36, NIGHT))
    with pytest.raises(LimitError):
        limits.check(*radec(12, 39, NIGHT))
    limits.select_place("frei")
    limits.check(*radec(30, 90, NIGHT))
    with pytest.raises(LimitError):
        limits.check(*radec(9, 90, NIGHT))


def test_place_is_remembered_and_missing_file_locks(tmp_path, monkeypatch):
    make(tmp_path, monkeypatch).select_place("garten")
    assert make(tmp_path, monkeypatch).place == "garten"
    with pytest.raises(LimitError):
        make(tmp_path, monkeypatch).select_place("dach")
    cfg = LimitsConfig(places={"garten": {"label": "Garten", "horizon": "fehlt.txt"}})
    broken = Limits(cfg, SITE, tmp_path / "limits.json", tmp_path)
    assert broken.place is None
    with pytest.raises(LimitError):
        broken.check(*radec(80, 180, NIGHT))


def test_sun(tmp_path, monkeypatch):
    limits = make(tmp_path, monkeypatch, when=NOON, places=False)
    ra, dec = sun_radec(NOON)
    far = radec(50, 20, NOON)
    with pytest.raises(LimitError, match="Tagbetrieb"):
        limits.check(*far)
    limits.release_daytime(True)
    limits.check(*far)
    for d in (0, 19):
        with pytest.raises(LimitError, match="Sonne"):
            limits.check(ra, dec - d)
    limits.check(ra, dec - 21)
    monkeypatch.setattr(Limits, "now", staticmethod(lambda: NOON + timedelta(minutes=61)))
    with pytest.raises(LimitError, match="Tagbetrieb"):
        limits.check(*far)
    monkeypatch.setattr(Limits, "now", staticmethod(lambda: NIGHT))
    limits.check(*sun_radec(NIGHT))  # nachts ohne Bedeutung


def test_unexpected_error_locks(tmp_path, monkeypatch):
    limits = make(tmp_path, monkeypatch, places=False)
    limits.check(5.0, 20.0)
    with pytest.raises(LimitError):
        limits.check(float("nan"), 20.0)
    monkeypatch.setattr(limits_module, "altaz", lambda *a: 1 / 0)
    with pytest.raises(LimitError, match="nicht prüfbar"):
        limits.check(5.0, 20.0)


def test_free_minutes(tmp_path, monkeypatch):
    limits = make(tmp_path, monkeypatch)
    limits.select_place("frei")
    free = limits.free_minutes(*radec(25, 270, NIGHT))  # sinkt bei 50° Breite rund 9,6° je Stunde
    assert 80 < free < 105
    assert limits.free_minutes(*radec(5, 270, NIGHT)) == 0
    assert limits.free_minutes(12.0, 80.0) == 720


# --- alle Wege zur Montierung ------------------------------------------------------


@pytest.fixture
def guarded(connect, monkeypatch, tmp_path):  # noqa: F811
    limits = make(tmp_path, monkeypatch)
    limits.select_place("garten")
    mount, box = connect()
    mount._limit_check = limits.check
    camera = FakeAsiCamera()
    camera.connect()
    app.dependency_overrides[get_mount] = lambda: mount
    app.dependency_overrides[get_camera] = lambda: camera
    app.dependency_overrides[get_limits] = lambda: limits
    monkeypatch.setattr(goto_module, "_HANDBOX_SETTLE_S", 0.0)
    monkeypatch.setattr(camera_module, "CAPTURES_DIR", tmp_path)
    original = Exos2Mount.goto_and_wait
    monkeypatch.setattr(Exos2Mount, "goto_and_wait", lambda self, ra, dec: original(self, ra, dec, poll_interval_s=0.05))
    yield TestClient(app), box, mount, limits
    app.dependency_overrides.clear()


def test_every_motion_endpoint_is_guarded(guarded):
    client, box, _, _ = guarded
    ra, dec = radec(30, 90, NIGHT)
    box.reported = (ra, dec)
    time.sleep(0.05)
    body = {"ra_hours": ra, "dec_deg": dec}
    for path, data in (("/api/mount/goto", body), ("/api/goto/target", body), ("/api/mount/move", {"dra_deg": 0.1, "ddec_deg": 0.0})):
        r = client.post(path, json=data)
        assert r.status_code == 422 and "Garten" in r.json()["detail"], (path, r.text)
    assert box.count(0x23) == 0
    assert client.post("/api/mount/stop").status_code == 200 and box.count(0x1D) >= 1
    assert client.post("/api/mount/park").status_code == 200 and box.count(0x1E) == 1
    ra, dec = radec(40, 270, NIGHT)
    assert client.post("/api/goto/target", json={"ra_hours": ra, "dec_deg": dec}).status_code == 200


def test_server_mount_uses_the_guard(monkeypatch):
    monkeypatch.setattr(mount_module, "_mount", None)
    assert mount_module.get_mount()._limit_check is limits_module.check_slew
    assert mount_module.get_mount()._site is not None


def test_limits_api(guarded, monkeypatch):
    client, box, _, _ = guarded
    s = client.get("/api/limits").json()
    assert s["place"] == "garten" and set(s["places"]) == {"garten", "frei"} and s["sun_up"] is False
    ra, dec = radec(40, 270, NIGHT)
    r = client.post("/api/limits/check", json={"ra_hours": ra, "dec_deg": dec}).json()
    assert r["allowed"] is True and r["altitude_deg"] == pytest.approx(40, abs=0.6) and r["free_minutes"] > 100
    assert r["meridian_minutes"] is None  # steht im Westen
    ra, dec = radec(30, 90, NIGHT)
    r = client.post("/api/limits/check", json={"ra_hours": ra, "dec_deg": dec}).json()
    assert r["allowed"] is False and "Garten" in r["reason"] and box.count(0x23) == 0
    # dasselbe Ziel sieben Stunden später: im Westen
    later = {"ra_hours": ra, "dec_deg": dec, "at": (NIGHT + timedelta(hours=7)).isoformat()}
    r = client.post("/api/limits/check", json=later).json()
    assert r["allowed"] is True and 180 < r["azimuth_deg"] < 300
    east = client.post("/api/limits/check", json={"ra_hours": (sidereal_hours(NIGHT, SITE.longitude_deg) + 2) % 24, "dec_deg": 40}).json()
    assert east["meridian_minutes"] == pytest.approx(120, abs=3)
    assert client.post("/api/limits/check", json={**later, "at": "2026-12-27T21:00:00"}).status_code == 422
    assert client.post("/api/limits/place", json={"place": "dach"}).status_code == 422
    assert client.post("/api/limits/place", json={"place": "frei"}).json()["place"] == "frei"
    assert client.post("/api/limits/daytime", json={"cap_is_on": True}).json()["daytime_released_until"]
    assert client.post("/api/limits/daytime", json={"cap_is_on": False}).json()["daytime_released_until"] is None


# --- Stop --------------------------------------------------------------------------


def test_stop_right_after_start_is_not_followed_by_a_goto(guarded):
    _, box, mount, _ = guarded
    box.drop_gotos = 1  # GoTo kam nicht an: ohne Stop würde es erneut gesendet
    errors = []

    def run():
        try:
            mount.goto_and_wait(*radec(40, 270, NIGHT))
        except HandboxError as exc:
            errors.append(str(exc))

    t = threading.Thread(target=run)
    t.start()
    time.sleep(0.02)
    mount.stop()
    t.join(5)
    assert errors and "abgebrochen" in errors[0] and box.count(0x23) == 1


def test_lost_stop_is_repeated(connect):  # noqa: F811
    mount, box = connect()
    original, lost = box.write, []

    def write(data):
        if data[4] == 0x1D:
            if len(lost) < 2:
                lost.append(1)
                return len(data)
            box.state = 0
        box.polls_left = 99
        return original(data)

    box.write = write
    mount.slew_to(5.0, 20.0)
    mount.stop()
    assert box.state == 0 and len(lost) == 2 and box.count(0x1D) == 1
    box.write = lambda d: len(d) if d[4] == 0x1D else original(d)
    box.state, box.polls_left = 1, 99
    with pytest.raises(HandboxError, match="Taste 0"):
        mount.stop()


def test_stop_ends_centering(guarded, monkeypatch):
    client, box, mount, _ = guarded
    ra, dec = radec(40, 270, NIGHT)
    target = {"ra_hours": ra, "dec_deg": dec}
    assert client.post("/api/goto/target", json=target).status_code == 200
    gotos = box.count(0x23)

    def solve(_id):
        mount.stop_count += 1  # Stop, während das Bild gelöst wird
        return SolveResult(success=True, ra_hours=ra, dec_deg=dec + 0.5, rotation_deg=0.0, pixel_scale_arcsec=1.0, message="")

    monkeypatch.setattr(goto_module, "_do_solve", solve)
    r = client.post("/api/goto/center", json=target).json()
    assert r["converged"] is False and "Abgebrochen" in r["message"] and box.count(0x23) == gotos
