"""Handbox-Firmware K4b: Statusabfrage 0x27, GoTo mit Ende, geprüfter Sync und
die darauf aufbauenden Endpunkte. Eine nachgebildete Handbox hängt am echten
Treiber (nur serial.Serial ist ersetzt)."""

from __future__ import annotations

import struct
import threading
import time

import pytest
from astropy.time import Time
from fastapi.testclient import TestClient

import backend.app.api.camera as camera_module
import backend.app.api.goto as goto_module
from backend.app.api.camera import get_camera
from backend.app.api.mount import get_mount
from backend.app.astro.coordinates import j2000_to_date
from backend.app.drivers import mount_exos2
from backend.app.drivers.mount_exos2 import Exos2Mount, HandboxError
from backend.app.main import app
from backend.app.platesolve.astap import SolveResult

from .test_camera_api import FakeAsiCamera

HEADER = b"\x55\xaa\x01\x09"


class Handbox:
    """Serielle Schnittstelle mit einer Handbox dahinter. Die Montierung steht
    um `error` (Grad in RA und DEC) neben dem Ziel, bis ein Sync sie korrigiert."""

    def __init__(self, version=2, error=(0.5, -0.3)):
        self.version, self.error, self.offset = version, error, (0.0, 0.0)
        self.is_open, self.state, self.polls_left = True, 0, 0
        self.reported = (12.0, 40.0)
        self.arrive_state, self.reject_syncs, self.drop_gotos, self.after_sync_state = 2, 0, 0, None
        self.received, self._out, self._lock = [], bytearray(), threading.Lock()

    @property
    def real(self):
        """wirkliche Rohrrichtung (Datum von heute)"""
        return (
            self.reported[0] + (self.error[0] - self.offset[0]) / 15.0,
            self.reported[1] + self.error[1] - self.offset[1],
        )

    def _send(self, body: bytes):
        self._out += HEADER + body

    def write(self, data: bytes) -> int:
        with self._lock:
            assert data[:4] == HEADER
            cmd, a, b = data[4], *struct.unpack("<ff", data[5:13])
            self.received.append((cmd, a, b))
            if cmd == 0x1F:
                self._send(b"\xfe" + struct.pack("<ff", 10.0, 48.0))
            elif cmd == 0x23:
                if self.drop_gotos:
                    self.drop_gotos -= 1
                else:
                    self.state, self.polls_left, self.goal = 1, 2, (a, b)
            elif cmd == 0x24:
                if self.reject_syncs:
                    self.reject_syncs -= 1
                elif self.state == 2:
                    self.offset = self.error
                    self.reported = (a, b)
                    if self.after_sync_state is not None:
                        self.state = self.after_sync_state
            elif cmd == 0x27 and self.version:
                if self.state == 1:
                    self.polls_left -= 1
                    if self.polls_left < 0:
                        self.state, self.reported = self.arrive_state, self.goal
                body = bytes([0xFD, self.state, 0, 0, 0, 0, 1, self.version])
                self._send(body + bytes([sum(body) & 0xFF]))
        return len(data)

    def read(self, size: int) -> bytes:
        time.sleep(0.005)
        with self._lock:
            self._send(b"\xff" + struct.pack("<ff", *self.reported))
            out, self._out = bytes(self._out), bytearray()
        return out

    def close(self):
        self.is_open = False

    def count(self, cmd):
        return sum(1 for c, _, _ in self.received if c == cmd)


@pytest.fixture
def connect(monkeypatch):
    mounts = []

    def _connect(**kw):
        box = Handbox(**kw)
        monkeypatch.setattr(mount_exos2.serial, "Serial", lambda *a, **k: box)
        mount = Exos2Mount(port="/dev/fake", boot_delay=0.0)
        mount._command_gap, mount._status_timeout = 0.01, 0.2
        mount.connect()
        mounts.append(mount)
        return mount, box

    yield _connect
    for m in mounts:
        m.disconnect()


