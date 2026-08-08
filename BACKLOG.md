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
- [x] Dark-/Flat-Unterstützung: Frame-Typ (Light/Dark/Flat) je Aufnahme im
      FITS-Standard-Header `IMAGETYP` (Konvention aus INDI/Ekos, N.I.N.A. &
      Co., wird von Stacking-Software wie Siril/DeepSkyStacker automatisch
      gelesen) - der Header ist die maßgebliche Stelle, nicht der Dateiname.
      Light-Dateinamen bleiben unverändert (`<timestamp>.fits`); Dark/Flat
      bekommen zusätzlich einen Namens-Suffix (`<timestamp>_dark.fits`,
      `..._flat.fits`) zur Wiedererkennung z. B. im Finder - der Zeitstempel
      bleibt vorne, Sortierung bleibt dadurch korrekt chronologisch.
      `POST /api/camera/capture-batch` (`frame_type`, `count`) nimmt mehrere
      Aufnahmen desselben Typs hintereinander auf, da Darks/Flats in der
      Praxis immer als Stapel für einen späteren Median-Stack aufgenommen
      werden. Dark/Flat bekommen bewusst NIE eine Teleskop-Position
      (SCOPERA/SCOPEDEC) eingebettet, auch bei verbundener Montierung - die
      wäre bedeutungslos (Objektivdeckel drauf bzw. Wandaufnahme) und würde
      sie sonst versehentlich zu RoboScope-Kalibrierpunkten machen können;
      `api/calibration.py` (`_usable_samples()`) filtert zusätzlich explizit
      auf `frame_type == LIGHT` als zweite Absicherung. Bewusst NICHT über
      das "Zielobjekt"-Feld gesteuert (kein GoTo/Zielbezug für Dark/Flat
      nötig - das Aufnehmen in der Kamera-Sektion löst ohnehin nie ein GoTo
      aus), sondern über einen eigenen kleinen Frame-Typ-/Anzahl-Umschalter
      ("Kalibrierbilder") direkt in der Kamera-Sektion. Aufnahmenliste im
      Web-Interface zeigt den Typ als eigene Spalte/Badge.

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
- [x] Recherche (2026-08-08, Anlass: Sync-Button im Web-Interface schien
      wirkungslos): der native Sync-Befehl der EXOS-II-Handbox-Firmware
      (Kommando 0x24, gleiches Format wie GoTo - wird von `Exos2Mount.sync()`
      korrekt so gesendet) funktioniert auf echter Hardware offenbar generell
      nicht zuverlässig, unabhängig von unserer Implementierung. Quelle: der
      Referenz-Treiber github.com/kneo/indi-bresserexos2 baut in
      `SerialCommand.cpp` zwar eine korrekte Sync-Nachricht, der Aufruf, der
      sie an die Montierung sendet, ist in `ExosIIMountControl.hpp::Sync()`
      **auskommentiert** - der Treiber-Autor hat den echten Hardware-Sync
      also ausprobiert und wieder verworfen. Stattdessen rechnet der Treiber
      Sync rein intern in Software: Differenz zwischen zuletzt per GoTo
      kommandierter und vom Nutzer angegebener "wahrer" Position wird als
      Offset gespeichert und bei künftigen GoTos/Positionsmeldungen verrechnet
      - die Montierung selbst bekommt davon nichts mit. Passend dazu die
      Projekt-FAQ (Documentation/FAQ.md): "The sync function only works when:
      Tracking an object, When the hand box direction keys were used to
      adjust pointing of the telescope. If you use the direction keys in a
      planetary software issuing the sync command will do nothing." Im
      Quellcode (`OnPointingCoordinatesReceived`, State `Tracking`) zeigt
      sich auch warum: die interne Sync-Basis wird nur bei einer KLEINEN
      Positionsänderung während des Trackings aktualisiert (Fingerabdruck
      einer manuellen Handbox-Pfeiltasten-Korrektur) - ein per Software
      gesendeter Sync-Befehl trifft dieses schmale Fenster typischerweise
      nicht.
      Konsequenz für RoboScope: der "Sync (Position setzen)"-Button in der
      Montierungssteuerung ist auf echter Hardware wahrscheinlich meist
      wirkungslos - kein Bug in `Exos2Mount.sync()` (sendet bytegenau das
      richtige Kommando), sondern eine Firmware-Eigenheit, die auch der
      deutlich ausgereiftere Referenz-Treiber nicht in den Griff bekommen
      hat. Betrifft NICHT die eigentliche RoboScope-Kalibrierung
      (`model.json`/`real_to_scope()`) oder Feinzentrieren/Serienaufnahme
      (`move_relative()`/`slew_to()`) - die verwenden `sync()` nirgends und
      lösen dieselbe Aufgabe (Korrektur zwischen Teleskop- und realen
      Koordinaten) bereits vollständig in Software, im Prinzip wie der
      Referenz-Treiber-Trick, nur robuster über mehrere Plate-Solve-Punkte
      statt eines einzelnen unsicheren Sync-Aufrufs. Noch nicht behoben/
      umgesetzt - reine Klärung der Ursache bisher, siehe Chat vom
      2026-08-08. Mögliche künftige Optionen: Button entfernen/als
      "unzuverlässig" kennzeichnen, oder einen echten Software-Sync (Offset
      wie beim Referenz-Treiber, aber in RoboScope statt in der Firmware)
      nachbauen.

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
- [x] Automatisierter Kalibrier-Workflow: `POST /api/calibration/auto-run`
      fährt eine Serie fest konfigurierter Alt/Az-Richtungen nacheinander an
      (`config/telescopes.yaml`, `auto_calibration.points` - Az wie überall
      in RoboScope von Nord=0° über Ost/Süd/West gezählt), fotografiert und
      löst jede, und fittet am Ende automatisch über alle tauglichen
      Aufnahmen (auch bereits vorhandene manuelle Punkte - dieselbe
      `_fit_and_persist()`-Logik wie `POST /fit`). Bewusst Alt/Az statt
      RA/DEC als Konfigurationsformat: eine Alt/Az-Position bleibt an einem
      festen Standort über die Zeit gültig (wandert nicht durch den Himmel),
      wichtig für Beobachtungsplätze mit eingeschränkter Horizontsicht - vier
      Beispielpunkte in `telescopes.example.yaml`/`telescopes.yaml` für genau
      so einen Fall (Nordwesten 45°, Zenit, Süden 45°, Südwesten 35°).
      Einzelne fehlgeschlagene Punkte (GoTo/Aufnahme/Solve, z. B. Wolke)
      brechen den Lauf nicht ab, sondern werden übersprungen und im Ergebnis
      vermerkt. Läuft synchron durch (wie `POST /api/goto/center`), kein
      eigener Fortschritts-Stream - das Web-Interface zeigt Zwischenschritte
      erst nach Abschluss als Tabelle an.
      Zielberechnung für die Alt/Az-Punkte braucht ein Kalibriermodell (um
      Alt/Az → Teleskop-RA/DEC umzurechnen) - beim allerersten Lauf, wenn
      noch keins existiert, wird ersatzweise **perfekte Poleinnordung**
      angenommen (`CalibrationModel.identity()`, Rotation = Einheitsmatrix,
      kein Polfehler/RA-Offset): Teleskop-RA/DEC wird dabei 1:1 wie reale
      RA/DEC behandelt, exakt der "so tun, als wäre sie echt"-Trick aus der
      eigentlichen Ausgleichsrechnung, nur ohne jede gemessene Korrektur.
      Eine grobe Näherung nur für die erste, grobe Zielrichtung - der Fit am
      Ende desselben Laufs ersetzt sie durch die echte, gemessene
      Kalibrierung. Existiert schon ein Kalibriermodell, wird dessen
      `real_to_scope()` für die Zielberechnung verwendet statt der Annahme.
