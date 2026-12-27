# Backlog

## Phase 0 – Projekt-Setup (aktuell)
- [x] Arbeitsordner & Projektstruktur anlegen
- [x] Bestehendes Exos2-Repo (Montierung + ASI-Anbindung) einbinden –
      `mount_exos2.py`/`camera_asi.py` als Treiberklassen portiert,
      `legacy_exos2/` bleibt als Referenz/Rohcode erhalten
- [x] Python-Environment (uv/venv) aufsetzen, Basis-Dependencies installieren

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
- [x] Koordinatentransformationen: Alt/Az ⟷ RA/DEC für Standort + Zeitpunkt
      (astropy) - `backend/app/astro/coordinates.py` (`radec_to_altaz`,
      `altaz_to_radec`, plus Alt/Az⟷Einheitsvektor-Helfer für die
      Rotationsschätzung), `backend/app/astro/site.py` (EarthLocation aus
      Config, Zeitstempel-Parsing). astropys automatischer IERS-Tabellen-
      Download ist deaktiviert (`astro/__init__.py`) - Genauigkeit reicht
      für unsere Zwecke bei weitem, spart einen Netzwerk-Zugriff beim Start
      (wichtig für den späteren Raspberry-Pi-Betrieb ohne verlässliches Netz).
- [x] Aus (Teleskop-RA/DEC, reale RA/DEC, Zeit)-Tupeln die Achsausrichtung
      der Montierung + RA-Nullpunkt-Offset schätzen (Ausgleichsrechnung) -
      `backend/app/calibration/roboscope.py`. Konkrete Parametrisierung
      (war laut docs/roboscope_algorithm.md ein offener Punkt): generische
      3D-Rotationsschätzung zwischen "Teleskop-Alt/Az" (Montierungs-Rohwerte
      naiv wie echte RA/DEC durch dieselbe astropy-Transformation gejagt)
      und echtem Alt/Az, per Kabsch/Wahba-Algorithmus (SVD, least-squares
      über Rotationen) - siehe ausführliche Herleitung im Moduldocstring.
      Für die Rückgewinnung mit synthetischen Daten (bekannte Fehlstellung
      rein, exakt wiedergefunden raus) in `test_calibration_roboscope.py`
      verifiziert - ohne diese Art Test wäre bei der Sphärentrigonometrie
      ein Vorzeichen-/Konventionsfehler kaum auszuschließen gewesen.
      Liefert sowohl die kompakte Rotationsmatrix (für `scope_to_real()`/
      `real_to_scope()`, Grundlage für Phase 5) als auch eine
      menschenlesbare Zerlegung (Polhöhen-/Azimutfehler der Achse,
      RA-Nullpunkt-Offset, RMS-Abweichung).
- [x] Kalibrierergebnis speichern (`data/calibration/model.json`), im
      Web-Interface anzeigen, erneut kalibrieren können - Endpunkte
      `GET /api/calibration/samples` (welche Aufnahmen taugen als
      Kalibrierpunkt: Teleskop-RA/DEC + erfolgreicher Solve vorhanden),
      `POST /api/calibration/fit` (nutzt alle tauglichen Aufnahmen, oder
      eine per `capture_ids` eingeschränkte Auswahl), `GET
      /api/calibration/result`. Neue Sektion "RoboScope-Kalibrierung" im
      Web-Interface (Anzahl tauglicher Punkte, "Kalibrierung berechnen"-
      Button, Ergebnisanzeige).
- [ ] Automatisierter Kalibrier-Workflow: Montierung fährt selbständig eine
      Serie von Richtungen an, fotografiert, löst - aktuell müssen die
      Kalibrieraufnahmen noch manuell (GoTo + Aufnehmen + Solve pro
      Richtung) gesammelt werden, das Fitten selbst ist aber schon
      automatisch (ein Klick über alle tauglichen Aufnahmen)
