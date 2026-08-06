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
- [x] Live-Vorschau zum Fokussieren (`GET /api/camera/live`, MJPEG-Stream,
      wie im alten `asi_server.py` `/asi/seek`, nutzt aktuelle
      Gain/Belichtungs-Einstellungen)
- [x] Mit echter Hardware getestet (ASI178MM, Connect/Capture/Live laufen)

## Phase 2 – Montierungssteuerung (Basis)
- [x] Verbindung zur EXOS II per USB (`POST /api/mount/connect|disconnect`),
      plattformunabhängige Port-Erkennung (siehe camera_asi-Analogon:
      MOUNT_SERIAL_PORT-Env-Var, sonst automatische Suche)
- [x] Manuelle Steuerung: GoTo in Teleskop-RA/DEC (`POST /api/mount/goto`),
      Stop, Park, Sync, kleine Korrekturbewegungen (`/move`, Nudge-Pad im
      Web-Interface)
- [x] Aktuelle Teleskop-RA/DEC auslesen und im Web-Interface anzeigen
      (`GET /api/mount/status`, Polling alle 3s)
- [ ] "Geschwindigkeit" (kontinuierliches Fahren/Jogging über die
      north/east/south/west-Rohbefehle) nicht implementiert – Protokoll
      unterstützt sie laut exos2.py, aber ohne bekanntes Geschwindigkeits-
      Argument bisher nicht angebunden
- [x] Mit echter Hardware getestet (EXOS II über USB) – dabei mehrere Bugs
      gefunden und gefixt: falsche Port-Auswahl auf macOS (siehe
      resolve_port(), bevorzugt jetzt usbserial/usbmodem-Muster),
      Treiber-Absturz bei I/O-Fehlern statt sauberem "getrennt"-Zustand,
      und – der eigentliche Grund für dauerhaft leere Positionsanzeige –
      ein grundlegendes Protokoll-Missverständnis: Referenzabgleich mit dem
      INDI-Treiber github.com/kneo/indi-bresserexos2 ergab, dass 0xFF keine
      gültige Anfrage ist, sondern nur die Kennung, mit der die Montierung
      von sich aus ~1x/s ihre Position meldet (Push, kein Request/Response);
      ein ungültiges Kommando stoppt laut Referenz-Treiber das automatische
      Reporting komplett. mount_exos2.py entsprechend umgebaut: Hintergrund-
      Thread liest fortlaufend, parst 13-Byte-Frames per Header-Suche und
      cached Position/Standort nach Report-ID; get_position() liest nur noch
      diesen Cache. Noch nicht erneut mit echter Hardware verifiziert.

## Phase 3 – Plate-Solving
- [x] ASTAP lokal einbinden (`backend/app/platesolve/astap.py`, ruft
      `astap_cli -f ... -r ... -fov ... -update` auf, liest Lösung aus dem
      von ASTAP aktualisierten FITS-Header: PLTSOLVD/CRVAL1/CRVAL2/CROTA2/
      CDELT1/2 - Standard-WCS-Schlüssel statt der undokumentierten .ini-Datei.
      Arbeitet zuerst auf einer temporären Kopie (Original bleibt bei einem
      Fehlschlag unangetastet), übernimmt den gelösten WCS-Header bei Erfolg
      aber ins Original in `data/captures/` (`persist_wcs=True`), damit die
      Aufnahme später auch in anderer Software mit bekannter Himmelsposition
      geöffnet werden kann. Bildfeld (-fov) wird aus Brennweite + Sensorgröße
      des aktiven Profils berechnet (`fov_from_profile()`), da unsere FITS-
      Header keine FOCALLEN/XPIXSZ-Angaben enthalten. RA/DEC-Suchhinweise
      (-ra/-spd) bewusst nicht gesetzt: die reale Himmelsposition ist ja
      gerade das, was erst noch bestimmt werden soll (echter Ganzer-Himmel-
      Blindsolve, Suchradius `platesolve.search_radius_deg` > 180°, Default
      200° - ein "kleinerer" Radius ist ohne RA/DEC-Hinweis laut ASTAP-Doku
      KEIN Blindsolve, sondern sucht nur um eine bedeutungslose Default-
      Position; das war der Bug beim allerersten Feldtest).
- [x] Testaufnahme → Plate-Solve → Ergebnis im Web-Interface anzeigen
      (`POST /api/camera/captures/{id}/solve`, "Solve"-Button in der
      Aufnahmenliste, Ergebnis-Panel darunter zeigt RA/DEC/Rotation/
      Pixelskala oder die Fehlermeldung)
- [x] Mit echter Hardware/ASTAP-Installation getestet (astap_cli auf dem
      MacBook installiert, D50-Sterndatenbank) – erster echter Feldtest
      erfolgreich: Aufnahme in Richtung Arcturus gelöst (RA 14.22h, DEC
      +24.9°, Rotation -0.29°, Pixelskala 1.17"/px)

## Phase 4 – RoboScope-Kalibrierung (Kernfeature)
- [x] Teleskop-RA/DEC wird bei jeder Aufnahme automatisch mit gespeichert
      (FITS-Header SCOPERA/SCOPEDEC, sofern Montierung verbunden ist und
      eine Position gecacht hat - siehe `_mount_position_header()` in
      `api/camera.py`), in der Aufnahmenliste im Web-Interface sichtbar.
      Zusammen mit der realen RA/DEC aus dem Plate-Solving (Phase 3) ergibt
      das pro Aufnahme direkt ein (Teleskop-RA/DEC, reale RA/DEC)-Paar -
      der Rohstoff für die Ausgleichsrechnung unten. Für die manuell
      gesammelten ersten Kalibrierpunkte (Feldtest siehe Phase 3) reicht das
      schon aus, ganz ohne automatisierten Kalibrier-Workflow.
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
