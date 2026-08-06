"""Tests für die Kamera-API mit einer Fake-Kamera (keine echte Hardware nötig).

Deckt den vollen Zyklus ab: connect -> settings -> capture -> Liste ->
FITS-Download -> Vorschau -> disconnect.
"""

from __future__ import annotations

import numpy as np
import pytest
from astropy.io import fits
from fastapi.testclient import TestClient

from backend.app.api.camera import get_camera
from backend.app.main import app


class FakeAsiCamera:
    """Erfüllt dieselbe Schnittstelle wie AsiCamera, ohne Hardware/SDK."""

    def __init__(self, max_captures: int | None = None):
        self._connected = False
        self.gain = 250
        self.exposure_s = 2.0
        self._max_captures = max_captures
        self._capture_count = 0

    def connect(self) -> None:
        self._connected = True

    def disconnect(self) -> None:
        self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    def set_gain(self, gain: int) -> None:
        self.gain = gain

    def set_exposure(self, exposure_s: float) -> None:
        self.exposure_s = exposure_s

    def capture(self) -> np.ndarray:
        self._capture_count += 1
        if self._max_captures is not None and self._capture_count > self._max_captures:
            # Simuliert das Ende eines (Test-)Streams, damit der MJPEG-
            # Generator in Tests nicht endlos weiterläuft.
            raise RuntimeError("Testreihe beendet")
        rng = np.random.default_rng(42)
        return rng.integers(0, 65535, size=(64, 48), dtype=np.uint16)

    def capture_fits(self, path: str, header_extra: dict | None = None) -> str:
        data = self.capture()
        header = fits.Header()
        header["GAIN"] = self.gain
        header["EXPTIME"] = self.exposure_s
        header["DATE-OBS"] = "2026-08-06T20:00:00+00:00"
        fits.PrimaryHDU(data=data, header=header).writeto(path, overwrite=True)
        return path


@pytest.fixture
def fake_camera(tmp_path, monkeypatch):
    # Aufnahmen in ein Testverzeichnis umleiten, damit keine echten
    # data/captures/ Dateien angelegt werden.
    import backend.app.api.camera as camera_module

    monkeypatch.setattr(camera_module, "CAPTURES_DIR", tmp_path)

    fake = FakeAsiCamera()
    app.dependency_overrides[get_camera] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_camera, None)


@pytest.fixture
def client():
    return TestClient(app)


def test_status_disconnected_by_default(client, fake_camera):
    resp = client.get("/api/camera/status")
    assert resp.status_code == 200
    assert resp.json() == {"connected": False, "gain": 250, "exposure_s": 2.0}


def test_capture_without_connection_fails(client, fake_camera):
    resp = client.post("/api/camera/capture")
    assert resp.status_code == 409


def test_full_cycle(client, fake_camera):
    resp = client.post("/api/camera/connect")
    assert resp.status_code == 200
    assert resp.json()["connected"] is True

    resp = client.post("/api/camera/settings", json={"gain": 180, "exposure_s": 5.0})
    assert resp.status_code == 200
    assert resp.json() == {"connected": True, "gain": 180, "exposure_s": 5.0}

    resp = client.post("/api/camera/capture")
    assert resp.status_code == 200
    info = resp.json()
    assert info["gain"] == 180
    assert info["exposure_s"] == 5.0
    assert info["width"] == 48
    assert info["height"] == 64
    capture_id = info["id"]

    resp = client.get("/api/camera/captures")
    assert resp.status_code == 200
    assert any(c["id"] == capture_id for c in resp.json())

    resp = client.get(f"/api/camera/captures/{capture_id}/fits")
    assert resp.status_code == 200
    assert resp.headers["content-type"] in ("application/fits", "application/octet-stream")

    resp = client.get(f"/api/camera/captures/{capture_id}/preview")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"

    resp = client.post("/api/camera/disconnect")
    assert resp.status_code == 200
    assert resp.json()["connected"] is False


def test_unknown_capture_returns_404(client, fake_camera):
    resp = client.get("/api/camera/captures/does-not-exist/fits")
    assert resp.status_code == 404


def test_delete_capture(client, fake_camera):
    client.post("/api/camera/connect")
    capture_id = client.post("/api/camera/capture").json()["id"]

    resp = client.get("/api/camera/captures")
    assert any(c["id"] == capture_id for c in resp.json())

    resp = client.delete(f"/api/camera/captures/{capture_id}")
    assert resp.status_code == 200
    assert resp.json() == {"deleted": capture_id}

    resp = client.get("/api/camera/captures")
    assert not any(c["id"] == capture_id for c in resp.json())

    # Datei ist jetzt weg -> auch Preview/FITS-Download liefern sauber 404
    assert client.get(f"/api/camera/captures/{capture_id}/preview").status_code == 404


def test_delete_unknown_capture_returns_404(client, fake_camera):
    resp = client.delete("/api/camera/captures/does-not-exist")
    assert resp.status_code == 404


def test_solve_capture(client, fake_camera, monkeypatch):
    import backend.app.api.camera as camera_module
    from backend.app.platesolve.astap import SolveResult

    client.post("/api/camera/connect")
    capture_id = client.post("/api/camera/capture").json()["id"]

    monkeypatch.setattr(
        camera_module.astap,
        "solve",
        lambda *a, **kw: SolveResult(
            success=True, ra_hours=5.575, dec_deg=-5.39, rotation_deg=1.5, pixel_scale_arcsec=1.8, message="gelöst"
        ),
    )

    resp = client.post(f"/api/camera/captures/{capture_id}/solve")
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["ra_hours"] == pytest.approx(5.575)
    assert body["dec_deg"] == pytest.approx(-5.39)


def test_solve_capture_failure_is_reported_not_raised(client, fake_camera, monkeypatch):
    import backend.app.api.camera as camera_module
    from backend.app.platesolve.astap import SolveResult

    client.post("/api/camera/connect")
    capture_id = client.post("/api/camera/capture").json()["id"]

    monkeypatch.setattr(
        camera_module.astap,
        "solve",
        lambda *a, **kw: SolveResult(success=False, message="keine Lösung gefunden"),
    )

    resp = client.post(f"/api/camera/captures/{capture_id}/solve")
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert body["ra_hours"] is None


def test_solve_unknown_capture_returns_404(client, fake_camera):
    resp = client.post("/api/camera/captures/does-not-exist/solve")
    assert resp.status_code == 404


def test_live_view_without_connection_fails(client, fake_camera):
    resp = client.get("/api/camera/live")
    assert resp.status_code == 409


def test_live_view_streams_mjpeg_frames(client, monkeypatch, tmp_path):
    import backend.app.api.camera as camera_module

    monkeypatch.setattr(camera_module, "CAPTURES_DIR", tmp_path)
    fake = FakeAsiCamera(max_captures=3)
    fake.connect()
    app.dependency_overrides[get_camera] = lambda: fake
    try:
        resp = client.get("/api/camera/live")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "multipart/x-mixed-replace; boundary=frame"
        # Generator läuft bis FakeAsiCamera.capture() nach 3 Frames abbricht
        # (simuliert Stream-Ende) -> Response muss trotzdem sauber durchlaufen.
        body = resp.content
        assert body.count(b"--frame\r\n") == 3
        assert b"Content-Type: image/jpeg" in body
    finally:
        app.dependency_overrides.pop(get_camera, None)
