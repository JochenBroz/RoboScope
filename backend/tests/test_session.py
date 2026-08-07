"""Tests für Session-Handling (backend/app/session.py + die zugehörigen
Endpunkte POST /api/calibration/session/new, GET /api/calibration/session).

Hintergrund (siehe BACKLOG.md Phase 4): das Teleskop wird zwischen
Beobachtungen an verschiedenen Tagen ab- und wieder aufgebaut - die
tatsächliche Achsfehlstellung der Montierung ist danach eine andere. Eine
neue Session sorgt dafür, dass (a) nur noch Aufnahmen AB JETZT als
Kalibrierpunkt zählen (`_usable_samples()`-Filterung) und (b) ein
bestehendes Kalibriermodell archiviert wird, damit GoTo nicht mit einem für
den neuen Aufbau ungültigen Modell weiterfährt.

conftest.py isoliert session.json bereits automatisch (autouse-Fixture) -
hier zusätzlich CAPTURES_DIR/CALIBRATION_DIR umleiten, wie in
test_calibration_api.py/test_camera_api.py."""

from __future__ import annotations

import numpy as np
import pytest
from astropy.io import fits
from fastapi.testclient import TestClient

from backend.app.api.camera import get_camera
from backend.app.api.mount import get_mount
from backend.app.main import app

POSITIONS = [
    (1.0, 40.0), (5.0, 60.0), (9.0, 20.0), (13.0, 50.0), (17.0, 10.0), (21.0, 70.0),
]


def _write_capture(path, *, scope_ra=None, scope_dec=None, solved_ra_deg=None, solved_dec_deg=None,
                    date_obs="2026-08-06T21:00:00+00:00", session_id=None):
    header = fits.Header()
    header["GAIN"] = 200
    header["EXPTIME"] = 5.0
    header["DATE-OBS"] = date_obs
    header["IMAGETYP"] = "LIGHT"
    if scope_ra is not None:
        header["SCOPERA"] = scope_ra
        header["SCOPEDEC"] = scope_dec
    if solved_ra_deg is not None:
        header["PLTSOLVD"] = "T"
        header["CRVAL1"] = solved_ra_deg
        header["CRVAL2"] = solved_dec_deg
    if session_id is not None:
        header["SESSION"] = session_id
    data = np.zeros((16, 16), dtype=np.uint16)
    fits.PrimaryHDU(data=data, header=header).writeto(path, overwrite=True)


def _seed_usable_captures(captures_dir, n=6, session_id=None, prefix="20260806T2100"):
    for i, (ra, dec) in enumerate(POSITIONS[:n]):
        _write_capture(
            captures_dir / f"{prefix}{i:02d}0000Z.fits",
            scope_ra=ra, scope_dec=dec, solved_ra_deg=ra * 15.0, solved_dec_deg=dec,
            session_id=session_id,
        )


@pytest.fixture
def captures_dir(tmp_path, monkeypatch):
    import backend.app.api.camera as camera_module

    monkeypatch.setattr(camera_module, "CAPTURES_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def calibration_dir(tmp_path, monkeypatch):
    import backend.app.api.calibration as calibration_module

    cal_dir = tmp_path / "calibration"
    monkeypatch.setattr(calibration_module, "CALIBRATION_DIR", cal_dir)
    return cal_dir


@pytest.fixture
def client():
    return TestClient(app)


class FakeAsiCamera:
    """Minimal - wie in test_camera_api.py, hier eigenständig gehalten, um
    diese Testdatei nicht an test_camera_api.py zu koppeln."""

    def __init__(self):
        self._connected = True
        self.gain = 200
        self.exposure_s = 2.0

    def connect(self):
        self._connected = True

    def disconnect(self):
        self._connected = False

    @property
    def is_connected(self):
        return self._connected

    def capture(self):
        return np.zeros((16, 16), dtype=np.uint16)

    def capture_fits(self, path, header_extra=None):
        header = fits.Header()
        header["GAIN"] = self.gain
        header["EXPTIME"] = self.exposure_s
        header["DATE-OBS"] = "2026-08-07T20:00:00+00:00"
        if header_extra:
            for key, value in header_extra.items():
                header[key] = value
        fits.PrimaryHDU(data=self.capture(), header=header).writeto(path, overwrite=True)
        return path


@pytest.fixture
def fake_camera(captures_dir):
    fake = FakeAsiCamera()
    app.dependency_overrides[get_camera] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_camera, None)


