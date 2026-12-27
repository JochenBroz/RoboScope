"""Aufnahmereihe mit künstlicher Kamera und wandernder Montierung"""

import json
import math
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits
from fastapi.testclient import TestClient

from backend.app import series as series_module
from backend.app.api.camera import get_camera
from backend.app.api.mount import get_mount
from backend.app.config import LimitsConfig, SiteConfig
from backend.app.limits import Limits, sidereal_hours
from backend.app.main import app
from backend.app.series import Plan, Series, SeriesError, get_series, planned_end

from .test_photometry import field, render

SITE = SiteConfig(latitude_deg=50.0, longitude_deg=11.0)
NIGHT = datetime(2027, 1, 8, 20, 0, tzinfo=timezone.utc)
RA, DEC, SCALE, ROT = 2.0, 40.0, 1.2, math.radians(25)  # Drehung der Kamera
XY, FLUX = field(30, seed=3)
STAR = int(np.argmin(np.abs(XY - (450, 350)).max(axis=1)))
FLUX[STAR] = 5e5


class Sky:
    """Montierung und Kamera an einem Rohr, das je Bild um `drift` wandert (Bogensekunden Ost, Nord)"""

    def __init__(self, drift=(0.0, 0.0), gain_error=1.0, moves=True):
        self.drift, self.gain_error, self.moves = np.array(drift), gain_error, moves
        self.off = np.zeros(2)  # Zeigerfehler des Rohrs
        self.gain, self.exposure_s, self.is_connected, self.handbox_sync = 250, 2.0, True, True
        self.stop_count, self.state, self.taken, self.fail, self.stops = 0, 2, 0, 0, 0
        self.clouds, self.after = set(), lambda n: None
        self.log = []

    def set_gain(self, g):
        self.gain = g

    def set_exposure(self, s):
        self.exposure_s = s

    def query_status(self, attempts=3):
        return SimpleNamespace(state=self.state)

    def stop(self):
        self.stop_count += 1
        self.stops += 1

    def move_relative(self, dra, ddec):
        step = np.array([dra * math.cos(math.radians(DEC)), ddec]) * 3600.0
        self.log.append(step)
        if self.moves:
            self.off = self.off + step * self.gain_error
        return RA, DEC, RA, DEC

    def capture(self):
        if self.fail:
            self.fail -= 1
            raise RuntimeError("USB weg")
        self.taken += 1
        self.after(self.taken)
        # Zeigt das Rohr nach Osten, wandert der Stern im Bild entgegen
        pix = np.linalg.solve(MATRIX, -self.off) if self.off.any() else np.zeros(2)
        self.off = self.off + self.drift
        flux = FLUX * (0.02 if self.taken in self.clouds else 1.0)
        return render(XY + pix, flux, seed=self.taken)


# Pixel -> Himmel (Bogensekunden Ost, Nord), Osten links wie am Himmel
MATRIX = SCALE * np.array([[-math.cos(ROT), math.sin(ROT)], [math.sin(ROT), math.cos(ROT)]])


def solve(path):
    with fits.open(path, mode="update") as h:
        w = h[0].header
        w["CTYPE1"], w["CTYPE2"] = "RA---TAN", "DEC--TAN"
        w["CRVAL1"], w["CRVAL2"] = RA * 15, DEC
        w["CRPIX1"], w["CRPIX2"] = XY[STAR][0] + 1, XY[STAR][1] + 1
        w["CD1_1"], w["CD1_2"], w["CD2_1"], w["CD2_2"] = (MATRIX / 3600).ravel()
    return SimpleNamespace(success=True, message="")


@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.setattr(series_module, "_keep_awake", lambda: None)
    (tmp_path / "h.txt").write_text("0 5\n180 5\n359 5\n")

    def _make(solver=solve, now=None):
        lim = Limits(LimitsConfig(places={"a": {"label": "A", "horizon": "h.txt"}}), SITE, None, tmp_path)
        lim.select_place("a", save=False)
        clock = now or (lambda: NIGHT)
        return Series(tmp_path / "series", solver, lambda: lim, lambda: SITE, 0.0, clock)

    return _make


def plan(n=8, **kw):
    return Plan(**{"kind": "stern", "exposure_s": 30.0, "gain": 0, "name": "Test b", "ra_hours": RA, "dec_deg": DEC, "count": n, **kw})


def run(s, p, sky):
    s.start(p, sky, sky)
    s.join(60)
    assert not s.active
    return s


def slow(sky, s):
    """Aufnahmen warten auf die Auswertung, wie bei echten Belichtungszeiten"""
    import time

    def wait(n):
        end = time.monotonic() + 10
        while s._queue.qsize() or len(s.frames) < n - 1:
            if time.monotonic() > end or s._ref is None and n > 5:
                return
            time.sleep(0.005)

    sky.after = wait


