"""Uhr der Handbox: Prüfung an der Sternzeit in Grundstellung, Sperre, Stellen"""

from __future__ import annotations

import struct
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app.api.mount import get_mount
from backend.app.config import SiteConfig
from backend.app.drivers import mount_exos2
from backend.app.drivers.mount_exos2 import Exos2Mount, HandboxError
from backend.app.limits import LimitError, sidereal_hours
from backend.app.main import app

from .test_handbox_sync import Handbox

SITE = SiteConfig(latitude_deg=50.0, longitude_deg=8.0)


class ClockBox(Handbox):
    """Handbox mit eigener Uhr, eigenem Standort und Sommerzeitschalter; startet in Grundstellung"""

    def __init__(self, slow_h=0.0, dst=False, home=True, side=6.0, **kw):
        super().__init__(**kw)
        self.shift, self.lon, self.lat, self.dst = timedelta(hours=-slow_h), 8.0, 50.0, dst
        self.side = side  # Stundenwinkel in Grundstellung: -6 h oder +6 h
        self.home, self.drop_clock, self.pc_site, self.reported_dec = home, 0, (0.0, 0.0), 90.0

    def lst(self):
        return sidereal_hours(datetime.now(timezone.utc) + self.shift, self.lon)

    def write(self, data):
        cmd = data[4]
        if cmd == 0x26:
            with self._lock:
                self.received.append((cmd, 0, 0))
                if self.drop_clock:
                    self.drop_clock -= 1
                    return len(data)
                c, y, mo, d, h, mi, s, z = data[5:13]
                ut = datetime(c * 100 + y, mo, d, h, mi, s, tzinfo=timezone.utc) - timedelta(hours=z - 12 + self.dst)
                self.shift = ut - datetime.now(timezone.utc)
            return len(data)
        if cmd == 0x25:
            with self._lock:
                self.lon, self.lat = self.pc_site = struct.unpack("<ff", data[5:13])
                self.received.append((cmd, *self.pc_site))
            return len(data)
        if cmd == 0x1F:
            with self._lock:
                self.received.append((cmd, 0, 0))
                self._send(b"\xfe" + struct.pack("<ff", *self.pc_site))
            return len(data)
        if cmd == 0x23:
            self.home, self.reported = False, (12.0, 40.0)
        if cmd == 0x1E:
            self.home, self.state = True, 5
        return super().write(data)

    def read(self, size):
        if self.home:
            self.reported = ((self.lst() + self.side) % 24.0, self.reported_dec)
        return super().read(size)


@pytest.fixture
def connect(monkeypatch):
    mounts = []

    def _connect(**kw):
        box = ClockBox(**kw)
        monkeypatch.setattr(mount_exos2.serial, "Serial", lambda *a, **k: box)
        mount = Exos2Mount(port="/dev/fake", boot_delay=0.0, site=SITE)
        mount._command_gap, mount._status_timeout, mount._clock_wait_s = 0.01, 0.2, 0.5
        mount.connect()
        mounts.append(mount)
        return mount, box

    yield _connect
    for m in mounts:
        m.disconnect()


@pytest.mark.parametrize("side", [6.0, -6.0])
def test_right_clock_may_slew(connect, side):
    mount, box = connect(slow_h=0.03, side=side)  # knapp 2 min
    assert mount.clock_state()[0] == "ok"
    mount.goto_and_wait(5.0, 20.0, poll_interval_s=0.03)
    mount.slew_to(6.0, 20.0)  # unterwegs gilt die Messung weiter
    assert box.count(0x23) == 2