- [x] Session-Handling: das Teleskop wird zwischen Beobachtungen an
      verschiedenen Tagen ab- und wieder aufgebaut, danach ist die
      tatsächliche Achsfehlstellung eine andere - `POST
      /api/calibration/session/new` startet eine neue Beobachtungs-Session
      (`backend/app/session.py`, ID + Startzeitpunkt in
      `data/calibration/session.json`). Ab sofort bekommt jede Aufnahme
      (Light UND Dark/Flat, siehe `api/camera.py`: `_do_capture()`)
      zusätzlich einen `SESSION`-FITS-Header; `_usable_samples()` filtert,
      falls eine Session aktiv ist, zusätzlich auf "gehört zur aktuellen
      Session" - ältere Aufnahmen (frühere Session oder ganz ohne
      Session-ID) fallen automatisch aus der Kalibrierpunkte-Auswahl.
      Wichtiger noch: `POST /session/new` archiviert dabei ein bestehendes
      `model.json` (umbenennen zu `model_previous_<session_id>.json`, nicht
      löschen) - die beim letzten Fit gefundene Achsfehlstellung gehört zum
      vorherigen physischen Aufbau und ist danach ungültig. GoTo
      (`api/goto.py`: `_load_calibration()`) lehnt danach sauber mit 409 ab,
      bis erneut kalibriert wurde; der automatische Kalibrier-Workflow
      (`POST /auto-run`) fängt in dem Fall automatisch wieder bei der
      Annahme perfekter Poleinnordung an (`_load_existing_or_identity()`).
      Ohne je gestartete Session ändert sich am bisherigen Verhalten nichts
      (rückwärtskompatibel zu alten Aufnahmen ohne `SESSION`-Header).
      Web-Interface: Session-Status + "Neue Session starten"-Button
      (mit Bestätigungsdialog) oben in der Kalibrierungs-Sektion.
