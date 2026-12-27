"""Ansteuerung der Bresser EXOS II (GoTo) per USB/seriell.

Protokoll-Grundlage: das ursprüngliche Exos2-Repo (github.com/JochenBroz/Exos2,
exos2.py) UND der Referenz-INDI-Treiber github.com/kneo/indi-bresserexos2
(SerialCommand.hpp/.cpp, SerialCommandTransceiver.hpp), der das Protokoll per
Sniffing reverse-engineered hat.

Wichtige Erkenntnis aus dem Referenz-Treiber, die unsere erste Portierung
falsch gemacht hat: Die Montierung kennt KEIN "gib mir deine Position"-
Kommando. 0xFF ist ausschließlich die Kennung, mit der die Montierung von
sich aus etwa einmal pro Sekunde ihre aktuelle Position meldet (Push, kein
Request/Response). Ebenso ist 0xFE die Kennung, mit der (nach einer
Standort-Anfrage) der Standort gemeldet wird. Beides sind reine
Empfangs-IDs - sie an die Montierung zu SENDEN ist ein ungültiges Kommando.
Und laut Referenz-Treiber-Doku gilt: "If an invalid command is issued the
telescope controller stops reporting its status, until another valid
command is issued." Unser ursprüngliches get_position() sendete genau
dieses 0xFF als Anfrage - was das automatische Reporting der Montierung
vermutlich bei jedem Aufruf zum Erliegen brachte. Symptom im Betrieb:
Positionsanzeige blieb dauerhaft leer, nur rund um andere (gültige) Befehle
wie park() kamen zufällig Updates durch.

Architektur hier entsprechend an den Referenz-Treiber angelehnt: ein
Hintergrund-Thread liest fortlaufend vom seriellen Port, sucht im Puffer
nach dem 4-Byte-Header und parst vollständige 13-Byte-Frames. Je nach
Kennung (Byte 4) wird der aktuelle Positions- bzw. Standort-Cache
aktualisiert. get_position() liefert nur noch den zuletzt empfangenen,
gecachten Wert - kein Senden mehr nötig oder erlaubt. Ausgehende Befehle
(goto/sync/stop/park/site-Anfrage/disc) bleiben Fire-and-Forget, wie im
Referenz-Treiber auch (dort gibt es keine synchrone Read-Erwartung nach dem
Senden).

Koordinatenkonvention (wie im Original): RA in Stunden [0, 24), DEC in
Grad [-90, 90] – Teleskop-Koordinaten, wie sie der GoTo-Controller selbst
zählt (siehe docs/roboscope_algorithm.md für den Unterschied zu realen
RA/DEC).

Port-Auflösung (gleiches Problem wie bei der ASI-Lib: der USB-Seriell-
Gerätename ist plattformabhängig, z. B. /dev/ttyUSB0 unter Linux/Raspberry
Pi, /dev/cu.usbserial-XXXX oder /dev/cu.SLAB_USBtoUART unter macOS). Statt
eines festen Pfads wird bei port=None automatisch die verfügbare serielle
Schnittstelle gesucht, überschreibbar über die Umgebungsvariable
MOUNT_SERIAL_PORT oder config/telescopes.yaml (mount.port).
"""

from __future__ import annotations

import atexit
import logging
import os
import struct
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import numpy as np
import serial
import serial.tools.list_ports

from backend.app.config import SiteConfig
from backend.app.limits import LimitError, sidereal_hours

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


def _wrap6(hours: float) -> float:
    return (hours + 6.0) % 12.0 - 6.0


def _hm(hours: float) -> str:
    minutes = round(abs(hours) * 60.0)
    return f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 60 else f"{minutes} min"


class HandboxError(RuntimeError):
    """Die Handbox hat einen GoTo oder Sync nicht (wie erwartet) ausgeführt."""


@dataclass(frozen=True)
class HandboxStatus:
    """Antwort auf die Statusabfrage 0x27 (eigene Handbox-Firmware)."""

    state: int
    flags: int
    version: int

    IDLE = 0
    GOTO = 1
    TRACKING = 2
    MANUAL = 3
    PARKING = 4
    PARKED = 5
    BELOW_HORIZON = 6
    NO_MOUNT = 7


_STATE_TEXT = {
    0: "steht", 1: "GoTo läuft", 2: "führt nach", 3: "wird von Hand bewegt",
    4: "fährt in die Parkposition", 5: "geparkt", 6: "Ziel unter dem Horizont", 7: "keine Montierung an der Handbox",
}