# ---------------------------------------------------------------------------
# GET /api/calibration/session, POST /api/calibration/session/new
# ---------------------------------------------------------------------------


def test_get_session_without_prior_start_returns_null(client, calibration_dir):
    resp = client.get("/api/calibration/session")
    assert resp.status_code == 200
    assert resp.json() is None


def test_new_session_returns_info_with_zero_usable_samples(client, calibration_dir):
    resp = client.post("/api/calibration/session/new")
    assert resp.status_code == 200
    body = resp.json()
    assert body["session_id"]
    assert body["started_at_utc"]
    assert body["usable_samples"] == 0


def test_get_session_reflects_started_session(client, calibration_dir):
    started = client.post("/api/calibration/session/new").json()
    resp = client.get("/api/calibration/session")
    assert resp.status_code == 200
    assert resp.json()["session_id"] == started["session_id"]


def test_starting_new_session_twice_changes_session_id(client, calibration_dir):
    first = client.post("/api/calibration/session/new").json()
    second = client.post("/api/calibration/session/new").json()
    assert first["session_id"] != second["session_id"]


# ---------------------------------------------------------------------------
# Kalibriermodell-Archivierung
# ---------------------------------------------------------------------------


def test_new_session_archives_existing_calibration_model(client, captures_dir, calibration_dir):
    _seed_usable_captures(captures_dir, n=6)
    fit_resp = client.post("/api/calibration/fit")
    assert fit_resp.status_code == 200

    model_path = calibration_dir / "model.json"
    assert model_path.exists()

    client.post("/api/calibration/session/new")

    # Altes Modell ist weg (archiviert, nicht gelöscht) - ein neuer,
    # eindeutig benannter Archiv-Snapshot liegt stattdessen im selben
    # Verzeichnis.
    assert not model_path.exists()
    archived = list(calibration_dir.glob("model_previous_*.json"))
    assert len(archived) == 1

    # Kein aktuelles Kalibrierergebnis mehr abrufbar.
    resp = client.get("/api/calibration/result")
    assert resp.status_code == 404


def test_new_session_without_existing_model_does_not_fail(client, calibration_dir):
    resp = client.post("/api/calibration/session/new")
    assert resp.status_code == 200
    assert list(calibration_dir.glob("model_previous_*.json")) == []


def test_goto_rejects_with_409_after_session_archives_model(client, captures_dir, calibration_dir):
    from .test_mount_api import FakeExos2Mount

    _seed_usable_captures(captures_dir, n=6)
    assert client.post("/api/calibration/fit").status_code == 200

    fake_mount = FakeExos2Mount()
    fake_mount.connect()
    app.dependency_overrides[get_mount] = lambda: fake_mount
    try:
        # Vor der neuen Session klappt GoTo (Kalibrierung vorhanden).
        resp = client.post("/api/goto/target", json={"ra_hours": 5.0, "dec_deg": 40.0})
        assert resp.status_code == 200

        client.post("/api/calibration/session/new")

        resp2 = client.post("/api/goto/target", json={"ra_hours": 5.0, "dec_deg": 40.0})
        assert resp2.status_code == 409
        assert "Kalibrierung" in resp2.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_mount, None)


def test_auto_run_falls_back_to_identity_after_session_archives_model(client, captures_dir, calibration_dir, monkeypatch):
    import backend.app.api.calibration as calibration_module
    from backend.app.config import AppConfig, AutoCalibrationConfig, CalibrationPoint, CameraSpec, Profile, TelescopeSpec

    from .test_mount_api import FakeExos2Mount

    _seed_usable_captures(captures_dir, n=6)
    assert client.post("/api/calibration/fit").status_code == 200
    client.post("/api/calibration/session/new")

    cfg = AppConfig(
        active_profile="default",
        profiles={"default": Profile(
            label="Test", telescope=TelescopeSpec(aperture_mm=70, focal_length_mm=420),
            camera=CameraSpec(model="ASI178MM"),
        )},
        auto_calibration=AutoCalibrationConfig(points=[
            CalibrationPoint(label="A", alt_deg=45.0, az_deg=315.0),
            CalibrationPoint(label="B", alt_deg=90.0, az_deg=0.0),
            CalibrationPoint(label="C", alt_deg=45.0, az_deg=180.0),
        ]),
    )
    monkeypatch.setattr(calibration_module, "get_config", lambda: cfg)

    fake_mount = FakeExos2Mount()
    fake_mount.connect()
    app.dependency_overrides[get_mount] = lambda: fake_mount
    try:
        # Slew/Capture/Solve schlagen in diesem Test absichtlich fehl (kein
        # Kamera-Override, keine echte Hardware) - uns interessiert nur, dass
        # _load_existing_or_identity() NICHT das archivierte Modell findet
        # und stattdessen ohne Fehler auf die Identität zurückfällt (kein
        # Absturz/500er).
        resp = client.post("/api/calibration/auto-run")
        assert resp.status_code in (200, 409)  # 409 nur falls Kamera-Dependency global schon verbunden wäre
    finally:
        app.dependency_overrides.pop(get_mount, None)


