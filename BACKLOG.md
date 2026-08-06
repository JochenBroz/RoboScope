# Backlog

## Phase 0 – Projekt-Setup (aktuell)
- [x] Arbeitsordner & Projektstruktur anlegen
- [x] Bestehendes Exos2-Repo (Montierung + ASI-Anbindung) einbinden –
      `mount_exos2.py`/`camera_asi.py` als Treiberklassen portiert,
      `legacy_exos2/` bleibt als Referenz/Rohcode erhalten
- [ ] Python-Environment (uv/venv) aufsetzen, Basis-Dependencies installieren

## Phase 1 – Kamerasteuerung (Standard-Funktionen)
- [x] Kamera verbinden/trennen (`POST /api/camera/connect|disconnect`)
- [x] Gain einstellen (`POST /api/camera/settings`)
- [x] Belichtungszeit einstellen (`POST /api/camera/settings`)
- [x] Einzelbild aufnehmen (`POST /api/camera/capture`)
- [x] Vorschau anzeigen (`GET /api/camera/captures/{id}/preview`, Perzentil-Stretch aus FITS)
- [x] Aufnahme als FITS (RAW) downloadbar machen (`GET /api/camera/captures/{id}/fits`)
- [x] Liste bisheriger Aufnahmen (`GET /api/camera/captures`)
- [ ] Echte Live-Vorschau (kontinuierlicher Stream, z. B. MJPEG wie im alten
      `asi_server.py` `/asi/seek`) – bisher nur Einzelbild-Vorschau nach
      Aufnahme
- [ ] Noch nicht mit echter Hardware getestet (Tests laufen bisher nur gegen
      eine Fake-Kamera, siehe backend/tests/test_camera_api.py)

## Phase 2 – Montierungssteuerung (Basis)
- [ ] Verbindung zur EXOS II per USB (aus Exos2-Repo übernehmen)
- [ ] Manuelle Steuerung: Slew in Teleskop-RA/DEC, Stop, Geschwindigkeit
- [ ] Aktuelle Teleskop-RA/DEC auslesen und im Web-Interface anzeigen

## Phase 3 – Plate-Solving
- [ ] ASTAP lokal einbinden (Aufruf, Parsing der Lösung: RA/DEC, Rotation, Scale)
- [ ] Testaufnahme → Plate-Solve → Ergebnis im Web-Interface anzeigen

## Phase 4 – RoboScope-Kalibrierung (Kernfeature)
- [ ] Koordinatentransformationen: Alt/Az ⟷ RA/DEC für Standort + Zeitpunkt
      (astropy)
- [ ] Ablauf „Kalibrierserie“: mehrere Testaufnahmen in unterschiedliche
      Teleskop-RA/DEC-Richtungen, je Aufnahme Plate-Solving → reale RA/DEC
- [ ] Aus (Teleskop-RA/DEC, reale RA/DEC, Zeit, Standort)-Tupeln die
      Achsausrichtung der Montierung (Polhöhe/Azimut-Fehler) und den
      RA/DEC-Nullpunkt-Offset schätzen (Ausgleichsrechnung)
- [ ] Kalibrierergebnis speichern (`data/calibration/`), im Web-Interface
      anzeigen, erneut kalibrieren können
- [ ] Automatische Auswahl sinnvoller Kalibrier-Richtungen (Verteilung am
      Himmel, Vermeidung von Horizontnähe/Bäumen etc.)

## Phase 5 – GoTo auf Basis der Kalibrierung
- [ ] Zielobjekt (RA/DEC oder Katalogname) → aktuelle Alt/Az für Standort/Zeit
- [ ] Alt/Az → Teleskop-RA/DEC unter Verwendung des Kalibriermodells
- [ ] Anfahren des Ziels, Nachführung
- [ ] Periodische Korrektur / Re-Kalibrierung, da Teleskop-RA/DEC durch
      Einnordungsfehler zeitlich nicht konstant zur realen RA/DEC ist
- [ ] Optional: Verifikation nach GoTo per erneutem Plate-Solve (Ziel im Feld?)

## Phase 6 – Web-Interface
- [x] Grundgerüst: FastAPI liefert `frontend/index.html` unter `/` mit aus,
      blendfreies Schwarz/Rot-Schema, Vorschaubilder rot getönt
- [x] Kamerasteuerung (Gain, Belichtung, Aufnahme, Vorschau, FITS-Download)
- [ ] Montierungssteuerung (manuell + GoTo)
- [ ] Kalibrier-Workflow (Serie starten, Fortschritt, Ergebnis)
- [ ] Konfiguration: Teleskop-/Kamera-Profile verwalten

## Phase 7 – Deployment auf Raspberry Pi
- [ ] Backend auf Raspberry Pi lauffähig machen (USB-Zugriff, ASI-SDK, ASTAP
      auf ARM)
- [ ] Zugriff per WLAN vom Laptop/Handy aus
- [ ] Autostart-Service
- [ ] Optional: Pi-eigene HQ-Kamera (IMX477 NoIR) als Weitwinkel-/Finder-Cam
      einbinden – Ansteuerung via Picamera2 liegt bereits als Referenz in
      `legacy_exos2/cam_api.py`, noch nicht migriert

## Später / Ideen (nicht priorisiert)
- [ ] Autostacking / Live-Stacking
- [ ] Autofocus
- [ ] Mehrsterne-Kalibrierung / Modellverfeinerung während der Session
- [ ] Objektkatalog-Integration (Messier, NGC, …) mit Sichtbarkeitsprüfung
- [ ] Wetter-/Dämmerungs-Automatik (Session-Planung)
- [ ] Mehrere Nutzerprofile / Fernzugriff über Internet (VPN)
- [ ] Guiding (falls Zweitkamera vorhanden)
