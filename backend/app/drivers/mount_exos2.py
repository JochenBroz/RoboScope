"""Ansteuerung der Bresser EXOS II (GoTo) per USB/seriell.

Protokoll und Grundlogik übernommen aus dem ursprünglichen Exos2-Repo
(github.com/JochenBroz/Exos2, exos2.py), auf eine wiederverwendbare
Treiberklasse umgestellt: kein Flask, keine automatische Verbindung beim
Import (`connect()` wird explizit von der API-Schicht aufgerufen).

Koordinatenkonvention (wie im Original): RA in Stunden [0, 24), DEC in
Grad [-90, 90] – Teleskop-Koordinaten, wie sie der GoTo-Controller selbst
zählt (siehe docs/roboscope_algorithm.md für den Unterschied zu realen
RA/DEC).

Port-Auflösung (gleiches Problem wie bei der ASI-Lib: der USB-Seriell-
Gerätename ist plattformabhängig, z. B. /dev/ttyUSB0 unter Linux/Raspberry
Pi, /dev/cu.usbserial-XXXX oder /dev/cu.SLAB_USBtoUART unter macOS). Statt
eines festen Pfads wird bei port=None automatisch die verfügbare serielle
Schnittstelle gesucht (erster Treffer gewinnt), überschreibbar über die
Umgebungsvariable MOUNT_SERIAL_PORT oder config/telescopes.yaml (mount.port).
"""

from __future__ import annotations

import atexit
import logging
import os
import struct
import threading
import time

import numpy as np
import serial
import serial.tools.list_ports

logger = logging.getLogger(__name__)


# macOS listet neben echten USB-Seriell-Adaptern auch jede Menge virtuelle/
# irrelevante "cu."-Geräte (Bluetooth-Kopplungen, den Kernel-Debug-Port
# /dev/cu.debug-console, o.ä.) - "erster Treffer gewinnt" hat in der Praxis
# genau diese ausgewählt statt des echten Adapters. Deshalb: bekannte
# USB-Seriell-Namensmuster bevorzugen, bekannte Nicht-Kandidaten ausschließen.
_PREFERRED_PATTERNS = ("usbserial", "usbmodem", "wchusbserial", "slab_usbtouart", "ftdi", "ttyusb", "ttyacm")
_EXCLUDED_PATTERNS = ("bluetooth", "debug-console")


def _port_text(p) -> str:
    return f"{p.device} {p.description or ''}".lower()


def resolve_port() -> str:
    """Sucht eine serielle USB-Schnittstelle, falls kein Port explizit
    konfiguriert ist. Wirft FileNotFoundError mit einer Anleitung, falls
    nichts gefunden wird.
    """
    env = os.environ.get("MOUNT_SERIAL_PORT")
    if env:
        return env
    ports = list(serial.tools.list_ports.comports())
    if not ports:
        raise FileNotFoundError(
            "Keine serielle Schnittstelle gefunden. Montierung per USB anschließen "
            "und erneut versuchen, oder Port explizit setzen: Umgebungsvariable "
            "MOUNT_SERIAL_PORT oder config/telescopes.yaml (mount.port)."
        )

    preferred = [p for p in ports if any(pat in _port_text(p) for pat in _PREFERRED_PATTERNS)]
    fallback = [p for p in ports if not any(pat in _port_text(p) for pat in _EXCLUDED_PATTERNS)]
    candidates = preferred or fallback or ports
    chosen = candidates[0]

    if len(ports) > 1:
        logger.info(
            "Mehrere serielle Schnittstellen gefunden (%s), verwende %s. Falls das der falsche "
            "Port ist: MOUNT_SERIAL_PORT oder config/telescopes.yaml (mount.port) explizit setzen.",
            ", ".join(p.device for p in ports),
            chosen.device,
        )
    return chosen.device