- [ ] Automatische Auswahl sinnvoller Kalibrier-Richtungen (Verteilung am
      Himmel, Vermeidung von Horizontnähe/Bäumen etc.) - hängt am obigen
      automatisierten Workflow
- [x] Mit echten Kalibrierdaten (nicht nur synthetisch) verifiziert - erster
      Feldtest mit 7 realen Punkten ergab RMS ~905" (deutlich über dem
      synthetischen Idealfall). Root Cause für einen Großteil davon war ein
      DATE-OBS-Timing-Bug (siehe oben, gefixt); der verbleibende Rest wird
      als reale mechanische Grenze der Montierung eingeordnet (periodischer
      Fehler/Konusfehler), die ein einzelnes starres Rotationsmodell nicht
      vollständig auffangen kann - für die aktuelle ~41'-Gesichtsfeldgröße
      der Kamera aber ausreichend, um Ziele im Feld zu landen. Pro-Punkt-
      Abweichungsanzeige (`sample_residuals_arcsec`) hilft künftig,
      Ausreißer direkt zu erkennen statt manuell nachzurechnen.

## Phase 5 – GoTo auf Basis der Kalibrierung
- [x] Zielobjekt (RA/DEC oder Katalogname) → aktuelle Alt/Az für Standort/Zeit
      (Katalogname via Sesame-Namensauflösung, `astro/catalog.py`)
- [x] Alt/Az → Teleskop-RA/DEC unter Verwendung des Kalibriermodells
      (`CalibrationModel.real_to_scope()`)
- [x] Anfahren des Ziels - `POST /api/goto/target` (Name ODER RA/DEC),
      lehnt ohne vorhandene Kalibrierung mit 409 ab, prüft berechnete
      Teleskop-Koordinaten gegen den gültigen Bereich der Montierung.
      Web-Interface: neue Sektion "RoboScope-GoTo" (Zielname eingeben,
      "Ziel anfahren"-Button, Anzeige realer + angefahrener Koordinaten).
- [x] Verifikation/Feinzentrieren nach GoTo per erneutem Plate-Solve -
      `POST /api/goto/center`: nimmt auf, löst, fährt den gemessenen
      Restfehler als Teleskop-RA/DEC-Delta an, wiederholt bis Toleranz oder
      max_iterations. Hintergrund: Feldtest zeigte einen systematischen
      Restfehler bei M51, der auch mit vielen zusätzlichen Kalibrierpunkten
      nicht kleiner wurde - Verdacht auf mechanischen Schrittverlust
      (Balance) statt Kalibrierungsfehler, siehe Chat vom 2026-08-07. Da so
      ein Fehler die Teleskop-RA/DEC selbst verfälscht, kann ihn kein
      Rotationsmodell reparieren - die empirische Delta-Korrektur schon,
      weil sie das tatsächliche Solve-Ergebnis nutzt statt eines Modells
      davon. Web-Interface: "Feinzentrieren"-Button neben "Ziel anfahren",
      zeigt Konvergenz + Restfehler pro Versuch.
- [ ] Nachführung (aktuell nur einmaliges Anfahren, kein Tracking-Ausgleich
      über die Zeit)
- [ ] Periodische Korrektur / Re-Kalibrierung, da Teleskop-RA/DEC durch
      Einnordungsfehler zeitlich nicht konstant zur realen RA/DEC ist
- [ ] Mechanische Ursache des im Feldtest beobachteten Restfehlers klären
      (Balance-Check in RA/DEC, ggf. Backlash-Kompensation der Handbox
      justieren) - Feinzentrieren behebt nur das Symptom pro GoTo, nicht
      die Ursache