- [ ] Automatische Auswahl sinnvoller Kalibrier-Richtungen (Verteilung am
      Himmel, Vermeidung von Horizontnähe/Bäumen etc.) - aktuell feste,
      manuell in der Config eingetragene Punkte; eine automatische Auswahl
      (z. B. dynamisch je nach Tageszeit/Jahreszeit optimal verteilt) ist
      nicht implementiert.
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
      (`astro/catalog.py`: `resolve_target()`). Zwei Wege je nach Objekt:
      Sterne/Deep-Sky (Messier/NGC/Eigennamen) über Sesame-Namensauflösung
      (braucht Internet, ortsfeste Position); Sonne/Mond/Planeten (Merkur bis
      Neptun, deutsche und englische Namen) über die eingebaute astropy-
      Ephemeride (`get_body()`, "builtin", kein Download/Internet nötig,
      Standort-/zeitabhängige Berechnung, da diese Objekte sich relativ zum
      Fixsternhimmel bewegen). Genauigkeit der Ephemeride ca. 1 Bogenminute -
      für GoTo + anschließendes Feinzentrieren ausreichend. Pluto sowie
      Asteroiden/Kometen (noch) nicht unterstützt - bräuchten Bahnelemente +
      JPL-Horizons-Anbindung (zusätzliche Abhängigkeit, Internet nötig).
- [x] Alt/Az → Teleskop-RA/DEC unter Verwendung des Kalibriermodells
      (`CalibrationModel.real_to_scope()`)
- [x] Anfahren des Ziels - `POST /api/goto/target` (Name ODER RA/DEC),
      lehnt ohne vorhandene Kalibrierung mit 409 ab, prüft berechnete
      Teleskop-Koordinaten gegen den gültigen Bereich der Montierung.
      Web-Interface: neue Sektion "RoboScope-GoTo" (Zielname eingeben,
      "Ziel anfahren"-Button, Anzeige realer + angefahrener Koordinaten).
- [x] Verifikation/Feinzentrieren nach GoTo per erneutem Plate-Solve -
      `POST /api/goto/center`: nimmt auf, löst, fährt den gemessenen
      Restfehler direkt als Teleskop-RA/DEC-Delta an (kein Umweg über das
      Kalibriermodell), wiederholt bis Toleranz oder max_iterations.
      Hintergrund: Feldtest zeigte einen systematischen Restfehler bei M51,
      der auch mit vielen zusätzlichen Kalibrierpunkten nicht kleiner wurde
      - Verdacht auf mechanischen Schrittverlust (Balance) statt
      Kalibrierungsfehler, siehe Chat vom 2026-08-07. Da so ein Fehler die
      Teleskop-RA/DEC selbst verfälscht, kann ihn kein Rotationsmodell
      reparieren - die empirische Delta-Korrektur schon, weil sie das
      tatsächliche Solve-Ergebnis nutzt statt eines Modells davon.
      Web-Interface: ursprünglich ein einzelner "Feinzentrieren"-Button
      (automatischer Loop bis Konvergenz), seit Bug 3 (siehe unten,
      2026-08-09) ersetzt durch "Feinzentrieren: Schritt" + "Nächster
      Schritt" - ein Schritt pro Klick, `POST /api/goto/center-step`, kein
      automatischer Loop mehr.
