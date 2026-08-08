# RoboScope

Robotisierung einer Bresser EXOS II Montierung (GoTo, USB-Steuerung) zu einem
selbstausrichtenden Roboter-Teleskop.

## Idee

Klassische GoTo-Montierungen sind auf eine gute manuelle Einnordung angewiesen.
RoboScope dreht das um: Das Teleskop macht eine Serie von Testaufnahmen in
verschiedene Richtungen, bestimmt per Plate-Solving die tatsächlichen
Himmelskoordinaten jeder Aufnahme und rechnet daraus – zusammen mit Datum,
Uhrzeit und Standort – seine eigene Ausrichtung (Alt/Az-Verkippung der
Montierungsachse, Nullpunkt-Offsets in Teleskop-RA/DEC) aus. Damit funktioniert
GoTo zuverlässig, auch wenn die Nordausrichtung nur grob stimmt.

Details zum Kalibrier- und GoTo-Algorithmus: [docs/roboscope_algorithm.md](docs/roboscope_algorithm.md).

## Aktuelle Hardware (Entwicklungssetup)

- Montierung: Bresser EXOS II GoTo, Ansteuerung per USB
- Teleskop: TS-Optics 70 mm f/6 ED Refraktor
- Kamera: ZWO ASI 178 MM, USB (weitere Kameras später konfigurierbar)

Teleskop/Kamera-Kombinationen sind als Profile in [`config/`](config/) hinterlegt,
damit unterschiedliche Setups einfach umgeschaltet werden können.

## Zielarchitektur

- **Backend**: Python (FastAPI), läuft zunächst auf dem Laptop, später auf
  einem Raspberry Pi direkt an der Montierung. Steuert Montierung und Kamera
  per USB, stellt REST/WebSocket-API bereit.
- **Frontend**: Web-Interface (Browser), sodass die Bedienung sowohl lokal als
  auch über WLAN vom Raspberry aus funktioniert.
- **Plate-Solving**: lokal per ASTAP (kein Internet am Standort nötig).

Mehr dazu in [ARCHITECTURE.md](ARCHITECTURE.md).

## Projektstruktur

```
RoboScope/
├── backend/            FastAPI-Anwendung
│   └── app/
│       ├── api/            REST-Endpunkte (Kamera, Montierung, Kalibrierung, GoTo)
│       ├── drivers/         Hardwareanbindung (Montierung, Kamera)
│       ├── platesolve/      ASTAP-Anbindung
│       ├── astro/           Koordinatentransformationen, Standort/Zeit
│       ├── calibration/     RoboScope-Ausrichtungslogik
│       └── models/          Pydantic-Schemas
├── frontend/            Web-Interface
├── config/              Teleskop-/Kamera-Profile
├── data/
│   ├── calibration/     gespeicherte Ausrichtungsmodelle
│   └── captures/        aufgenommene Bilder (FITS), nicht versioniert
├── docs/                Konzept- und Algorithmusdokumentation
├── scripts/             Setup-/Hilfsskripte
└── legacy_exos2/        Ausgangscode aus dem bestehenden Exos2-Repo
```

## Starten

```
scripts/setup_dev.sh                              # einmalig: Environment + config/telescopes.yaml anlegen
uvicorn backend.app.main:app --reload              # Backend starten
```

Web-Interface danach unter [http://localhost:8000](http://localhost:8000) (liefert
`frontend/index.html` gleich mit aus, kein separater Frontend-Server nötig).
Vor dem ersten Start `config/telescopes.yaml` mit den eigenen Standort-/Profildaten
ausfüllen (wird von `setup_dev.sh` aus `config/telescopes.example.yaml` angelegt).

## Status

Projekt-Grundgerüst. Siehe [BACKLOG.md](BACKLOG.md) für den aktuellen
Entwicklungsplan und zurückgestellte Features (z. B. Autostacking).