- [x] Bug 4/5 (2026-08-08/09, mehrere Feldtests an M13, Nacht durchgetestet):
      Feinzentrieren konvergierte nie, Restfehler blieb bei ~6400" bzw.
      wuchs sogar nach manueller Zentrierung von Hand. Über die Nacht
      mehrfach fälschlich als Hardware-/Timing-Problem vermutet und wieder
      verworfen (Diagnose-Logging schloss eine veraltete Cache-Position
      aus; ein Experiment mit stop()+Pause vor jedem goto brachte keine
      Besserung und wurde wieder entfernt, siehe Git-Historie von
      mount_exos2.py). Tatsächliche Ursache (gefunden 2026-08-09, dank
      Beobachtung: Montierung bestätigt auch kleine Schritte hörbar per
      Signalton - kein Protokollproblem): die Korrektur-Berechnung in
      `api/goto.py` hat das reale RA/DEC-Delta (Ziel minus Solve-Ergebnis)
      UNKORRIGIERT direkt als Teleskop-RA/DEC-Delta verwendet. Das
      ignoriert die Achsfehlstellung zwischen Teleskop- und realem
      Koordinatensystem und funktioniert nur für sehr kleine Restwinkel
      (die ursprüngliche Näherung war explizit nur dafür gedacht) - bei
      einer noch groben Kalibrierung (hier ~1.6° Polfehler) sind die
      nötigen Korrekturen selbst >1° groß, die Näherung bricht dann
      systematisch (nicht nur ungenau) zusammen und fährt reproduzierbar
      zur selben falschen Position. Fix: `_scope_frame_correction()` in
      `api/goto.py` rechnet Ziel UND Solve-Ergebnis JEWEILS per
      `CalibrationModel.real_to_scope()` einzeln ins Teleskop-System um und
      bildet die Differenz ERST DORT - `/center` braucht dafür jetzt (wie
      `/target`) ein vorhandenes Kalibriermodell. Regressionstest in
      `test_goto_api.py` (`test_scope_frame_correction_converges_despite_
      large_pole_error`) baut das Feldtest-Szenario nach und zeigt: neue
      Rechnung konvergiert praktisch exakt, alte (naive) Rechnung bleibt
      >20x schlechter.
- [x] Bug 1/2/3 nachgezogen (2026-08-09): dieser Branch (`BASE`, aus einem
      älteren Checkout) hatte die `_wait_for_settle()`-Verbesserungen nie
      bekommen, die andernorts schon länger bekannt waren - `goto_target()`
      lief hier komplett fire-and-forget durch (kein Warten vor der
      Antwort), und `_wait_for_settle()` selbst hatte weder Ziel-Nähe- noch
      Bewegungserkennung, nur einen simplen "Position ändert sich nicht
      mehr"-Check mit 20s-Timeout. Bei den Restfehlern dieser Nacht (>1°,
      durch die noch grobe Kalibrierung) kann eine einzelne Korrektur-
      bewegung locker über 20s brauchen - das erklärt vermutlich einen Teil
      der Nicht-Konvergenz-Symptome, unabhängig vom Bug-4/5-Rechenfehler
      oben. Nachgezogen: `_wait_for_settle()` bekommt jetzt Start-/Ziel-
      position + Bewegungserkennung (skalenunabhängig, > motion_detect_
      arcsec) + 90s-Timeout; `goto_target()` wartet jetzt selbst darauf,
      bevor es antwortet. Stand 2026-08-09, noch nicht an echter Hardware
      verifiziert (zusammen mit dem Bug-4/5-Fix oben, in derselben Nacht).

- [x] Uhr der Handbox (2026-12-27, nur mit K4b): In Grundstellung wird ihre
      Sternzeit an der gemeldeten RA gemessen. Bei mehr als 4 min Abweichung
      oder ohne Messung sind Fahrten gesperrt (Stop und Parken nicht), sonst
      gälten die Grenzen nicht. `POST /api/mount/clock/set` stellt Datum,
      Uhrzeit und Standort. Messbar nur bis auf 12 h Sternzeit, weil die RA
      genau in Grundstellung um 12 h springen kann.