- [x] Nachführung / periodische Korrektur ("Serienaufnahme") - `POST
      /api/goto/series/start` startet einen Hintergrund-Thread
      (`_SeriesRunner` in `api/goto.py`), der unbegrenzt Aufnahme → Solve →
      Delta-Nudge gegen ein festes Ziel wiederholt (dieselbe Delta-Nudge-
      Logik wie Feinzentrieren, aber OHNE Abbruch bei erreichter Toleranz
      oder nach max_iterations), bis `POST /series/stop`. Gleicht damit nicht
      nur die anfängliche Positionierung aus, sondern auch die zeitliche
      Drift durch unvollkommene Poleinnordung/Nachführung ("Periodische
      Korrektur", ursprünglich als eigener Punkt hier gelistet - beide
      Punkte deckt dasselbe Feature ab). De facto eine Art Autoguiding ohne
      Guidingkamera: nutzt das Hauptbild + Plate-Solving statt
      Sternverfolgung, entsprechend langsamer (Belichtung + Solve-Dauer pro
      Runde statt Sub-Sekunden-Guiding), aber ohne zusätzliche Hardware.
      Läuft unabhängig davon, ob Solving gerade möglich ist - schlägt eine
      Runde fehl (z. B. tagsüber ohne Sterne, durchziehende Wolke), wird sie
      übersprungen und die nächste Runde erneut versucht, kein Absturz.
      `GET /series/status` liefert laufenden Zustand (Runde, letzter
      Restfehler, letzte Fehlermeldung, History der letzten 50 Schritte) für
      Live-Polling im Web-Interface. Web-Interface: Block "Serienaufnahme"
      mit Start/Stopp und Live-Anzeige - sitzt in der Kamera-Sektion direkt
      unter der Einzelbelichtung (nutzt aber weiterhin das Zielfeld der
      RoboScope-GoTo-Sektion, siehe dort).
- [x] "Shoot-and-forget"-Bug beim Einschwingen behoben (gefunden 2026-08-08,
      Taghimmel-Testlauf des automatischen Kalibrier-Workflows, keine
      auswertbaren Bilder - Verdacht: Aufnahme startet, bevor das Teleskop
      überhaupt am Ziel angekommen ist). Ursache: `_wait_for_settle()`
      (api/goto.py) erkannte "eingeschwungen" bisher rein daran, dass zwei
      aufeinanderfolgende Positionsmeldungen gleich sind - die Montierung
      meldet ihre Position aber nur ca. 1x/s von sich aus (siehe
      mount_exos2.py); kommt zwischen dem (Fire-and-Forget-)GoTo-Kommando
      und der ersten Meldung, die die neue Bewegung widerspiegelt, eine
      Verzögerung, lasen die ersten Abfragen noch den alten, unveränderten
      Positions-Cache - das sah fälschlich schon "stabil" aus, obwohl das
      Teleskop gerade erst losfährt. Fix: `_wait_for_settle()` bekommt jetzt
      optional die tatsächlich angefahrene Zielposition und verlangt
      zusätzlich zur Stabilität, dass die gemeldete Position auch (grob,
      0.5° Toleranz - exakt zentriert das ohnehin Feinzentrieren/Plate-
      Solving danach) in deren Nähe liegt. Betraf alle drei Aufrufer:
      automatischer Kalibrier-Workflow (`auto_run()`), Feinzentrieren
      (`goto_center()`), Serienaufnahme (`_SeriesRunner._run()`). Best-effort
      wie zuvor - Timeout führt weiterhin nur zu einer Log-Warnung, kein
      Abbruch.
