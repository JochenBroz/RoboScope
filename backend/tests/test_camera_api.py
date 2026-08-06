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

    def __init__(self):
        self._connected = False
        self.gain = 250
        self.exposure_s = 2.0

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
