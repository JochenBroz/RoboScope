"""Regressionstest für den Concurrency-Bug: senden ("pos") und die
zugehörige Antwort lesen waren früher zwei getrennte Lock-Abschnitte. Bei
echt parallelen Requests (FastAPI bearbeitet Requests aus verschiedenen
Threads, z. B. Status-Polling alle 3s parallel zu einem manuellen Klick)
konnte sich ein anderer Thread dazwischen drängen und die serielle
Verbindung durcheinanderbringen - Symptom im Bugreport: Position blieb
dauerhaft "-".
"""

from __future__ import annotations

import struct
import threading
import time

from backend.app.drivers.mount_exos2 import Exos2Mount


class InterleavingDetectorSerial:
    """Simuliert eine serielle Verbindung mit spürbarer Übertragungszeit und
    schlägt Alarm, wenn ein zweiter write() beginnt, während eine
    Sende-/Empfangs-Transaktion noch nicht mit dem passenden read()
    abgeschlossen wurde."""

    def __init__(self):
        self.is_open = True
        self._busy = False
        self.violation = False

    def write(self, data: bytes) -> int:
        if self._busy:
            self.violation = True
        self._busy = True
        time.sleep(0.02)
        return len(data)

    def read(self, size: int) -> bytes:
        time.sleep(0.02)
        self._busy = False
        return b"\x00" * 5 + struct.pack("<f", 5.0) + struct.pack("<f", 10.0)

    def close(self) -> None:
        self.is_open = False


def test_concurrent_get_position_calls_do_not_interleave():
    mount = Exos2Mount(port="/dev/fake")
    mount._ser = InterleavingDetectorSerial()  # Verbindung simulieren, kein echter Connect nötig

    results: list[tuple] = []

    def worker():
        results.append(mount.get_position())

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert mount._ser.violation is False
    assert all(r == (5.0, 10.0) for r in results)