- [x] Nachfix zum Shoot-and-forget-Bug (2026-08-09, Symptom war nach dem
      ersten Fix bei Feinzentrieren/Serienaufnahme weiter beobachtbar): der
      reine Ziel-Nähe-Check hat einen blinden Fleck bei KLEINEN
      Korrekturbewegungen - deren Ziel-Toleranz (0.5°, siehe oben) ist
      großzügiger als die eigentliche Korrektur selbst (Feinzentrieren/
      Serienaufnahme justieren oft nur wenige Bogenminuten nach), die ALTE
      Position liegt also schon vor jeder Bewegung "in Zielnähe". Fix:
      `_wait_for_settle()` bekommt zusätzlich optional die Position
      UNMITTELBAR VOR der Bewegung (`start_ra_hours`/`start_dec_deg`) und
      verlangt jetzt zusätzlich, dass sich die gemeldete Position tatsächlich
      um mehr als ein kleines Rausch-Maß (Default 45", `motion_detect_
      arcsec`) von dieser Startposition entfernt hat, BEVOR Stabilität
      überhaupt gezählt wird - skalenunabhängig, schließt eine unveränderte
      "Dead-Time"-Meldung unabhängig von der Bewegungsgröße aus (derselbe
      Trick, den der Referenz-Treiber github.com/kneo/indi-bresserexos2 zur
      Slewing/Tracking-Unterscheidung nutzt: Geschwindigkeits-/Änderungs-
      schwelle statt Zieldistanz). Zusätzlich wartet `POST /api/goto/target`
      jetzt selbst (serverseitig, best-effort) auf das Einschwingen, bevor
      die Antwort zurückkommt - vorher lief das GoTo komplett fire-and-forget
      durch, und ein direkt anschließendes Feinzentrieren konnte seine erste
      Aufnahme (die, anders als alle Folge-Iterationen, gar keinen Wartepunkt
      hatte) mitten in der Bewegung starten. Betrifft dieselben vier
      Aufrufer wie oben plus neu `goto_target()`.
- [x] Bug 3 (2026-08-09, Feldtest auf Arcturus): trotz Bug-1+2-Fix blieb der
      Restfehler über 3 automatische Feinzentrieren-Iterationen (`POST
      /center`) praktisch konstant (~6700"-7100" statt sinkend) - Korrekturen
      wurden berechnet und gesendet, kamen aber offenbar nicht physisch an.
      Verdacht: bei größerem Restfehler (hier ~1.9°) braucht die Montierung
      für die Korrekturbewegung länger als der damalige Timeout (20s) -
      `_wait_for_settle()` gab auf, bevor die Bewegung fertig war, die
      NÄCHSTE Iteration schickte ihre eigene Korrektur an eine noch
      beschäftigte Montierung, die das "dumme" Protokoll (kein Queueing,
      keine Bestätigung) vermutlich einfach verwarf. Da die tatsächliche
      Slew-Geschwindigkeit unbekannt ist (Raten am Timeout also grundsätzlich
      fragil), zwei Maßnahmen:
      1. Default-Timeout in `_wait_for_settle()` großzügig auf 90s angehoben
         (`auto_calibration.settle_timeout_s` in `config/telescopes.yaml`
         ebenso) - Sicherheitsnetz für die weiterhin automatischen Pfade
         (`auto_run()`, `goto_target()`, `_SeriesRunner`, die weiterhin
         vorhandene automatische `POST /center`-Variante).
      2. Neu: `POST /api/goto/center-step` - EIN Feinzentrier-Schritt pro
         Aufruf (Aufnahme -> Solve -> ggf. Korrektur senden -> sofort
         antworten), OHNE jedes interne Warten/Timeout-Raten. Das Web-
         Interface ersetzt den bisherigen automatischen "Feinzentrieren"-
         Button durch "Feinzentrieren: Schritt" + "Nächster Schritt" - der
         nächste Schritt wird erst ausgelöst, wenn der Mensch per Auge
         bestätigt (durch den Klick selbst), dass die Montierung wirklich
         stillsteht. Das ist jetzt die empfohlene Variante für interaktive
         Nutzung; `POST /center` (voll automatisch) bleibt als Backend-
         Endpunkt bestehen (z. B. für Skripte/unbeaufsichtigten Betrieb),
         wird aber im Web-Interface nicht mehr verwendet.
- [ ] Bug 4 (2026-08-08/09, Feldtest auf M13, dann Nachttest): Bug-3-Fix hat
      NICHT geholfen - selbst mit dem neuen, rein manuellen `/center-step`-
      Workflow (der jedes Timing-Problem ausschließt, da jeder Schritt erst
      per Klick ausgelöst wird) blieb die Teleskop-Position über 4 bestätigte
      Schritte hinweg exakt gleich. Test ergab: auch das Nudge-Pad bewegt
      beim ZWEITEN Klick in Folge nichts mehr - Bug ist also nicht
      Feinzentrieren-spezifisch, sondern betrifft `slew_to()`/das goto-
      Kommando (0x23) allgemein. Ein manueller "Stop"-Klick unmittelbar vor
      dem zweiten Nudge hatte das Problem im Test zuverlässig behoben, ABER:
      der daraus abgeleitete automatische Fix (`Exos2Mount.slew_to()`
      schickt vor jedem "goto" selbst ein "stop") wurde im Nachttest an
      echten Sternen wieder VERWORFEN - er machte es schlimmer, die
      Montierung blieb komplett stehen (Handcontroller auf STOP, keine
      Bewegung mehr durch nichts). Vermutlich braucht die Steuerung nach
      einem Stop eine Pause, bevor sie das nächste Kommando annimmt - der
      manuelle Test hatte diese Pause (zwei getrennte Klicks), der
      automatische Fix (Stop direkt gefolgt von Goto ohne Pause) nicht.
      Zurückgesetzt auf reines Fire-and-Forget-goto ohne automatisches Stop
      davor (siehe mount_exos2.py). Weiterhin ungelöst - nächster Versuch
      erst mit expliziter Pause zwischen Stop und Goto, und nur nach
      Rücksprache/Test an echter Hardware, nicht mehr blind per Ferndiagnose.
- [ ] Mechanische Ursache des im Feldtest beobachteten Restfehlers klären
      (Balance-Check in RA/DEC, ggf. Backlash-Kompensation der Handbox
      justieren) - Feinzentrieren behebt nur das Symptom pro GoTo, nicht
      die Ursache. Arbeitshypothese (Stand 2026-08-07, große Kalibriersession
      mit 108 Samples, RMS ~1,4° statt der früheren ~905" bei 7 Punkten):
      nicht optimal ausbalancierte Montierung führt zu verlorenen
      Steuerimpulsen, die sich über die Session hinweg aufaddieren - würde
      erklären, warum der Fehler mit mehr/späteren Kalibrierpunkten größer
      statt kleiner wird. Funktional bislang unkritisch, da Feinzentrieren
      (Delta-Nudge) den Restfehler pro GoTo trotzdem zuverlässig ausgleicht.
      Praktische Konsequenz: beim Teleskop-Aufbau auf gutes Gleichgewicht in
      RA und DEC achten, um das Aufsummieren von Schrittverlusten von
      vornherein zu vermeiden.

## Phase 6 – Web-Interface
- [x] Grundgerüst: FastAPI liefert `frontend/index.html` unter `/` mit aus,
      blendfreies Schwarz/Rot-Schema, Vorschaubilder rot getönt
- [x] Kamerasteuerung (Gain, Belichtung, Aufnahme, Vorschau, FITS-Download)
- [x] Montierungssteuerung (manuell + GoTo) - Sektion "Montierung" (Connect,
      GoTo, Sync, Stop, Parken, Nudge-Pad) links oben, "RoboScope-GoTo"
      (Zielname/RA-DEC, Feinzentrieren) direkt darunter in derselben Spalte.
      Serienaufnahme (nutzt dasselbe Zielfeld) sitzt aus Bediensicht bei den
      Kamera-Aufnahmefunktionen, siehe Kamera-Sektion weiter unten.
- [x] Kalibrier-Workflow (Serie starten, Ergebnis) - "Automatischen
      Kalibrier-Workflow starten"-Button in der Kalibrierungs-Sektion, ruft
      `POST /api/calibration/auto-run` auf. Läuft synchron durch, daher kein
      Live-Fortschritt pro Punkt während der Lauf noch läuft (nur ein
      "läuft..."-Hinweis) - nach Abschluss Tabelle mit Ziel-Alt/Az, berechneter
      Teleskop-RA/DEC und Solve-Ergebnis pro Punkt, plus aktualisiertem
      Kalibrierergebnis, falls genug Punkte erfolgreich waren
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