def test_series_writes_images_tables_and_restores_camera(make):
    sky = Sky(drift=(0.6, -0.4))
    s = run(make(), plan(10), sky)
    files = sorted(s.path().glob("stern_*.fits"))
    assert len(files) == 10 and s.status()["analysed"] == 10
    h = fits.getheader(files[3])
    assert h["DATE-OBS"] == "2027-01-08T20:00:00.000" and h["EXPTIME"] == 30 and h["GAIN"] == 0
    assert (sky.gain, sky.exposure_s) == (250, 2.0)
    rows = (s.path() / "messung.csv").read_text().splitlines()
    assert len(rows) == 11 and rows[0].startswith("datei,jd_utc,bjd_tdb")
    assert len((s.path() / "lichtkurve.csv").read_text().splitlines()) == 11
    assert json.loads((s.path() / "info.json").read_text())["ende"] == "Anzahl erreicht"
    c = s.curve()
    assert c["comparisons"] >= 5 and all(abs(v - 1) < 0.03 for v in c["relative"])
    assert abs(s.frames[0].jd_utc - (2461414.33333 + 15 / 86400)) < 1e-4
    assert abs(s.frames[0].bjd_tdb - s.frames[0].jd_utc) < 0.007


def test_hold_keeps_star_in_place(make):
    free, held = Sky(drift=(3.0, -2.0)), Sky(drift=(3.0, -2.0))
    a, b = make(), make()
    slow(free, a), slow(held, b)
    run(a, plan(20), free)
    run(b, plan(20, hold=True, name="Test c"), held)
    dist = lambda s: [math.hypot(f.dx, f.dy) * SCALE for f in s.frames]  # noqa: E731
    assert max(dist(a)) > 60 and max(dist(b)) < 17
    assert b.corrections >= 3 and b.hold_state == "aktiv" and not free.log


def test_hold_switches_off_when_it_does_not_help(make):
    sky = Sky(drift=(3.0, 0.0), moves=False)
    s = make()
    slow(sky, s)
    run(s, plan(16, hold=True), sky)
    assert s.hold_state.startswith("abgeschaltet: Korrekturen helfen nicht") and s.corrections == 2
    assert s.captured == 16


def test_frames_before_a_correction_do_not_count_as_failure(make):
    """Auswertung hinkt hinterher: viele Bilder je Korrektur"""
    s = run(make(), plan(30, hold=True), Sky(drift=(1.0, 0.0)))
    assert not s.hold_state.startswith("abgeschaltet")


def test_clouds_do_not_end_the_series(make):
    sky = Sky()
    sky.clouds = {5, 6}
    s = run(make(), plan(12), sky)
    c = s.curve()
    assert s.captured == 12 and c["relative"][4] is None and c["relative"][5] is None and c["relative"][8] is not None


def test_unsolved_field_keeps_capturing(make):
    s = run(make(lambda p: SimpleNamespace(success=False, message="keine Lösung")), plan(9), Sky())
    assert s.captured == 9 and s.frames == [] and s.curve()["times"] == []


def test_late_solution_analyses_earlier_images_too(make):
    calls = []

    def second_time(path):
        calls.append(path)
        return solve(path) if len(calls) > 1 else SimpleNamespace(success=False, message="Wolke")

    s = run(make(second_time), plan(12), Sky())
    assert len(calls) == 2 and len(s.frames) == 12


def test_camera_errors(make):
    sky = Sky()
    sky.fail = 2
    s = make()
    s._stop.wait = lambda t: None
    assert run(s, plan(4), sky).captured == 4
    sky.fail = 99
    s2 = make()
    s2._stop.wait = lambda t: None
    run(s2, plan(4, name="Test d"), sky)
    assert s2.captured == 0 and "Kamera antwortet nicht" in s2.message


def test_mount_stop_ends_series(make):
    sky = Sky()
    sky.after = lambda n: n == 3 and sky.stop()
    s = run(make(), plan(50), sky)
    assert s.captured == 3 and "angehalten" in s.message


def test_start_is_refused_with_reason(make):
    sky = Sky()
    sky.state = 0
    with pytest.raises(SeriesError, match="führt nicht nach"):
        make().start(plan(), sky, sky)
    sky.is_connected = False
    with pytest.raises(SeriesError, match="Kamera"):
        make().start(plan(), sky, sky)
    with pytest.raises(SeriesError, match="Anzahl"):
        make().start(Plan("dunkel", 1.0, 0), Sky(), Sky())
    with pytest.raises(SeriesError, match="Horizont"):
        make().start(plan(dec_deg=-60.0), Sky(), Sky())


