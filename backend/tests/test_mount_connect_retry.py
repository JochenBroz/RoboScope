"""Regressionstest: nach Verbindungsaufbau blieb Site LON/LAT None, weil die
erste Anfrage kam, bevor die Montierung (nach einem DTR-Reset des USB-
Seriell-Chips) wieder bereit war und Daten sendete. connect() muss das per
Wartezeit + einem Retry der Site-Abfrage auffangen.

Seit dem Umbau auf das Push-Modell (siehe mount_exos2.py, basierend auf dem
Referenz-Treiber kneo/indi-bresserexos2) meldet die Montierung ihren Standort
nicht mehr als synchrone Antwort auf eine Anfrage, sondern der Hintergrund-
Thread liest fortlaufend vom Port und parst 13-Byte-Frames mit Report-ID
0xFE (Standort). Die Fakes hier müssen also echte, headerkonforme Frames
liefern statt einer rohen Zahlen-Antwort.
"""

from __future__ import annotations

import struct

import pytest

from backend.app.drivers import mount_exos2
from backend.app.drivers.mount_exos2 import Exos2Mount


def _site_frame(lon: float, lat: float) -> bytes:
    return (
        Exos2Mount._HEADER
        + bytes([Exos2Mount._REPORT_SITE_LOCATION])
        + struct.pack("<f", lon)
        + struct.pack("<f", lat)
    )


class FakeSerialRetrySite:
    """Liefert auf die ersten paar Leseversuche nichts (Montierung sendet noch
    nichts, wie direkt nach einem DTR-Reset), danach fortlaufend eine gültige
    Standort-Meldung."""

    def __init__(self, *args, **kwargs):
        self.is_open = True
        self._read_calls = 0
        self._reads_before_response = 3

    def write(self, data: bytes) -> int:
        return len(data)

    def read(self, size: int) -> bytes:
        self._read_calls += 1
        if self._read_calls <= self._reads_before_response:
            return b""
        return _site_frame(11.5, 48.2)

    def close(self) -> None:
        self.is_open = False


def test_connect_retries_site_query_if_first_response_empty(monkeypatch):
    monkeypatch.setattr(mount_exos2.serial, "Serial", lambda *a, **kw: FakeSerialRetrySite())
    monkeypatch.setattr(mount_exos2.time, "sleep", lambda *_: None)  # boot_delay nicht wirklich abwarten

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
    # Das Warten auf die Standort-Meldung nutzt ein echtes threading.Event
    # (nicht time.sleep) - für den "nie bereit"-Fall hier stark verkürzen,
    # damit der Test nicht mehrere Sekunden lang real wartet.
    mount._site_wait_timeout = 0.05
    mount.connect()  # darf nicht werfen

    assert mount.is_connected is True
    assert mount.site_lon is None
    assert mount.site_lat is None