def separation_arcsec(ra1_h: float, dec1: float, ra2_h: float, dec2: float) -> float:
    a1, d1, a2, d2 = np.radians([ra1_h * 15.0, dec1, ra2_h * 15.0, dec2])
    h = np.sin((d1 - d2) / 2) ** 2 + np.cos(d1) * np.cos(d2) * np.sin((a1 - a2) / 2) ** 2
    return float(np.degrees(2 * np.arcsin(np.sqrt(min(1.0, h)))) * 3600.0)


class Exos2Mount:
    _HEADER = b"\x55\xaa\x01\x09"
    _CMDS = {
        "null": b"\x00",
        "east": b"\x01",
        "west": b"\x02",
        "north": b"\x04",
        "south": b"\x08",
        "stop": b"\x1d",
        "park": b"\x1e",
        "site": b"\x1f",  # Anfrage: "sende mir deinen Standort" (gültiges Eingangskommando)
        "disc": b"\x22",
        "goto": b"\x23",
        "sync": b"\x24",
        "set_site": b"\x25",
        "set_data": b"\x26",
        "status": b"\x27",  # nur eigene Handbox-Firmware; das Original kennt den Befehl nicht
    }
    # Reine Empfangs-Kennungen: NIEMALS an die Montierung senden (siehe Moduldoc).
    _REPORT_SITE_LOCATION = 0xFE
    _REPORT_POSITION = 0xFF
    _REPORT_STATUS = 0xFD
    # Ab dieser Version der Statusantwort (Firmware K4b) nutzt die Handbox die
    # Koordinaten eines Sync als Messpunkt und rechnet die Aufstellung selbst.
    _SYNC_STATUS_VERSION = 2
    # Nach dieser Zeit ohne neue Positionsmeldung gilt die letzte Position als veraltet.
    _POSITION_STALE_AFTER_S = 5.0
    # Uhr der Handbox: In Grundstellung (DEC 90°, Gegengewicht unten) ist der
    # Stundenwinkel -6 h, die gemeldete RA also ihre Sternzeit + 6 h. Steht die
    # DEC-Achse um Bruchteile einer Bogensekunde auf der anderen Seite von 90°,
    # sind es +6 h. Deshalb ist die Uhr nur bis auf 12 h Sternzeit messbar.
    _HOME_DEC_DEG = 89.99
    _HOME_RA_MINUS_LST_H = 6.0
    CLOCK_TOLERANCE_H = 4.0 / 60.0  # 1° am Himmel; Eintippen auf die Minute genügt
    _CLOCK_SAME_H = 0.005  # so gut müssen Meldungen übereinstimmen
    _CLOCK_REPORTS = 3

    def __init__(
        self,
        port: str | None = None,
        baudrate: int = 9600,
        timeout: float = 0.5,
        boot_delay: float = 2.0,
        limit_check: Callable[[float, float], None] | None = None,
        site: SiteConfig | None = None,
    ):
        # Mit Standort (und Firmware K4b) wird vor jeder Fahrt die Uhr der
        # Handbox geprüft: Geht sie falsch, zeigt das Rohr woandershin als
        # gemeldet, und die Grenzen für Horizont und Sonne gelten nicht.
        self._site = site
        self._reset_clock()
        self._clock_wait_s = 8.0
        # Wird vor JEDER Fahrt aufgerufen und lehnt sie mit einer Ausnahme ab
        # (siehe backend/app/limits.py).
        self._limit_check = limit_check
        # Zählt Stop und Parken: Laufende Abläufe erkennen daran, dass sie nicht
        # weiterfahren dürfen. `_slew_id` zählt zusätzlich jede neue Fahrt.
        self.stop_count = 0
        self._slew_id = 0
        self._motion_lock = threading.Lock()
        self._port = port
        self._baudrate = baudrate
        self._timeout = timeout
        self._boot_delay = boot_delay
        self._ser: serial.Serial | None = None
        self._write_lock = threading.Lock()

        self._state_lock = threading.Lock()
        self.site_lon: float | None = None
        self.site_lat: float | None = None
        self._last_ra: float | None = None
        self._last_dec: float | None = None
        self._last_position_at: float | None = None
        self._site_ready = threading.Event()
        # True: Handbox-Firmware K4b (oder neuer). Dann sind alle Koordinaten
        # zur Montierung wirkliche Himmelskoordinaten für das Datum von heute,
        # und das RoboScope-Kalibriermodell darf NICHT zusätzlich wirken.
        self.handbox_sync = False
        self._status: HandboxStatus | None = None
        self._status_ready = threading.Event()
        self._status_lock = threading.Lock()
        self._status_timeout = 1.5
        # Die Handbox nimmt je Hauptschleifendurchlauf (bis rund 0,25 s) einen
        # Befehl an und verwirft Bytes, die vorher eintreffen.
        self._command_gap = 0.5
        # Wie lange connect() maximal auf die erste Standort-Meldung wartet,
        # bevor es (einmal) erneut anfragt bzw. schließlich aufgibt. Als
        # Instanzattribut statt Konstante, damit Tests es verkürzen können,
        # ohne echte Sekunden warten zu müssen.
        self._site_wait_timeout = 3.0

        self._reader_thread: threading.Thread | None = None
        self._reader_running = False
        self._recv_buffer = bytearray()

    # -- Verbindung -------------------------------------------------------
    def connect(self) -> None:
        port = self._port or resolve_port()
        self._ser = serial.Serial(port, self._baudrate, timeout=self._timeout)
        # Viele USB-Seriell-Chips (CH340, CP210x, Arduino-kompatible Boards)
        # toggeln DTR beim Öffnen des Ports, was einen Reset der angeschlossenen
        # Elektronik auslöst. Ohne kurze Wartezeit kommt die erste Anfrage
        # oft, bevor die Montierung wieder hochgefahren/bereit ist.
        time.sleep(self._boot_delay)

        self._recv_buffer.clear()
        self._site_ready.clear()
        with self._state_lock:
            self._last_position_at = None
            self._reset_clock()
        self._reader_running = True
        self._reader_thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._reader_thread.start()

        # Standort anfragen (gültiges Kommando) und auf die asynchrone Antwort
        # warten, die der Reader-Thread aus dem Datenstrom parst. Ein
        # threading.Event statt einer Sleep-Polling-Schleife, damit wir sofort
        # weitermachen, sobald die Meldung ankommt, statt bis zum nächsten
        # Poll-Intervall zu warten.
        self._write_command("site")
        self.site_lon, self.site_lat = self._wait_for_site(self._site_wait_timeout)
        if self.site_lon is None or self.site_lat is None:
            logger.warning("Keine Antwort auf Site-Abfrage direkt nach Verbindungsaufbau, versuche erneut...")
            self._write_command("site")
            self.site_lon, self.site_lat = self._wait_for_site(self._site_wait_timeout)
        logger.info("Mount verbunden (%s): Site LON=%s LAT=%s", port, self.site_lon, self.site_lat)
        self.handbox_sync = self._detect_handbox_sync()
        self._refresh_clock()
        atexit.register(self.disconnect)

    def _detect_handbox_sync(self) -> bool:
        time.sleep(self._command_gap)
        status = self.query_status(attempts=2)
        if status is None:
            # Laut Referenz-Treiber stellt die Original-Firmware nach einem
            # unbekannten Befehl die Positionsmeldung ein, bis wieder ein
            # gültiger kommt - deshalb noch einmal den Standort anfragen.
            self._write_command("site")
            logger.info("Handbox ohne Statusabfrage: RoboScope rechnet mit dem eigenen Kalibriermodell.")
            return False
        supported = status.version >= self._SYNC_STATUS_VERSION
        logger.info("Handbox meldet Status (Version %d), Sync mit Koordinaten: %s", status.version, supported)
        return supported

    def _wait_for_site(self, timeout: float) -> tuple[float | None, float | None]:
        self._site_ready.wait(timeout)
        with self._state_lock:
            return self.site_lon, self.site_lat

    def disconnect(self) -> None:
        self._reader_running = False
        if self._reader_thread is not None:
            self._reader_thread.join(timeout=2.0)
            self._reader_thread = None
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

    # -- Senden (Fire-and-forget, wie im Referenz-Treiber) ---------------------
    def _handle_io_error(self, exc: Exception) -> None:
        logger.error("Serielle Verbindung zur Montierung verloren: %s", exc)
        self._reader_running = False
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                pass
        self._ser = None

    def _write_command(self, cmd: str, arg1: bytes = b"\x00\x00\x00\x00", arg2: bytes = b"\x00\x00\x00\x00") -> None:
        if self._ser is None:
            raise RuntimeError("Montierung nicht verbunden")
        command = self._HEADER + self._CMDS[cmd] + arg1 + arg2
        logger.debug('Sende Kommando "%s": %s', cmd, command.hex())
        try:
            with self._write_lock:
                self._ser.write(command)
        except Exception as exc:
            self._handle_io_error(exc)
            raise

    def _write_float_command(self, cmd: str, arg1: float, arg2: float) -> None:
        self._write_command(cmd, struct.pack("<f", arg1), struct.pack("<f", arg2))

    # -- Empfangen (Hintergrund-Thread, liest kontinuierlich mit) -------------
    def _reader_loop(self) -> None:
        while self._reader_running and self._ser is not None:
            try:
                chunk = self._ser.read(64)
            except Exception as exc:
                self._handle_io_error(exc)
                return
            if chunk:
                self._recv_buffer.extend(chunk)
                self._parse_buffer()

    def _parse_buffer(self) -> None:
        while True:
            idx = self._recv_buffer.find(self._HEADER)
            if idx == -1:
                # Kein Header im Puffer - nur die letzten paar Bytes behalten
                # (könnten der Anfang eines noch unvollständigen Headers sein),
                # Rest verwerfen statt den Puffer unbegrenzt wachsen zu lassen.
                if len(self._recv_buffer) > len(self._HEADER):
                    del self._recv_buffer[: -len(self._HEADER)]
                return
            if idx > 0:
                del self._recv_buffer[:idx]  # Müll vor dem Header verwerfen
            if len(self._recv_buffer) < 13:
                return  # Frame noch nicht vollständig angekommen
            frame = bytes(self._recv_buffer[:13])
            del self._recv_buffer[:13]
            self._handle_frame(frame)

    def _handle_frame(self, frame: bytes) -> None:
        report_id = frame[4]
        if report_id == self._REPORT_STATUS:
            if sum(frame[4:12]) & 0xFF == frame[12]:
                with self._state_lock:
                    self._status = HandboxStatus(state=frame[5], flags=frame[6], version=frame[11])
                self._status_ready.set()
            return
        val1 = struct.unpack("<f", frame[5:9])[0]
        val2 = struct.unpack("<f", frame[9:13])[0]
        if report_id == self._REPORT_SITE_LOCATION:
            with self._state_lock:
                self.site_lon, self.site_lat = val1, val2
            self._site_ready.set()
        elif report_id == self._REPORT_POSITION:
            with self._state_lock:
                now = time.monotonic()
                # Diagnose (2026-08-09, siehe BACKLOG.md Bug 4/5): protokolliert
                # Lücken im automatischen Positions-Reporting. Laut Referenz-
                # Treiber-Doku stellt die Steuerung das Reporting nach einem
                # ungültigen Kommando ein, bis wieder ein gültiges Kommando
                # gesendet wird - taucht so eine Lücke im Log auf, während
                # zeitgleich eine Korrektur "ins Leere" ging, ist das ein
                # starkes Indiz für eine veraltete Cache-Basis statt eines
                # Bewegungsproblems.
                if self._last_position_at is not None and now - self._last_position_at > 3.0:
                    logger.warning(
                        "Positionsmeldung nach %.1fs Pause wieder eingetroffen (zuvor RA/DEC %.4fh/%.3f°, "
                        "jetzt %.4fh/%.3f°) - Reporting war offenbar unterbrochen.",
                        now - self._last_position_at, self._last_ra, self._last_dec, val1, val2,
                    )
                self._last_ra, self._last_dec = val1, val2
                self._last_position_at = now
                self._note_clock(val1, val2, now)
        # Andere/unbekannte IDs (z. B. Echo eigener Kommandos) werden ignoriert.

    # -- Uhr der Handbox ------------------------------------------------------
    def _reset_clock(self) -> None:
        self._at_home = False  # Achsen stehen still, DEC 90° heißt also Grundstellung
        self._clock_reports = 0
        self._clock_last_h = 0.0
        self._clock_measured_at = 0.0
        self.clock_offset_h: float | None = None  # Sternzeit der Handbox minus richtige, bis auf 12 h
        self.clock_confirmed = False

    def _note_clock(self, ra_hours: float, dec_deg: float, now: float) -> None:
        """Bei jeder Positionsmeldung, `_state_lock` ist gehalten. Gilt erst
        nach mehreren gleichen Werten: Am Ende einer Parkfahrt kann die RA-Achse
        noch laufen."""
        if self._site is None or not self._at_home or dec_deg < self._HOME_DEC_DEG:
            self._clock_reports = 0
            return
        lst = sidereal_hours(datetime.now(timezone.utc), self._site.longitude_deg)
        offset = _wrap6(ra_hours - self._HOME_RA_MINUS_LST_H - lst)
        same = self._clock_reports > 0 and abs(_wrap6(offset - self._clock_last_h)) < self._CLOCK_SAME_H
        self._clock_reports = self._clock_reports + 1 if same else 1
        self._clock_last_h = offset
        if self._clock_reports >= self._CLOCK_REPORTS:
            self.clock_offset_h, self._clock_measured_at = offset, now
            self.clock_confirmed = False
        elif self.clock_offset_h is not None and abs(_wrap6(offset - self.clock_offset_h)) > 2 * self._CLOCK_SAME_H:
            self.clock_offset_h = None  # Handbox neu gestartet oder Uhr verstellt

    def _refresh_clock(self) -> None:
        """Misst die Uhr, falls die Montierung in Grundstellung steht. Unterwegs
        bleibt der letzte Wert dieser Verbindung gültig, ohne Abfrage."""
        if self._site is None or not self.handbox_sync:
            return
        _, dec = self.get_position()
        if dec is not None:
            if dec < self._HOME_DEC_DEG:
                return
            with self._state_lock:
                if self._at_home and self.clock_offset_h is not None and time.monotonic() - self._clock_measured_at < self._POSITION_STALE_AFTER_S:
                    return
        status = self.query_status()
        if status is not None and status.state in (HandboxStatus.IDLE, HandboxStatus.PARKED):
            asked = time.monotonic()
            with self._state_lock:
                if not self._at_home:
                    self._at_home, self._clock_reports = True, 0
            while time.monotonic() - asked < self._clock_wait_s:
                with self._state_lock:
                    if self._clock_measured_at > asked:
                        break
                    if self._last_position_at is not None and self._last_position_at > asked and self._last_dec < self._HOME_DEC_DEG:
                        break
                time.sleep(0.05)
        time.sleep(self._command_gap)  # sonst verwirft die Handbox den nächsten Befehl

    def clock_state(self) -> tuple[str, str]:
        """(Kennung, Text): off = nicht prüfbar (kein Standort, andere Firmware),
        ok, wrong, unknown = nicht gemessen, confirmed = vom Nutzer bestätigt"""
        if self._site is None or not self.handbox_sync or not self.is_connected:
            return "off", ""
        with self._state_lock:
            offset, confirmed = self.clock_offset_h, self.clock_confirmed
        if offset is None:
            if confirmed:
                return "confirmed", "Uhr der Handbox: vom Nutzer bestätigt, nicht gemessen"
            return "unknown", (
                "Uhr der Handbox nicht geprüft, das geht nur in Grundstellung. "
                "Parken, oder Datum, Uhrzeit und Standort an der Handbox ansehen und bestätigen"
            )
        if abs(offset) <= self.CLOCK_TOLERANCE_H:
            return "ok", "Uhr der Handbox stimmt" if abs(offset) < 0.5 / 60 else f"Uhr der Handbox stimmt auf {_hm(offset)}"
        size = f"{_hm(offset)} {'nach' if offset < 0 else 'vor'}" if abs(offset) < 1.5 else "um Stunden daneben"
        return "wrong", (
            f"Uhr oder Standort der Handbox falsch: Sternzeit {size}. "
            "Erst die Einrichtung an der Handbox abschließen, dann Uhr und Standort stellen"
        )

    def _check_clock(self) -> None:
        self._refresh_clock()
        state, text = self.clock_state()
        if state in ("wrong", "unknown"):
            raise LimitError(text)

    def confirm_clock(self) -> None:
        """Nutzer hat Datum, Uhrzeit und Standort an der Handbox angesehen. Nur
        wenn nicht messbar, eine gemessene Abweichung gilt immer."""
        self._refresh_clock()
        state, text = self.clock_state()
        if state == "wrong":
            raise LimitError(text)
        if state == "unknown":
            with self._state_lock:
                self.clock_confirmed = True
            logger.warning("Uhr der Handbox vom Nutzer bestätigt, nicht gemessen.")

    def set_clock_and_site(self) -> None:
        """Stellt Datum, Uhrzeit, Zeitzone und Standort der Handbox nach Rechner
        und Konfiguration und prüft das Ergebnis. Nur in Grundstellung: Beide
        Befehle halten die Montierung an, und Messpunkte einer Ausrichtung
        würden mit einer neuen Uhrzeit falsch."""
        if self._site is None or not self.handbox_sync:
            raise HandboxError("Uhr stellen geht nur mit Handbox-Firmware K4b")
        self._refresh_clock()
        slew_id = self._slew_id
        with self._state_lock:
            home = self._at_home and self._clock_reports > 0
        if not home:
            raise HandboxError("Uhr stellen geht nur in Grundstellung, bitte erst parken")
        lon, lat = self._site.longitude_deg, self._site.latitude_deg
        zone = round(-time.timezone / 3600)  # ohne Sommerzeit
        ahead = 0  # Sommerzeit an der Handbox eingeschaltet: Ihre Uhr läuft dann 1 h vor
        for _ in range(4):
            with self._motion_lock:
                if slew_id != self._slew_id:
                    raise HandboxError("Uhr stellen abgebrochen (Stop, Parken oder neues Ziel)")
                for _ in range(2):  # zweimal: Ein verlorener Befehl fiele bei 12 h Abweichung nicht auf
                    t = datetime.now(timezone.utc) + timedelta(hours=zone + ahead, seconds=0.5)
                    self._write_command(
                        "set_data",
                        bytes([t.year // 100, t.year % 100, t.month, t.day]),
                        bytes([t.hour, t.minute, t.second, zone + 12]),
                    )
                    time.sleep(self._command_gap)
                self._write_float_command("set_site", lon, lat)
            time.sleep(self._command_gap)
            self._site_ready.clear()
            self._write_command("site")
            got_lon, got_lat = self._wait_for_site(self._site_wait_timeout)
            with self._state_lock:
                self.clock_offset_h, self._clock_reports = None, 0
            time.sleep(self._command_gap)
            self._refresh_clock()
            with self._state_lock:
                offset = self.clock_offset_h
            site_ok = got_lon is not None and abs(got_lon - lon) < 0.01 and abs(got_lat - lat) < 0.01
            if site_ok and offset is not None:
                if abs(offset) <= 0.5 / 60:
                    logger.info("Uhr und Standort der Handbox gestellt (Abweichung %.0f s).", offset * 3600)
                    return
                if ahead == 0 and abs(offset + 1.0) < 1.0 / 60:
                    ahead = 1
        state, text = self.clock_state()
        raise HandboxError("Handbox hat Uhr und Standort nicht richtig übernommen. " + text)

    # -- Öffentliche API ------------------------------------------------------
    def get_position(self) -> tuple[float | None, float | None]:
        """Zuletzt von der Montierung gemeldete Teleskop-Position (RA in
        Stunden, DEC in Grad). Die Montierung meldet ihre Position von sich
        aus etwa einmal pro Sekunde - es gibt kein Kommando, das aktiv
        abzufragen. Liefert (None, None), wenn noch keine oder nur eine zu
        alte Meldung vorliegt (z. B. direkt nach dem Verbinden, bevor die
        erste automatische Meldung eintrifft)."""
        with self._state_lock:
            if self._last_position_at is None:
                return None, None
            if time.monotonic() - self._last_position_at > self._POSITION_STALE_AFTER_S:
                return None, None
            return self._last_ra, self._last_dec

    def slew_to(self, ra_hours: float, dec_deg: float, expected_slew_id: int | None = None) -> int:
        """Fährt die angegebene Teleskop-RA/DEC-Position an (GoTo).

        WICHTIG (Feldtest 2026-08-08/09, siehe BACKLOG.md Bug 4/5): über
        mehrere Nächte wurde vermutet, die Steuerung ignoriere jedes goto
        außer dem ersten in einer Session (mehrere Experimente mit
        stop()+Pause vor jedem goto, siehe Git-Historie dieser Datei).
        Am 2026-08-09 hat sich herausgestellt, dass die eigentliche Ursache
        anderswo lag: `api/goto.py`s Feinzentrieren-Korrektur hat ein reales
        RA/DEC-Delta unkorrigiert direkt als Teleskop-RA/DEC-Delta verwendet
        - bei einer noch groben Kalibrierung (großer Polfehler) rechnet das
        systematisch falsch (siehe api/goto.py-Moduldoc, `_scope_frame_
        correction()`). Die Montierung selbst bestätigt auch kleine Schritte
        hörbar per Signalton - kein Hinweis auf ein Protokoll-/Timing-
        Problem. slew_to() ist deshalb wieder reines Fire-and-Forget-goto
        ohne stop()-Vorspann, wie ursprünglich."""
        if not self.validate_coordinates(ra_hours, dec_deg):
            raise ValueError(f"RA/DEC außerhalb des gültigen Bereichs: {ra_hours}h, {dec_deg}°")
        if self._limit_check is not None:
            self._limit_check(ra_hours, dec_deg)
        # Die Prüfung der Uhr kann Sekunden dauern: Ein Stop in dieser Zeit gilt.
        if expected_slew_id is None:
            expected_slew_id = self._slew_id
        self._check_clock()
        with self._motion_lock:
            if expected_slew_id != self._slew_id:
                raise HandboxError("Fahrt abgebrochen (Stop, Parken oder neues Ziel)")
            self._slew_id += 1
            with self._state_lock:
                self._at_home = False
            self._write_float_command("goto", ra_hours, dec_deg)
            return self._slew_id

    # -- Handbox-Firmware K4b: Status, GoTo mit Ende, geprüfter Sync ------------
    def query_status(self, attempts: int = 3) -> HandboxStatus | None:
        """Fragt den Zustand der Handbox ab (0x27). None ohne Antwort."""
        with self._status_lock:
            for _ in range(attempts):
                self._status_ready.clear()
                self._write_command("status")
                if self._status_ready.wait(self._status_timeout):
                    with self._state_lock:
                        return self._status
        return None

    def _require_status(self) -> HandboxStatus:
        status = self.query_status()
        if status is None:
            raise HandboxError("Handbox antwortet nicht auf die Statusabfrage")
        return status

    def goto_and_wait(
        self, ra_hours: float, dec_deg: float, timeout_s: float = 300.0, poll_interval_s: float = 1.0
    ) -> None:
        """GoTo (Himmelskoordinaten, Datum von heute) und warten, bis die
        Handbox „führt nach“ meldet. HandboxError bei Abbruch, Horizont,
        fehlender Antwort, Zeitüberschreitung oder wenn inzwischen Stop,
        Parken oder ein anderes Ziel kam (dann wird nichts mehr gesendet)."""
        slew_id = self.slew_to(ra_hours, dec_deg)
        deadline = time.monotonic() + timeout_s
        started, resent, arrived = False, False, 0
        while time.monotonic() < deadline:
            time.sleep(poll_interval_s)
            state = self._require_status().state
            if slew_id != self._slew_id:
                raise HandboxError("Fahrt abgebrochen (Stop, Parken oder neues Ziel)")
            if state == HandboxStatus.GOTO:
                started, arrived = True, 0
                continue
            if state == HandboxStatus.BELOW_HORIZON:
                raise HandboxError("Ziel liegt laut Handbox unter dem Horizont")
            if state == HandboxStatus.TRACKING:
                ra, dec = self.get_position()
                near = ra is not None and separation_arcsec(ra, dec, ra_hours, dec_deg) < 1800.0
                if near:
                    arrived += 1
                    if arrived >= 2:
                        return
                    continue
                if started or ra is None:
                    continue  # Positionsmeldung (etwa 1x/s) hinkt noch hinterher
            if not started and not resent:
                logger.warning("GoTo kam bei der Handbox nicht an (Zustand: %s), sende erneut.", _STATE_TEXT.get(state, state))
                slew_id = self.slew_to(ra_hours, dec_deg, expected_slew_id=slew_id)
                resent = True
                continue
            raise HandboxError(f"GoTo nicht beendet, Handbox meldet: {_STATE_TEXT.get(state, state)}")
        raise HandboxError(f"GoTo nach {timeout_s:.0f} s nicht beendet")

    def sync_checked(self, ra_hours: float, dec_deg: float, timeout_s: float = 5.0) -> bool:
        """Meldet der Handbox, wohin das Rohr wirklich zeigt (Himmels-
        koordinaten, Datum von heute). True, wenn sie den Messpunkt übernommen
        hat: Dann meldet sie genau diesen Ort als Position. Die Montierung
        rückt dabei nicht nach. HandboxError, wenn sie nicht nachführt."""
        if not self.validate_coordinates(ra_hours, dec_deg):
            raise ValueError(f"RA/DEC außerhalb des gültigen Bereichs: {ra_hours}h, {dec_deg}°")
        state = self._require_status().state
        if state != HandboxStatus.TRACKING:
            raise HandboxError(f"Sync nur bei laufender Nachführung möglich, Handbox meldet: {_STATE_TEXT.get(state, state)}")
        time.sleep(self._command_gap)
        self.sync(ra_hours, dec_deg)
        sent = time.monotonic()
        accepted = False
        while not accepted and time.monotonic() - sent < timeout_s:
            time.sleep(0.2)
            with self._state_lock:
                fresh = self._last_position_at is not None and self._last_position_at > sent + 0.1
                ra, dec = self._last_ra, self._last_dec
            accepted = fresh and separation_arcsec(ra, dec, ra_hours, dec_deg) < 30.0
        state = self._require_status().state
        if state != HandboxStatus.TRACKING:
            raise HandboxError(f"Nach dem Sync führt die Montierung nicht mehr nach (Meridian?), Handbox meldet: {_STATE_TEXT.get(state, state)}")
        if not accepted:
            logger.warning("Handbox hat den Sync auf %.4fh/%.3f° nicht übernommen.", ra_hours, dec_deg)
        return accepted

    def _interrupt(self, cmd: str) -> None:
        with self._motion_lock:
            self.stop_count += 1
            self._slew_id += 1
            with self._state_lock:
                self._at_home = cmd == "park"  # nach Stop fragt die nächste Prüfung neu
            self._write_command(cmd)

    def stop(self) -> None:
        """Hält an, immer erlaubt. Die Handbox verwirft einen Befehl, der kurz
        nach einem anderen eintrifft (z. B. nach der Statusabfrage eines
        laufenden GoTo) - mit Firmware K4b deshalb nachsehen und wiederholen."""
        self._interrupt("stop")
        if not self.handbox_sync:
            return
        for _ in range(5):
            time.sleep(self._command_gap)
            status = self.query_status(attempts=1)
            if status is not None and status.state not in (HandboxStatus.GOTO, HandboxStatus.PARKING):
                return
            time.sleep(self._command_gap)
            self._write_command("stop")
        raise HandboxError("Handbox bestätigt den Stop nicht - bitte Taste 0 an der Handbox drücken")

    def park(self) -> None:
        self._interrupt("park")

    def sync(self, ra_hours: float, dec_deg: float) -> None:
        """Setzt die aktuelle Teleskopposition auf die angegebene RA/DEC.

        Hinweis aus dem Referenz-Treiber: die Handbox akzeptiert Sync
        offenbar nur, während sie "trackt" (nachführt) - typischerweise
        also erst, nachdem manuell (z. B. per Handbox-Pfeiltasten) auf ein
        bekanntes Objekt zentriert wurde, nicht als beliebiger Befehl im
        Leerlauf."""
        self._write_float_command("sync", ra_hours, dec_deg)

    def move_relative(self, dra_deg: float, ddec_deg: float):
        """Bewegt relativ zur aktuellen (gecachten) Position (kleine
        Korrektur-Slews via GoTo, kein natives Jog-Kommando)."""
        with self._state_lock:
            base_age_s = None if self._last_position_at is None else time.monotonic() - self._last_position_at
        ra, dec = self.get_position()
        if ra is None or dec is None:
            logger.warning(
                "move_relative(ΔRA %.3f°/ΔDEC %.3f°): keine/zu alte Positionsmeldung (Alter %s) - abgebrochen.",
                dra_deg, ddec_deg, "unbekannt" if base_age_s is None else f"{base_age_s:.1f}s",
            )
            return None, None, None, None
        # Diagnose (2026-08-09, siehe BACKLOG.md Bug 4/5): protokolliert, auf
        # welcher Basis-Position (und wie alt diese Meldung war) eine
        # Korrektur aufsetzt - Feldtests zeigten Korrekturen, die den Fehler
        # vergrößert statt verkleinert haben (267" -> 6229"), was für eine
        # veraltete/falsche Basis statt einer fehlerhaften Delta-Berechnung
        # spricht. Mit diesem Log lässt sich das beim nächsten Mal direkt
        # nachweisen statt nur vermuten.
        logger.info(
            "move_relative: Basis Teleskop-RA/DEC %.4fh/%.3f° (Alter der Meldung %.1fs), Korrektur ΔRA %.3f°/ΔDEC %.3f°",
            ra, dec, base_age_s if base_age_s is not None else -1.0, dra_deg, ddec_deg,
        )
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