@pytest.mark.parametrize("slow_h, text", [(7.2, "Stunden"), (-0.5, "vor"), (0.53, "32 min nach")])
def test_wrong_clock_blocks_slews_only(connect, slow_h, text):
    mount, box = connect(slow_h=slow_h)
    state, message = mount.clock_state()
    assert state == "wrong" and text in message
    with pytest.raises(LimitError, match="Uhr"):
        mount.slew_to(5.0, 20.0)
    with pytest.raises(LimitError):
        mount.confirm_clock()
    assert box.count(0x23) == 0
    mount.stop()
    mount.park()
    assert box.count(0x1D) and box.count(0x1E) == 1


@pytest.mark.parametrize("dst, dropped", [(False, 0), (True, 0), (False, 1), (False, 2)])
def test_set_clock_and_site(connect, dst, dropped):
    mount, box = connect(slow_h=7.2, dst=dst)
    box.lon, box.drop_clock = 102.8, dropped
    mount.set_clock_and_site()
    assert mount.clock_state()[0] == "ok" and abs(mount.clock_offset_h) < 5 / 3600
    assert (box.lon, box.lat) == pytest.approx((8.0, 50.0))
    mount.goto_and_wait(5.0, 20.0, poll_interval_s=0.03)
    with pytest.raises(HandboxError, match="Grundstellung"):
        mount.set_clock_and_site()


def test_unknown_away_from_home(connect):
    mount, box = connect(home=False)
    assert mount.clock_state()[0] == "unknown"
    with pytest.raises(LimitError, match="Parken"):
        mount.slew_to(5.0, 20.0)
    mount.confirm_clock()
    assert mount.clock_state()[0] == "confirmed"
    mount.slew_to(5.0, 20.0)
    box.shift = timedelta(hours=-3)
    mount.park()  # jetzt messbar: Messung geht vor Bestätigung
    time.sleep(0.2)
    assert mount.clock_state()[0] == "wrong"


def test_restarted_handbox_is_noticed(connect):
    mount, box = connect()
    mount.goto_and_wait(5.0, 20.0, poll_interval_s=0.03)
    box.home, box.state, box.shift = True, 0, timedelta(hours=-7)
    time.sleep(0.05)
    with pytest.raises(LimitError, match="Uhr"):
        mount.slew_to(5.0, 20.0)


def test_target_at_the_pole_is_not_home(connect):
    mount, _ = connect()
    mount.goto_and_wait(5.0, 90.0, poll_interval_s=0.03)
    mount.slew_to(6.0, 20.0)
    assert mount.clock_state()[0] == "ok"


def test_stop_during_clock_check_wins(connect):
    mount, box = connect()
    mount._clock_wait_s, mount._command_gap = 0.5, 0.2
    mount._clock_measured_at = -100.0
    mount._at_home = False
    errors = []

    def go():
        try:
            mount.slew_to(5.0, 20.0)
        except HandboxError as exc:
            errors.append(exc)

    t = threading.Thread(target=go)
    t.start()
    time.sleep(0.05)
    mount._interrupt("stop")
    t.join()
    assert errors and box.count(0x23) == 0


def test_other_firmware_is_not_checked(connect):
    mount, _ = connect(version=1, slow_h=7)
    assert mount.clock_state() == ("off", "")
    mount.slew_to(5.0, 20.0)


def test_clock_api(connect):
    mount, box = connect(slow_h=7.2)
    app.dependency_overrides[get_mount] = lambda: mount
    try:
        client = TestClient(app)
        assert client.get("/api/mount/status").json()["clock_state"] == "wrong"
        assert client.post("/api/mount/clock/confirm").status_code == 409
        for path in ("/api/mount/goto", "/api/goto/target"):
            r = client.post(path, json={"ra_hours": 5.0, "dec_deg": 20.0})
            assert r.status_code == 422 and "Uhr" in r.json()["detail"]
        assert client.post("/api/mount/clock/set").json()["clock_state"] == "ok"
        assert client.post("/api/mount/goto", json={"ra_hours": 5.0, "dec_deg": 20.0}).status_code == 200
        assert client.post("/api/mount/clock/set").status_code == 409
    finally:
        app.dependency_overrides.clear()
