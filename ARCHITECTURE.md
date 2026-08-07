# Architektur

## Überblick

```
┌─────────────────────┐        WLAN / USB             ┌─────────────────────┐
│   Browser (Laptop / │   ───── HTTP/WebSocket ─────▶ │  Backend (FastAPI)  │
│   später: Handy)    │  ◀──────────────────────────  │  Python, auf Laptop │
└─────────────────────┘                               │  oder Raspberry Pi  │
                                                      └─────────┬───────────┘
                                                                │ USB (seriell)
                                                    ┌───────────┴───────────┐
                                                    │                       │
                                          ┌─────────▼────────┐   ┌──────────▼─────────┐
                                          │ Montierung       │   │ Kamera             │
                                          │ Bresser EXOS II  │   │ ZWO ASI (z. B.     │
                                          │ (GoTo, seriell)  │   │ ASI178MM)          │
                                          └──────────────────┘   └────────────────────┘
```

Das Backend läuft heute auf dem Laptop, später unverändert auf einem Raspberry
Pi, der direkt an der Montierung sitzt. Das Web-Interface im Browser bleibt in
beiden Fällen identisch – es spricht nur über HTTP/WebSocket mit dem Backend,
egal ob dieses auf `localhost` oder im WLAN erreichbar ist.

## Backend-Module (`backend/app/`)

- **`drivers/mount_exos2.py`** – Low-Level-Ansteuerung der EXOS II per USB
  (Basis: bestehendes Exos2-Repo). Bietet Slew, Stop, Positionsabfrage in
  Teleskop-RA/DEC.
- **`drivers/camera_asi.py`** – Ansteuerung der ZWO-ASI-Kameras (Gain,
  Belichtungszeit, Aufnahme, Auslesen als FITS). Über Konfiguration
  austauschbar, damit später andere Kameras genutzt werden können.
- **`platesolve/astap.py`** – Ruft ASTAP lokal auf einem aufgenommenen Bild
  auf und liefert die gelöste RA/DEC, Rotation und Bildmaßstab zurück.
- **`astro/`** – Koordinatentransformationen (RA/DEC ⟷ Alt/Az) für gegebenen
  Standort und Zeitpunkt, auf Basis von `astropy`. Standortdaten (Breite,
  Länge, Höhe) kommen aus der Konfiguration.
- **`calibration/roboscope.py`** – Kernlogik der Selbstausrichtung:
  1. Serie von Testaufnahmen in unterschiedliche Teleskop-RA/DEC-Richtungen
  2. Plate-Solving je Aufnahme → reale RA/DEC zum Aufnahmezeitpunkt
  3. Umrechnung real RA/DEC → Alt/Az (Standort, Zeit)
  4. Ausgleichsrechnung: aus den Tupeln (Teleskop-RA/DEC, Alt/Az) wird die
     tatsächliche Achslage der Montierung (Polhöhen-/Azimutfehler) sowie ein
     RA/DEC-Nullpunkt-Offset bestimmt
  5. Ergebnis = Kalibriermodell, das Teleskop-RA/DEC ⟷ reale Alt/Az bijektiv
     verknüpft, unabhängig von Einnordungsqualität
- **`api/`** – FastAPI-Router, die diese Module als REST/WebSocket-Endpunkte
  für das Web-Interface bereitstellen.

## Konfiguration (`config/`)

Teleskop- und Kamera-Kombinationen werden als Profile hinterlegt (z. B.
`config/telescopes.yaml`): Brennweite, Öffnung, angeschlossene Kamera,
Pixelgröße etc. Das aktive Profil bestimmt Bildmaßstab-Berechnung fürs
Plate-Solving und wird im Web-Interface umschaltbar sein.

## Datenhaltung (`data/`)

- `data/captures/` – aufgenommene Rohbilder (FITS), nicht versioniert
- `data/calibration/` – gespeicherte Kalibriermodelle (Achslage, Offsets,
  Zeitpunkt der Kalibrierung), damit nicht bei jedem Start neu kalibriert
  werden muss

## Offene Design-Entscheidungen

- Wie oft/wann wird die Kalibrierung während einer laufenden Session
  aufgefrischt (Zeitintervall vs. Abweichungsschwelle nach GoTo)?
- Kommunikation Backend ⟷ Frontend für Live-Vorschau: Polling vs. WebSocket
  Streaming.
- ASTAP-Sternkataloge: welche Indexgröße reicht für 70/6-Refraktor + ASI178MM
  (Bildfeld berechnen, passende Indexdateien wählen).