class Exos2Mount:
    _PREFIX = b"\x55\xaa\x01\x09"
    _CMDS = {
        "null": b"\x00",
        "east": b"\x01",
        "west": b"\x02",
        "north": b"\x04",
        "south": b"\x08",
        "stop": b"\x1d",
        "park": b"\x1e",
        "site": b"\x1f",
        "disc": b"\x22",
        "goto": b"\x23",
        "sync": b"\x24",
        "set_site": b"\x25",
        "set_data": b"\x26",
        "pos": b"\xff",
    }

    def __init__(
        self,
        port: str | None = None,
        baudrate: int = 9600,
        timeout: float = 3.0,
        boot_delay: float = 2.0,
    ):
        self._port = port
        self._baudrate = baudrate
        self._timeout = timeout
        self._boot_delay = boot_delay
        self._ser: serial.Serial | None = None
        self._lock = threading.Lock()
        self.site_lon: float | None = None
        self.site_lat: float | None = None

    # -- Verbindung -------------------------------------------------------
    def connect(self) -> None:
        port = self._port or resolve_port()
        self._ser = serial.Serial(port, self._baudrate, timeout=self._timeout)
        # Viele USB-Seriell-Chips (CH340, CP210x, Arduino-kompatible Boards)
        # toggeln DTR beim Öffnen des Ports, was einen Reset der angeschlossenen
        # Elektronik auslöst. Ohne kurze Wartezeit kommt die erste Anfrage
        # (site) oft, bevor die Montierung wieder hochgefahren/bereit ist -
        # Symptom: Verbindung "klappt" (kein Fehler), aber Site LON/LAT
        # bleiben None. Deshalb kurz warten und bei Bedarf einmal erneut
        # versuchen, bevor wir aufgeben.
        time.sleep(self._boot_delay)
        self.site_lon, self.site_lat = self._query_float("site")
        if self.site_lon is None or self.site_lat is None:
            logger.warning("Keine Antwort auf Site-Abfrage direkt nach Verbindungsaufbau, versuche erneut...")
            time.sleep(1.0)
            self.site_lon, self.site_lat = self._query_float("site")
        logger.info("Mount verbunden (%s): Site LON=%s LAT=%s", port, self.site_lon, self.site_lat)
        atexit.register(self.disconnect)

    def disconnect(self) -> None:
        if self._ser is None:
            return
        try:
            self._write_command("disc")
        except Exception as exc:
            # Abschiedskommando ist best effort - wenn die Verbindung eh
            # schon tot ist, soll disconnect() trotzdem sauber durchlaufen
            # statt eine kaputte Verbindung endlos am Leben zu halten.
            logger.warning("Fehler beim Trennen (ignoriert): %s", exc)
        finally:
            try:
                self._ser.close()
            except Exception:
                pass
            self._ser = None

    @property
    def is_connected(self) -> bool:
        return self._ser is not None and self._ser.is_open

    # -- Low-Level ----------------------------------------------------------
    def _handle_io_error(self, exc: Exception) -> None:
        logger.error("Serielle Verbindung zur Montierung verloren: %s", exc)
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
        self._ser = None

    def _send(self, cmd: str, arg1: bytes, arg2: bytes) -> None:
        """Reines Senden, OHNE Lock - Aufrufer muss self._lock bereits halten."""
        command = self._PREFIX + self._CMDS[cmd] + arg1 + arg2
        logger.debug('Sende Kommando "%s": %s', cmd, command.hex())
        self._ser.write(command)

    def _write_command(self, cmd: str, arg1: bytes = b"\x00\x00\x00\x00", arg2: bytes = b"\x00\x00\x00\x00") -> None:
        """Fire-and-forget-Kommando (goto/sync/stop/park/disc) - erwartet
        keine Antwort. Läuft trotzdem unter Lock, damit es nicht mitten in
        die Sende-/Empfangs-Transaktion eines gleichzeitigen _query_float()
        (z. B. eines parallelen Status-Pollings) hineinplatzt."""
        if self._ser is None:
            raise RuntimeError("Montierung nicht verbunden")
        try:
            with self._lock:
                self._send(cmd, arg1, arg2)
        except Exception as exc:
            self._handle_io_error(exc)
            raise

    def _write_float_command(self, cmd: str, arg1: float, arg2: float) -> None:
        self._write_command(cmd, struct.pack("<f", arg1), struct.pack("<f", arg2))

    def _query_float(
        self, cmd: str, arg1: bytes = b"\x00\x00\x00\x00", arg2: bytes = b"\x00\x00\x00\x00"
    ) -> tuple[float | None, float | None]:
        """Sendet ein Kommando und liest die zugehörige 13-Byte-Antwort -
        Senden und Empfangen ATOMAR unter demselben Lock.

        Wichtig: früher waren Senden und Empfangen zwei getrennte Lock-
        Abschnitte. Bei gleichzeitigen Requests (Status-Polling alle 3s
        parallel zu manuellen GoTo/Sync/Stop-Klicks - FastAPI bearbeitet
        Requests aus verschiedenen Threads echt parallel) konnte sich ein
        anderer Thread zwischen "pos" senden und die Antwort lesen
        drängeln und die serielle Verbindung durcheinanderbringen. Symptom
        im Bugreport: Position blieb dauerhaft "-", nur während des
        Park-Slews kamen (zufällig passende) Updates durch.
        """
        if self._ser is None:
            raise RuntimeError("Montierung nicht verbunden")
        try:
            with self._lock:
                self._send(cmd, arg1, arg2)
                data = self._ser.read(13)
        except Exception as exc:
            self._handle_io_error(exc)
            raise
        if len(data) == 13:
            val1 = struct.unpack("<f", data[-8:-4])[0]
            val2 = struct.unpack("<f", data[-4:])[0]
            return val1, val2
        return None, None

    # -- Öffentliche API ------------------------------------------------------
    def get_position(self) -> tuple[float | None, float | None]:
        """Aktuelle Teleskop-Position (RA in Stunden, DEC in Grad)."""
        return self._query_float("pos")

    def slew_to(self, ra_hours: float, dec_deg: float) -> None:
        """Fährt die angegebene Teleskop-RA/DEC-Position an (GoTo)."""
        if not self.validate_coordinates(ra_hours, dec_deg):
            raise ValueError(f"RA/DEC außerhalb des gültigen Bereichs: {ra_hours}h, {dec_deg}°")
        self._write_float_command("goto", ra_hours, dec_deg)

    def stop(self) -> None:
        self._write_command("stop")

    def park(self) -> None:
        self._write_command("park")

    def sync(self, ra_hours: float, dec_deg: float) -> None:
        """Setzt die aktuelle Teleskopposition auf die angegebene RA/DEC
        (z. B. zur manuellen Erstausrichtung)."""
        self._write_float_command("sync", ra_hours, dec_deg)

    def move_relative(self, dra_deg: float, ddec_deg: float):
        """Bewegt relativ zur aktuellen Position (kleine Korrektur-Slews)."""
        ra, dec = self.get_position()
        if ra is None or dec is None:
            return None, None, None, None
        ra_new, dec_new = self._add_angles(ra, dec, dra_deg, ddec_deg)
        if not self.validate_coordinates(ra_new, dec_new):
            return ra, dec, None, None
        self.slew_to(ra_new, dec_new)
        return ra, dec, ra_new, dec_new

    @staticmethod
    def _add_angles(ra_hours: float, dec_deg: float, dra_deg: float, ddec_deg: float):
        """Addiert einen kartesischen Winkel-Offset unter Berücksichtigung der
        Kugelgeometrie (statt DEC einfach linear zu addieren)."""
        ra = ra_hours * 15 + dra_deg
        dec = dec_deg + ddec_deg
        ra_rad = ra / 180.0 * np.pi
        dec_rad = dec / 180.0 * np.pi
        x = np.sin(ra_rad) * np.cos(dec_rad)
        y = np.cos(ra_rad) * np.cos(dec_rad)
        z = np.sin(dec_rad)
        rho = np.sqrt(x * x + y * y)
        dec_new = np.arctan2(z, rho) / np.pi * 180.0
        ra_new = np.arctan2(x, y) / np.pi * 180.0 / 15.0 % 24.0
        return ra_new, dec_new

    @staticmethod
    def validate_coordinates(ra_hours: float, dec_deg: float) -> bool:
        return 0 <= ra_hours <= 24 and -90 <= dec_deg <= 90
