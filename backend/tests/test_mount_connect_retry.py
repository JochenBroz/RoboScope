"""Regressionstest: nach Verbindungsaufbau blieb Site LON/LAT None, weil
die erste Anfrage kam, bevor die Montierung (nach einem DTR-Reset des
USB-Seriell-Chips) wieder bereit war. connect() muss das per Wartezeit +
einem Retry der Site-Abfrage auffangen.
"""

from __future__ import annotations

import struct

import pytest

from backend.app.drivers import mount_exos2
from backend.app.drivers.mount_exos2 import Exos2Mount


class FakeSerialRetrySite:
    """Antwortet auf den ersten Read leer (Montierung noch nicht bereit),
    danach mit einer gültigen Site-Antwort."""

    def __init__(self, *args, **kwargs):
        self.is_open = True
        self._read_calls = 0

    def write(self, data: bytes) -> int:
        return len(data)

    def read(self, size: int) -> bytes:
        self._read_calls += 1
        if self._read_calls == 1:
            return b""
        return b"\x00" * 5 + struct.pack("<f", 11.5) + struct.pack("<f", 48.2)

    def close(self) -> None:
        self.is_open = False


def test_connect_retries_site_query_if_first_response_empty(monkeypatch):
    monkeypatch.setattr(mount_exos2.serial, "Serial", lambda *a, **kw: FakeSerialRetrySite())
    monkeypatch.setattr(mount_exos2.time, "sleep", lambda *_: None)  # Tests nicht wirklich warten lassen

    mount = Exos2Mount(port="/dev/fake")
    mount.connect()

    assert mount.site_lon == pytest.approx(11.5)
    assert mount.site_lat == pytest.approx(48.2)


class FakeSerialNeverReady:
    """Antwortet nie gültig - connect() darf trotzdem nicht crashen, nur
    site_lon/site_lat bleiben None."""

    def __init__(self, *args, **kwargs):
        self.is_open = True

    def write(self, data: bytes) -> int:
        return len(data)

    def read(self, size: int) -> bytes:
        return b""

    def close(self) -> None:
        self.is_open = False


def test_connect_gives_up_gracefully_if_mount_never_responds(monkeypatch):
    monkeypatch.setattr(mount_exos2.serial, "Serial", lambda *a, **kw: FakeSerialNeverReady())
    monkeypatch.setattr(mount_exos2.time, "sleep", lambda *_: None)

    mount = Exos2Mount(port="/dev/fake")
    mount.connect()  # darf nicht werfen

    assert mount.is_connected is True
    assert mount.site_lon is None
    assert mount.site_lat is None