- [x] Skill für Claude Code (2026-12-27, `.claude/skills/roboscope/`): Ziele
      vorschlagen, prüfen, anfahren, zentrieren, aufnehmen. Bedient RoboScope
      nur über die HTTP-Schnittstelle, die Grenzen gelten also auch dort.
      `POST /api/limits/check` nimmt dafür einen Zeitpunkt (`at`) und nennt
      die Zeit bis zum Meridian. Noch nicht am Himmel erprobt.
- [x] Grenzen für Fahrbefehle (2026-12-27, `backend/app/limits.py`): Horizont
      des gewählten Platzes, Abstand zur Sonne, Fahren bei Tageslicht nur mit
      Freigabe („Deckel drauf“, 1 h). Geprüft im Treiber vor jeder Fahrt; Stop
      und Parken immer erlaubt. `POST /api/limits/check` prüft ein Ziel ohne
      Bewegung und nennt, wie lange es noch frei steht. Die Nachführung hält
      nicht von selbst an, wenn ein Ziel hinter den Horizont wandert.
- [x] Stop (2026-12-27): beendet auch wartende GoTo und das Feinzentrieren,
      vorher konnte RoboScope danach noch einmal losfahren. Mit K4b wird
      geprüft, ob die Handbox wirklich angehalten hat.
- [x] Handbox-Firmware K4b unterstützt (2026-12-27, private, gepatchte
      Firmware, nur Zweig `handbox-k4b`): wird beim Verbinden an der Statusabfrage
      0x27 (Version 2) erkannt. Dann bestimmt die Handbox die Aufstellung aus
      den Syncs, das Kalibriermodell hier bleibt unbenutzt. J2000 wird auf das
      Datum von heute umgerechnet, jedes gelöste Bild geht als geprüfter Sync
      an die Handbox, das GoTo-Ende kommt aus der Statusabfrage. Gegen die
      Firmware im Emulator geprüft, an echter Hardware noch nicht.
- [ ] Ohne Internet und mit veralteten IERS-Daten bricht die Umrechnung in
      Alt/Az mit ValueError ab (Kalibriermodell-Weg, nicht K4b): 12 Tests
      schlagen deshalb derzeit fehl.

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

## Phase 8 – Lichtkurven (Exoplaneten, Veränderliche)
- [x] Transitplaner (2026-12-27): `python scripts/transitplan.py 2027` schreibt
      `data/plan/transite_2027.html` und `.csv` (nur lokal). Transite und Minima,
      die samt Vor- und Nachlauf über der Horizontlinie eines Platzes liegen,
      mit Seite der Montierung, Mond und geschätzter Messgenauigkeit.
- [x] Aufnahmereihe (2026-12-27): endet vor Horizont, Meridian und Durchgang unter
      dem Pol; optional „Stern festhalten“ mit kleinen GoTo (nur K4b). Nur
      nachgebildet geprüft, am Himmel noch nicht.
- [x] Lichtkurve gegen Vergleichssterne schon während der Aufnahme, Ergebnis in
      `data/series/<Reihe>/` (Bilder, `messung.csv`, `lichtkurve.csv`)
- [ ] Dunkelbilder und Flats schon in der Lichtkurve in RoboScope verrechnen
- [ ] Umschlagen am Meridian mitten in der Reihe (braucht Firmware K5)

## Später / Ideen (nicht priorisiert)
- [ ] Autostacking / Live-Stacking
- [ ] Autofocus
- [ ] Mehrsterne-Kalibrierung / Modellverfeinerung während der Session
- [ ] Objektkatalog-Integration (Messier, NGC, …) mit Sichtbarkeitsprüfung
- [ ] Wetter-/Dämmerungs-Automatik (Session-Planung)
- [ ] Mehrere Nutzerprofile / Fernzugriff über Internet (VPN)
- [ ] Guiding (falls Zweitkamera vorhanden)