@pytest.mark.parametrize("version, expected", [(2, True), (1, False), (0, False)])
def test_firmware_is_detected(connect, version, expected):
    mount, box = connect(version=version)
    assert mount.handbox_sync is expected
    if version == 0:  # Original: danach wieder ein gültiger Befehl, sonst schweigt es
        assert box.received[-1][0] == 0x1F


def test_goto_waits_for_tracking(connect):
    mount, box = connect()
    mount.goto_and_wait(5.0, 20.0, poll_interval_s=0.03)
    assert box.state == 2 and mount.get_position() == pytest.approx((5.0, 20.0))
    assert box.count(0x23) == 1


def test_lost_goto_is_sent_again(connect):
    mount, box = connect()
    box.drop_gotos = 1
    mount.goto_and_wait(5.0, 20.0, poll_interval_s=0.03)
    assert box.count(0x23) == 2
    box.drop_gotos, box.state = 2, 0
    with pytest.raises(HandboxError):
        mount.goto_and_wait(7.0, 20.0, poll_interval_s=0.03)


@pytest.mark.parametrize("state, text", [(0, "steht"), (6, "Horizont"), (7, "keine Montierung")])
def test_goto_reports_failure(connect, state, text):
    mount, box = connect()
    box.arrive_state = state
    with pytest.raises(HandboxError, match=text):
        mount.goto_and_wait(5.0, 20.0, poll_interval_s=0.03)


def test_goto_timeout_and_silent_handbox(connect):
    mount, box = connect()
    with pytest.raises(HandboxError, match="nicht beendet"):
        mount.goto_and_wait(5.0, 20.0, timeout_s=0.02, poll_interval_s=0.03)
    box.version = 0
    with pytest.raises(HandboxError, match="antwortet nicht"):
        mount.goto_and_wait(5.0, 20.0, poll_interval_s=0.03)


def test_sync_accepted_rejected_and_not_tracking(connect):
    mount, box = connect()
    with pytest.raises(HandboxError, match="Nachführung"):
        mount.sync_checked(5.0, 20.0)
    assert box.count(0x24) == 0
    mount.goto_and_wait(5.0, 20.0, poll_interval_s=0.03)
    box.reject_syncs = 1
    assert mount.sync_checked(5.1, 20.5, timeout_s=0.5) is False
    assert mount.sync_checked(5.1, 20.5, timeout_s=0.5) is True
    box.after_sync_state = 0  # hält am Meridian an
    with pytest.raises(HandboxError, match="Meridian"):
        mount.sync_checked(5.2, 20.5, timeout_s=0.5)


# --- Endpunkte ----------------------------------------------------------------


@pytest.fixture
def setup(connect, monkeypatch, tmp_path):
    mount, box = connect()
    camera = FakeAsiCamera()
    camera.connect()
    app.dependency_overrides[get_mount] = lambda: mount
    app.dependency_overrides[get_camera] = lambda: camera
    monkeypatch.setattr(goto_module, "_HANDBOX_SETTLE_S", 0.0)
    monkeypatch.setattr(camera_module, "CAPTURES_DIR", tmp_path)
    original = Exos2Mount.goto_and_wait
    monkeypatch.setattr(Exos2Mount, "goto_and_wait", lambda self, ra, dec: original(self, ra, dec, poll_interval_s=0.03))

    def solve(_capture_id):
        """Bildmitte in J2000: wirkliche Richtung der Handbox zurückgerechnet"""
        ra, dec = box.real
        ra0, dec0 = ra, dec
        for _ in range(4):
            r, d = j2000_to_date(ra0, dec0, Time.now())
            ra0, dec0 = ra0 + ra - r, dec0 + dec - d
        return SolveResult(success=True, ra_hours=ra0, dec_deg=dec0, rotation_deg=0.0, pixel_scale_arcsec=1.0, message="")

    monkeypatch.setattr(goto_module, "_do_solve", solve)
    monkeypatch.setattr(camera_module, "_do_solve", solve)
    yield TestClient(app), box, mount
    app.dependency_overrides.clear()


