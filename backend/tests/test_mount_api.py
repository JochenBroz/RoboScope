"""Tests für die Montierungs-API mit einer Fake-Montierung (keine echte
Hardware/kein Serial-Port nötig).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app.api.mount import get_mount
from backend.app.main import app


class FakeExos2Mount:
    """Erfüllt dieselbe Schnittstelle wie Exos2Mount, ohne Hardware."""

    def clock_state(self):
        return "off", ""

    def __init__(self):
        self._connected = False
        self.handbox_sync = False
        self.site_lon: float | None = None
        self.site_lat: float | None = None
        self._ra = 0.0
        self._dec = 0.0

    def connect(self) -> None:
        self._connected = True
        self.site_lon = 11.0
        self.site_lat = 48.0

    def disconnect(self) -> None:
        self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    def get_position(self):
        return self._ra, self._dec

    @staticmethod
    def validate_coordinates(ra_hours: float, dec_deg: float) -> bool:
        return 0 <= ra_hours <= 24 and -90 <= dec_deg <= 90

    def slew_to(self, ra_hours: float, dec_deg: float) -> None:
        if not self.validate_coordinates(ra_hours, dec_deg):
            raise ValueError(f"RA/DEC außerhalb des gültigen Bereichs: {ra_hours}h, {dec_deg}°")
        self._ra, self._dec = ra_hours, dec_deg

    def stop(self) -> None:
        pass

    def park(self) -> None:
        self._ra, self._dec = 0.0, 90.0

    def sync(self, ra_hours: float, dec_deg: float) -> None:
        self._ra, self._dec = ra_hours, dec_deg

    def move_relative(self, dra_deg: float, ddec_deg: float):
        ra, dec = self._ra, self._dec
        ra_new = (ra * 15 + dra_deg) / 15.0
        dec_new = dec + ddec_deg
        if not self.validate_coordinates(ra_new, dec_new):
            return ra, dec, None, None
        self._ra, self._dec = ra_new, dec_new
        return ra, dec, ra_new, dec_new


@pytest.fixture
def fake_mount():
    fake = FakeExos2Mount()
    app.dependency_overrides[get_mount] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_mount, None)


@pytest.fixture
def client():
    return TestClient(app)


def test_status_disconnected_by_default(client, fake_mount):
    resp = client.get("/api/mount/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["connected"] is False
    assert body["ra_hours"] is None


def test_goto_without_connection_fails(client, fake_mount):
    resp = client.post("/api/mount/goto", json={"ra_hours": 5.0, "dec_deg": 20.0})
    assert resp.status_code == 409


def test_full_cycle(client, fake_mount):
    resp = client.post("/api/mount/connect")
    assert resp.status_code == 200
    body = resp.json()
    assert body["connected"] is True
    assert body["site_longitude_deg"] == 11.0
    assert body["site_latitude_deg"] == 48.0

    resp = client.post("/api/mount/goto", json={"ra_hours": 5.5, "dec_deg": 30.0})
    assert resp.status_code == 200
    assert resp.json()["ra_hours"] == 5.5
    assert resp.json()["dec_deg"] == 30.0

    resp = client.post("/api/mount/stop")
    assert resp.status_code == 200

    resp = client.post("/api/mount/sync", json={"ra_hours": 6.0, "dec_deg": 31.0})
    assert resp.status_code == 200
    assert resp.json()["ra_hours"] == 6.0

    resp = client.post("/api/mount/move", json={"dra_deg": 1.0, "ddec_deg": 0.5})
    assert resp.status_code == 200

    resp = client.post("/api/mount/park")
    assert resp.status_code == 200
    assert resp.json()["dec_deg"] == 90.0

    resp = client.post("/api/mount/disconnect")
    assert resp.status_code == 200
    assert resp.json()["connected"] is False


def test_goto_invalid_coordinates_returns_422(client, fake_mount):
    client.post("/api/mount/connect")
    resp = client.post("/api/mount/goto", json={"ra_hours": 30.0, "dec_deg": 20.0})
    assert resp.status_code == 422