# ---------------------------------------------------------------------------
# _usable_samples()-Filterung nach aktiver Session
# ---------------------------------------------------------------------------


def test_usable_samples_ignores_captures_without_active_session(client, captures_dir, calibration_dir):
    # Noch nie eine Session gestartet -> unverändertes (rückwärtskompatibles)
    # Verhalten, SESSION-Header spielt keine Rolle.
    _seed_usable_captures(captures_dir, n=3, session_id=None)
    resp = client.get("/api/calibration/samples")
    assert resp.status_code == 200
    assert len(resp.json()) == 3


def test_usable_samples_filters_to_active_session_only(client, captures_dir, calibration_dir):
    started = client.post("/api/calibration/session/new").json()
    current_id = started["session_id"]

    # 3 Aufnahmen aus der aktuellen Session, 2 aus einer alten Session, 1 ganz
    # ohne SESSION-Header (z. B. von vor Einführung des Features).
    _seed_usable_captures(captures_dir, n=3, session_id=current_id, prefix="20260807T2100")
    _seed_usable_captures(captures_dir, n=2, session_id="20260101T000000000000Z", prefix="20260806T2100")
    _write_capture(
        captures_dir / "legacy_no_session.fits",
        scope_ra=9.0, scope_dec=20.0, solved_ra_deg=135.0, solved_dec_deg=20.0, session_id=None,
    )

    resp = client.get("/api/calibration/samples")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 3
    assert all("legacy" not in s["capture_id"] for s in body)


def test_fit_only_uses_current_session_samples(client, captures_dir, calibration_dir):
    started = client.post("/api/calibration/session/new").json()
    current_id = started["session_id"]

    _seed_usable_captures(captures_dir, n=6, session_id=current_id, prefix="20260807T2100")
    _seed_usable_captures(captures_dir, n=6, session_id="old-session", prefix="20260806T2100")

    resp = client.post("/api/calibration/fit")
    assert resp.status_code == 200
    assert resp.json()["n_samples"] == 6


def test_get_session_usable_samples_count_updates_as_captures_are_added(client, captures_dir, calibration_dir):
    started = client.post("/api/calibration/session/new").json()
    assert started["usable_samples"] == 0

    _seed_usable_captures(captures_dir, n=2, session_id=started["session_id"])

    resp = client.get("/api/calibration/session")
    assert resp.json()["usable_samples"] == 2


# ---------------------------------------------------------------------------
# SESSION-FITS-Header beim Capture (camera.py)
# ---------------------------------------------------------------------------


def test_capture_has_no_session_header_without_active_session(client, fake_camera):
    info = client.post("/api/camera/capture").json()
    assert info["session_id"] is None


def test_capture_embeds_session_header_when_session_active(client, fake_camera, calibration_dir):
    started = client.post("/api/calibration/session/new").json()

    info = client.post("/api/camera/capture").json()
    assert info["session_id"] == started["session_id"]

    # Auch beim erneuten Auslesen aus der Liste (Header, nicht Zwischenstand).
    listed = next(c for c in client.get("/api/camera/captures").json() if c["id"] == info["id"])
    assert listed["session_id"] == started["session_id"]


def test_dark_capture_also_gets_session_header(client, fake_camera, calibration_dir):
    # SESSION ist unabhängig vom Frame-Typ (anders als SCOPERA/SCOPEDEC) -
    # auch Darks/Flats sollen erkennbar bleiben, aus welcher Session sie
    # stammen, auch wenn sie selbst nie als Kalibrierpunkt zählen.
    started = client.post("/api/calibration/session/new").json()
    resp = client.post("/api/camera/capture-batch", json={"frame_type": "DARK", "count": 1})
    assert resp.json()[0]["session_id"] == started["session_id"]