TARGET = {"ra_hours": 16.695, "dec_deg": 36.46}


def test_target_sends_coordinates_of_date_without_calibration(setup, monkeypatch):
    client, box, _ = setup
    monkeypatch.setattr(goto_module, "_load_calibration", lambda: pytest.fail("Kalibriermodell benutzt"))
    r = client.post("/api/goto/target", json=TARGET)
    assert r.status_code == 200, r.text
    ra, dec = next((a, b) for c, a, b in box.received if c == 0x23)
    assert (ra, dec) == pytest.approx(j2000_to_date(16.695, 36.46, Time.now()), abs=1e-4)
    assert abs(ra - 16.695) > 0.01  # wirklich umgerechnet
    assert r.json()["handbox_sync"] is True and r.json()["calibration_fitted_at_utc"] is None


def test_target_below_horizon_is_an_error(setup):
    client, box, _ = setup
    box.arrive_state = 6
    r = client.post("/api/goto/target", json=TARGET)
    assert r.status_code == 422 and "Horizont" in r.json()["detail"]


def test_center_syncs_and_converges(setup):
    client, box, _ = setup
    assert client.post("/api/goto/target", json=TARGET).status_code == 200
    body = client.post("/api/goto/center", json=TARGET).json()
    assert body["converged"] is True, body
    assert [s["sync_accepted"] for s in body["steps"]] == [True, True]
    assert body["steps"][0]["residual_arcsec"] > 1000 and body["final_residual_arcsec"] < 5
    assert box.count(0x24) == 2


def test_center_continues_after_rejected_sync(setup):
    client, box, mount = setup
    client.post("/api/goto/target", json=TARGET)
    box.reject_syncs = 1
    original = Exos2Mount.sync_checked
    mount.sync_checked = lambda ra, dec: original(mount, ra, dec, timeout_s=0.3)
    body = client.post("/api/goto/center", json=TARGET).json()
    assert [s["sync_accepted"] for s in body["steps"]] == [False, True, True]
    assert body["converged"] is True


def test_center_without_tracking_reports_reason(setup):
    client, _, _ = setup
    body = client.post("/api/goto/center", json=TARGET).json()
    assert body["converged"] is False and "Nachführung" in body["message"]


def test_solve_syncs_only_if_mount_has_not_moved(setup, monkeypatch):
    client, box, _ = setup
    client.post("/api/goto/target", json=TARGET)
    capture_age_limit = camera_module._SYNC_MAX_AGE_S
    monkeypatch.setattr(camera_module, "_SYNC_MAX_AGE_S", 1e12)  # FakeAsiCamera: feste Aufnahmezeit
    capture = client.post("/api/camera/capture").json()
    assert capture["handbox_sync"] is True
    r = client.post(f"/api/camera/captures/{capture['id']}/solve").json()
    assert r["sync_accepted"] is True and box.count(0x24) == 1
    # Die gemeldete Position hat sich durch den Sync geändert: alte Aufnahme nicht noch einmal senden
    r = client.post(f"/api/camera/captures/{capture['id']}/solve").json()
    assert r["sync_accepted"] is None and "nicht mehr" in r["sync_message"] and box.count(0x24) == 1
    # Zu alte Aufnahme
    monkeypatch.setattr(camera_module, "_SYNC_MAX_AGE_S", capture_age_limit)
    r = client.post(f"/api/camera/captures/{capture['id']}/solve").json()
    assert r["sync_accepted"] is None and "zu alt" in r["sync_message"] and box.count(0x24) == 1


def test_handbox_captures_are_no_calibration_samples(setup):
    client, _, _ = setup
    client.post("/api/goto/target", json=TARGET)
    client.post("/api/camera/capture")
    assert client.get("/api/calibration/samples").json() == []
