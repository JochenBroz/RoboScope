"""Regressionstest für den ursprünglichen Concurrency-Bug: bei echt parallelen
Requests (FastAPI bearbeitet Requests aus verschiedenen Threads, z. B.
Status-Polling parallel zu einem manuellen Klick) durften sich Kommandos
nicht auf der seriellen Leitung vermischen.

Seit dem Umbau auf das Push-Modell (siehe mount_exos2.py, basierend auf dem
Referenz-Treiber kneo/indi-bresserexos2) betrifft das nur noch ausgehende
Kommandos (_write_command): get_position() liest nur noch einen vom
Hintergrund-Thread gepflegten Cache und fasst die Hardware gar nicht mehr an,
braucht also auch keine Sperre gegen sie mehr.
"""

from __future__ import annotations

import threading
import time

from backend.app.drivers.mount_exos2 import Exos2Mount


class InterleavingDetectorSerial:
    """Simuliert eine serielle Verbindung mit spürbarer Schreibzeit und
    schlägt Alarm, wenn ein zweiter write() beginnt, während ein vorheriger
    noch nicht abgeschlossen ist."""

    def __init__(self):
        self.is_open = True
        self._busy = False
        self.violation = False
        self.write_count = 0

    def write(self, data: bytes) -> int:
        if self._busy:
            self.violation = True
        self._busy = True
        time.sleep(0.02)
        self.write_count += 1
        self._busy = False
        return len(data)

    def read(self, size: int) -> bytes:
        time.sleep(0.05)
        return b""

    def close(self) -> None:
        self.is_open = False


def test_concurrent_commands_do_not_interleave_on_the_wire():
    mount = Exos2Mount(port="/dev/fake")
    mount._ser = InterleavingDetectorSerial()  # Verbindung simulieren, kein echter Connect nötig

    def worker():
        mount.stop()

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert mount._ser.violation is False
    assert mount._ser.write_count == 6


def test_get_position_never_touches_the_serial_port():
    """get_position() ist jetzt ein reiner Cache-Read - insbesondere darf es
    NICHT (mehr) 0xFF als Anfrage senden (siehe Moduldoc: 0xFF ist eine reine
    Empfangs-Kennung, das Senden killt laut Referenz-Treiber das automatische
    Reporting der Montierung)."""

    class NoWriteAllowedSerial:
        def __init__(self):
            self.is_open = True

        def write(self, data: bytes) -> int:
            raise AssertionError("get_position() darf keine Daten senden")

        def read(self, size: int) -> bytes:
            time.sleep(0.05)
            return b""

        def close(self) -> None:
            self.is_open = False

    mount = Exos2Mount(port="/dev/fake")
    mount._ser = NoWriteAllowedSerial()

    assert mount.get_position() == (None, None)
