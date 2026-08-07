"""Beobachtungs-Session: Zwischen Beobachtungen an verschiedenen Tagen wird
das Teleskop ab- und wieder aufgebaut - danach ist die tatsächliche
Achsfehlstellung der Montierung (RoboScope-Kalibrierung) eine andere als
vorher. Aufnahmen aus einer früheren Session dürfen deshalb nicht mehr in
die Kalibrier-Ausgleichsrechnung einfließen (api/calibration.py:
_usable_samples()), und ein bestehendes Kalibriermodell aus einer früheren
Session ist ab dem Wiederaufbau ungültig (dessen Archivierung übernimmt
api/calibration.py: POST /session/new, siehe dort).

Eine Session ist bewusst nur eine ID + Startzeitpunkt, persistiert unter
data/calibration/session.json (dieselbe Ablage wie model.json - beides
Kalibrierungs-Metadaten, kein Kamera-/Montierungszustand). Jede Aufnahme
(api/camera.py: _do_capture()) bekommt, falls eine Session aktiv ist, deren
ID zusätzlich in den FITS-Header (SESSION) - _usable_samples() filtert dann
zusätzlich auf "gehört zur aktuellen Session". Ohne jemals gestartete
Session (SESSION-Header fehlt bei alten Aufnahmen) ändert sich nichts -
rückwärtskompatibel zu alle vorher aufgenommenen Bildern.

Eigenes kleines Modul statt in camera.py oder calibration.py, weil BEIDE
Module die Session-ID brauchen (camera.py zum Schreiben in den Header,
calibration.py zum Filtern + für die Endpunkte) - ein Import von camera.py
nach calibration.py oder umgekehrt nur für diesen Zweck wäre unnötig eng
gekoppelt (calibration.py importiert zwar bereits aus camera.py, aber nicht
umgekehrt - camera.py soll unabhängig von calibration.py bleiben)."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from backend.app.config import CALIBRATION_DIR


def _session_path():
    # Als Funktion statt Modul-Konstante, damit Tests CALIBRATION_DIR per
    # monkeypatch umleiten können (siehe camera.py: _capture_path()-Muster).
    return CALIBRATION_DIR / "session.json"


def current_session_info() -> dict | None:
    """Aktuelle Session als {"session_id": ..., "started_at_utc": ...},
    oder None, falls noch nie eine gestartet wurde."""
    path = _session_path()
    if not path.exists():
        return None
    return json.loads(path.read_text())


def current_session_id() -> str | None:
    """Kurzform für den häufigsten Zugriff (camera.py, calibration.py):
    nur die ID, oder None ohne aktive Session."""
    info = current_session_info()
    return info["session_id"] if info else None


def start_new_session() -> dict:
    """Startet eine neue Session (neue ID, aktueller Zeitpunkt) und
    persistiert sie als die ab sofort aktuelle - alle Aufnahmen DANACH
    tragen diese ID im FITS-Header, alle davor (egal ob aus einer früheren
    Session oder ganz ohne je gestartete Session) fallen aus der
    Kalibrierpunkte-Auswahl raus (siehe api/calibration.py:
    _usable_samples()). ID im selben Zeitstempel-Format wie Aufnahme-IDs
    (camera.py), rein zur Konsistenz - technisch nur ein eindeutiger String."""
    session_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    info = {"session_id": session_id, "started_at_utc": datetime.now(timezone.utc).isoformat()}
    CALIBRATION_DIR.mkdir(parents=True, exist_ok=True)
    _session_path().write_text(json.dumps(info, indent=2))
    return info