def test_dark_series_needs_no_target(make):
    s = run(make(), Plan("dunkel", 30.0, 0, count=3), Sky())
    assert len(list(s.path().glob("dunkel_*.fits"))) == 3 and s.frames == []


def limits_open():
    return Limits(LimitsConfig(), SITE)


@pytest.mark.parametrize("ha,why", [(-2.0, "Meridian"), (10.0, "unter dem Pol"), (3.0, "unter dem Pol"), (13.0, "Meridian")])
def test_planned_end_before_crossing(ha, why):
    ra = (sidereal_hours(NIGHT, SITE.longitude_deg) - ha) % 24
    end, reason = planned_end(ra, 80.0, NIGHT, limits_open(), SITE)
    assert reason == why
    hours = ((24.0 if why == "Meridian" else 12.0) - ha) % 24
    assert (end - NIGHT).total_seconds() / 3600 == pytest.approx(hours - 0.05, abs=0.12)


def test_stops_mount_before_passing_under_the_pole(make):
    ra = (sidereal_hours(NIGHT, SITE.longitude_deg) - 11.85) % 24
    t = [NIGHT]
    sky = Sky()
    sky.after = lambda n: t.__setitem__(0, t[0] + timedelta(seconds=60))
    s = make(lambda p: SimpleNamespace(success=False, message=""), now=lambda: t[0])
    run(s, plan(None, ra_hours=ra, dec_deg=80.0), sky)
    assert sky.stops == 1 and "unter dem Pol" in s.message and t[0] <= s.end


def test_api_blocks_other_use_but_not_stop(make, monkeypatch):
    sky, s, gate = Sky(), make(), threading.Event()
    sky.after = lambda n: gate.wait(20)
    monkeypatch.setattr(series_module, "_series", s)
    app.dependency_overrides.update({get_camera: lambda: sky, get_mount: lambda: sky, get_series: lambda: s})
    try:
        api = TestClient(app)
        body = {"name": "X", "ra_hours": RA, "dec_deg": DEC, "exposure_s": 30, "count": 5}
        assert api.post("/api/series/start", json=body).status_code == 200
        assert api.post("/api/series/start", json=body).status_code == 409
        for path, data in (
            ("/api/camera/capture", None), ("/api/camera/settings", {"gain": 1}), ("/api/mount/goto", {"ra_hours": 1, "dec_deg": 1}),
            ("/api/mount/move", {"dra_deg": 1, "ddec_deg": 1}), ("/api/goto/target", {"ra_hours": 1, "dec_deg": 1}),
            ("/api/goto/center", {"ra_hours": 1, "dec_deg": 1}), ("/api/mount/sync", {"ra_hours": 1, "dec_deg": 1}),
        ):  # fmt: skip
            r = api.post(path, json=data)
            assert r.status_code == 409 and "Aufnahmereihe" in r.json()["detail"], path
        assert api.get("/api/camera/live").status_code == 409
        assert api.post("/api/series/stop").json()["message"].startswith("wird beendet")
        gate.set()
        s.join(30)
        st = api.get("/api/series/status").json()
        assert not st["active"] and st["captured"] == 1 and "vom Nutzer" in st["message"]
        assert api.get("/api/series/curve").status_code == 200
        assert api.post("/api/series/start", json={"exposure_s": 1}).status_code == 422
    finally:
        gate.set()
        app.dependency_overrides.clear()


def test_curve_is_normalised_outside_the_transit():
    from backend.app.astro.transits import Target, nearest_mid
    from backend.app.series import Frame, build_curve

    t = Target("P", RA * 15, DEC, 11, 25, 2.0, 2461414.4, 3.0)
    mid = nearest_mid(t, NIGHT)
    rng, frames = np.random.default_rng(1), []
    for i in range(200):
        w = mid + timedelta(minutes=(i - 60) * 1.0)
        jd = 2451545.0 + (w - datetime(2000, 1, 1, 12, tzinfo=timezone.utc)).total_seconds() / 86400
        dip = 0.975 if abs((w - mid).total_seconds()) < 3500 else 1.0
        frames.append(Frame("x", jd, jd, flux=[2e5 * dip * rng.normal(1, 0.002), *(1e5 * rng.normal(1, 0.002, 6))]))
    c = build_curve(frames, t, 30.0)
    assert [e["label"] for e in c["events"]] == ["Eintritt", "Mitte", "Austritt"]
    assert np.mean(c["relative"][30:90]) == pytest.approx(0.975, abs=0.002)
    assert np.mean(c["relative"][140:]) == pytest.approx(1.0, abs=0.002)
