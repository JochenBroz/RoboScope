"""Regressionstest: ein I/O-Fehler auf der seriellen Verbindung (z. B. USB-
Adapter beim falschen Port, Kabel gezogen) hat den Treiber in einem kaputten
Zustand hinterlassen ('Bad file descriptor' bei jedem Folgeaufruf, auch bei
disconnect()) statt sauber auf "getrennt" zurückzufallen.
"""

from __future__ import annotations

from backend.app.drivers.mount_exos2 import Exos2Mount


class FailingSerial:
    """Simuliert eine serielle Verbindung, die beim Schreiben/Lesen einen
    OS-Fehler wirft (wie das reale 'Bad file descriptor' aus dem Bugreport)."""

    def __init__(self):
        self.is_open = True
        self.closed = False

    def write(self, data: bytes) -> int:
        raise OSError(9, "Bad file descriptor")

    def read(self, size: int) -> bytes:
        raise OSError(9, "Bad file descriptor")

    def close(self) -> None:
        self.closed = True
        self.is_open = False


def _connected_mount_with_failing_serial() -> Exos2Mount:
    mount = Exos2Mount(port="/dev/fake")
    mount._ser = FailingSerial()  # Verbindung simulieren, ohne echten Connect-Handshake
    return mount


def test_io_error_marks_mount_as_disconnected():
    mount = _connected_mount_with_failing_serial()
    assert mount.is_connected is True

    # get_position() liest seit dem Umbau auf das Push-Modell nur noch einen
    # Cache und rührt die Hardware gar nicht mehr an - der I/O-Fehler zeigt
    # sich also beim nächsten ausgehenden Kommando (write), nicht mehr beim
    # (inzwischen entfallenen) synchronen Read einer Positionsabfrage.
    try:
        mount.stop()
    except Exception:
        pass  # der Fehler selbst wird erwartet, uns interessiert der Folgezustand

    assert mount.is_connected is False


def test_disconnect_after_io_error_does_not_raise():
    mount = _connected_mount_with_failing_serial()
    try:
        mount.stop()
    except Exception:
        pass

    # Darf nicht erneut crashen, obwohl die Verbindung schon tot ist.
    mount.disconnect()
    assert mount.is_connected is False


def test_commands_on_never_connected_mount_raise_runtime_error():
    mount = Exos2Mount(port="/dev/fake")
    try:
        mount.stop()
        raised = False
    except RuntimeError:
        raised = True
    assert raised
