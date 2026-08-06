# RoboScope – Claude-Projekt-Setup

## Custom Instructions (Projekt-Anweisungen)

```
RoboScope: Ich baue mein manuelles Teleskop (Bresser EXOS II GoTo-Montierung,
TS-Optics 70/420 ED Refraktor, ZWO ASI178MM Kamera) zu einem sich selbst
ausrichtenden Roboter-Teleskop um. Backend: Python/FastAPI, liefert auch das
Web-Frontend (einzelne HTML-Datei, Schwarz/Rot-Nachtsicht-Design) aus.
Läuft aktuell auf meinem MacBook, später auf einem Raspberry Pi am Teleskop.

Kernfeature (noch nicht fertig): RoboScope-Kalibrierung - Testaufnahmen in
verschiedene Richtungen, Plate-Solving, daraus zusammen mit Zeit/Standort die
tatsächliche Achsausrichtung der Montierung und den RA/DEC-Nullpunkt-Offset
bestimmen, damit GoTo auch bei unperfekter Poleinnordung genau trifft.

Konventionen: Kommentare und Commit-Messages auf Deutsch, Code/Bezeichner auf
Englisch. Teleskop-RA/DEC (wie die Montierung sie zählt) vs. reale
Himmels-RA/DEC sind zwei verschiedene Dinge - siehe docs/roboscope_algorithm.md.
Cross-Plattform-Themen (ASI-SDK .so/.dylib/.dll, seriele Portnamen) sind schon
gelöst, siehe camera_asi.py/mount_exos2.py.

Aktueller Stand: Kamera- und Montierungssteuerung laufen mit echter Hardware.
Plate-Solving/Kalibrierung (Phase 3/4) sind die nächsten Schritte - siehe
BACKLOG.md für Details.
```

## Projektwissen (Dateien hochladen)

Orientierung:
- README.md
- ARCHITECTURE.md
- BACKLOG.md
- docs/roboscope_algorithm.md

Backend-Kern:
- backend/app/main.py
- backend/app/config.py
- backend/app/models/schemas.py

Hardware-Treiber (die kniffligsten Teile):
- backend/app/drivers/camera_asi.py
- backend/app/drivers/mount_exos2.py

API:
- backend/app/api/camera.py
- backend/app/api/mount.py
- backend/app/api/goto.py
- backend/app/api/calibration.py

Astro/Kalibrierung/Plate-Solving (Phase 3/4, teils Gerüst):
- backend/app/astro/coordinates.py
- backend/app/astro/site.py
- backend/app/astro/catalog.py
- backend/app/calibration/roboscope.py
- backend/app/platesolve/astap.py

Frontend:
- frontend/index.html

= 19 Dateien, passt unter das 20-Dateien-Limit von Claude Projects.

Bewusst weggelassen: config/telescopes.yaml (persönliche Standortdaten),
legacy_exos2/ (überholter Rohcode, nur noch Referenz), backend/tests/,
pyproject.toml/uv.lock (Dependency-Liste, wenig Kontextwert für Gespräche).
Bei Bedarf später einzeln nachreichen, z. B. wenn's um Tests geht.
