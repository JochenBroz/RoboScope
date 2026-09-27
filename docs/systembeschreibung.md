# Systembeschreibung RoboScope

Stand: September 2026 – Aufbau im Keller, Raspberry Pi direkt am Tubus
montiert. Beschreibt die Hardware, die Schnittstellen zwischen den
Teilsystemen und die Kabelführung. Software-Details stehen in
[ARCHITECTURE.md](../ARCHITECTURE.md), die Installation in
[installation_raspberry_pi.md](installation_raspberry_pi.md).

![Aufbau im Keller](images/setup_keller_2026-09.jpg)

## 1. Systemübersicht

RoboScope besteht aus fünf Teilsystemen:

| Teilsystem | Komponenten | Aufgabe |
|---|---|---|
| **Optik** | TS-Optics 70/420 ED Refraktor; Nikkor 28–80 mm G (Sucher, geplant) | Himmelsausschnitt abbilden |
| **Kameras** | ZWO ASI178MM (Hauptkamera); Raspberry Pi HQ Camera (Sucher, geplant) | Bilder für Plate-Solving, Fokussieren, Beobachtung |
| **Montierung** | Bresser EXOS II GoTo mit Handsteuerbox, Stahlstativ, Gegengewicht | Ausrichten und Nachführen |
| **Steuerrechner** | Raspberry Pi 5 (Hostname `telescope`) mit Aktivkühler, am Tubus | Backend, Web-Frontend, Plate-Solving, Kalibrierung |
| **Stromversorgung** | Steckdosenleiste am Stativbein, 27-W-USB-C-Netzteil, Netzteil Montierung | Versorgung aller Verbraucher |

Bedient wird über einen Browser (Laptop/Handy) per WLAN.

```mermaid
flowchart LR
    subgraph OTA["Tubus (bewegt sich mit RA- und DEC-Achse)"]
        TEL["TS 70/420 ED"] -- "Okularauszug" --> ASI["ZWO ASI178MM"]
        NIK["Nikkor 28-80 G"] -- "Nikon F → CS-Adapter (3D-Druck)" --> HQ["Pi HQ Camera"]
        ASI -- "IF-02: USB 3.0" --> PI["Raspberry Pi 5"]
        HQ -. "IF-03: CSI-2 (geplant)" .-> PI
    end
    PI -- "IF-04: USB / seriell 9600 Bd" --> HC["EXOS II Steuerung"]
    HC -- "Motorkabel" --> MOT["RA-/DEC-Motoren"]
    BR["Browser"] <-- "IF-01: WLAN, HTTP :8000" --> PI
    P230["230 V Steckdosenleiste"] -- "IF-05" --> PSU5["USB-C-Netzteil 27 W"]
    P230 -- "IF-06" --> PSU12["Netzteil Montierung"]
    PSU5 -- "5 V / 5 A USB-C" --> PI
    PSU12 -- "12 V DC" --> HC
```

## 2. Optisches System

### 2.1 Hauptoptik: TS 70/420 ED + ASI178MM

| Größe | Wert |
|---|---|
| Öffnung / Brennweite | 70 mm / 420 mm (f/6) |
| Sensor | Sony IMX178, mono, 3096 × 2080 Pixel, 2,4 µm |
| Sensorfläche | 7,4 × 5,0 mm |
| Bildfeld | ca. 61′ × 41′ (1,0° × 0,68°) |
| Pixelskala | 1,18″/px berechnet, 1,17″/px gemessen (ASTAP, Feldtest Arcturus) |
| Plate-Solving | ASTAP mit Sterndatenbank D50 |

Die Kamera sitzt über den Okularauszug im Primärfokus. Das Bildfeld von
etwa einem Grad bestimmt die Anforderungen an Plate-Solving und GoTo: Nach
einem GoTo muss das Ziel innerhalb von ±30′ liegen, damit es im Bild ist.

### 2.2 Sucheroptik (geplant): Nikkor 28–80 mm G + Pi HQ Camera

Der Adapter aus dem Projekt Raspy-FMount (3D-Druck, CS-Gewinde-Variante)
verbindet das Nikon-F-Bajonett mit der CS-Fassung der HQ Camera. Er
überbrückt die Differenz der Auflagemaße: 46,5 mm (Nikon F) − 12,5 mm (CS)
= 34,0 mm.

| Brennweite | Bildfeld | Pixelskala |
|---|---|---|
| 28 mm | ca. 12,8° × 9,6° | 11,4″/px |
| 50 mm | ca. 7,2° × 5,4° | 6,4″/px |
| 80 mm | ca. 4,5° × 3,4° | 4,0″/px |

Sensor: Sony IMX477, Farbe, 4056 × 3040 Pixel, 1,55 µm (6,3 × 4,7 mm).

Das Sucherbild ist rund 13- bis 150-mal größer (Fläche) als das Bild der
Hauptkamera. Damit sind möglich:

- **Grobe Positionsbestimmung**, auch bei großer Fehlstellung (Solve in
  Sekunden mit kleinem Suchradius statt Ganzer-Himmel-Blindsolve)
- **Nachführung/Zentrierung**, wenn das Ziel außerhalb des Hauptbildfelds
  liegt

Voraussetzung: Die Achsen von Sucher und Hauptoptik müssen etwa parallel
stehen. Der Restversatz lässt sich über gleichzeitiges Plate-Solving beider
Kameras einmessen und muss nicht mechanisch justiert werden. Details folgen
in einem eigenen Konzept.

## 3. Mechanik

| Baugruppe | Beschreibung |
|---|---|
| Montierung | Bresser EXOS II GoTo, deutsche Montierung, Gegengewicht auf Stange |
| Stativ | Stahlstativ mit Zubehörablage |
| Tubusbefestigung | Rohrschellen auf Prismenschiene |
| Raspberry Pi | Am Tubus auf Halterung, Aktivkühler |
| Sucher | Nikkor + HQ Camera parallel zum Tubus, über Adapter (3D-Druck) |
| Hauptkamera | ASI178MM im Okularauszug |

Pi, Sucherobjektiv und Kabel bringen zusätzliches Gewicht auf die
Tubusseite. Die Balance in RA und DEC nach jedem Umbau neu einstellen –
eine unausgewogene Last verschlechtert GoTo-Genauigkeit und Nachführung.

## 4. Stromversorgung

| Verbraucher | Versorgung | Spannung | Bemerkung |
|---|---|---|---|
| Raspberry Pi 5 | 27-W-USB-C-Netzteil | 5 V / 5 A | Ab 5 A gibt der Pi bis 1,6 A an seine USB-Ports ab, sonst nur 600 mA |
| ASI178MM | über USB 3.0 vom Pi | 5 V | Ungekühlte Kamera, kein eigenes Netzteil nötig |
| HQ Camera | über CSI-Kabel vom Pi | 3,3 V | – |
| USB-Seriell zur Montierung | über USB vom Pi | 5 V | – |
| EXOS II Montierung | eigenes Netzteil | 12 V DC | Wert und Stecker am Netzteil prüfen |

Beide Netzteile hängen an der Steckdosenleiste am Stativbein. Im Feld wird
später eine Akkulösung nötig (z. B. 12-V-Akku mit 5-V/5-A-Wandler für den
Pi). Dafür Stromaufnahme im Betrieb messen.

## 5. Schnittstellen

### 5.1 Übersicht

| ID | Von | Nach | Physisch | Protokoll / Daten | Status |
|---|---|---|---|---|---|
| IF-01 | Browser | Raspberry Pi | WLAN | HTTP/REST + MJPEG-Livebild, Port 8000 | in Betrieb |
| IF-02 | ASI178MM | Raspberry Pi | USB 3.0 (blauer Port) | ZWO ASI SDK (libusb), RAW16 | in Betrieb |
| IF-03 | HQ Camera | Raspberry Pi | CSI-2 Flachbandkabel | libcamera / Picamera2 | geplant |
| IF-04 | Raspberry Pi | EXOS II | USB → seriell | Bresser-Protokoll, 9600 Bd | in Betrieb |
| IF-05 | 230 V | Pi-Netzteil | Netzkabel | – | in Betrieb |
| IF-06 | 230 V | Montierungs-Netzteil | Netzkabel | – | in Betrieb |
| IF-07 | Backend | ASTAP | Prozessaufruf | `astap_cli` auf FITS-Datei | in Betrieb |
| IF-08 | Backend | Zeitquelle | Systemuhr | chrony (NTP), RTC | in Betrieb |

### 5.2 IF-01: Browser ↔ Backend

- Adresse: `http://telescope.local:8000`
- Frontend: statische Seite `frontend/index.html`, vom Backend ausgeliefert
- REST-Endpunkte unter `/api/camera`, `/api/mount`, `/api/calibration`,
  `/api/goto`; Livebild als MJPEG-Stream (`/api/camera/live`)
- Montierungsstatus wird vom Frontend alle 3 s abgefragt
- Im Feld: WLAN-Hotspot des Pi (siehe Installationsanleitung)

### 5.3 IF-02: ASI178MM ↔ Raspberry Pi

- Treiber: `backend/app/drivers/camera_asi.py` (zwoasi-Bindings)
- Bibliothek: `/usr/local/lib/libASICamera2.so` (armv8), per
  `ASI_SDK_LIB_PATH` gesetzt
- Zugriffsrechte und USB-Puffer: udev-Regel `asi.rules`
- Bildformat: RAW16, volle Auflösung → ca. 12,9 MB pro Rohbild
- Einstellungen: Gain (Default 250), Belichtungszeit (Default 2 s)
- Ablage: FITS in `data/captures/`, mit Teleskop-RA/DEC im Header
  (`SCOPERA`/`SCOPEDEC`)

### 5.4 IF-03: HQ Camera ↔ Raspberry Pi (geplant)

- Der Pi 5 hat Mini-CSI-Buchsen (22-polig), die HQ Camera eine 15-polige
  Buchse → Adapterkabel 15/22 Pin nötig
- Ansteuerung über libcamera/Picamera2; noch nicht im Backend
- Das Flachbandkabel läuft kurz am Tubus, keine Bewegung zwischen Kamera
  und Pi

### 5.5 IF-04: Raspberry Pi ↔ EXOS II

- Treiber: `backend/app/drivers/mount_exos2.py`, Referenz:
  INDI-Treiber `kneo/indi-bresserexos2`
- Serielle Parameter: 9600 Baud, Timeout 0,5 s
- Port: automatische Erkennung (`/dev/ttyUSB*`, `/dev/ttyACM*`), fest
  setzbar über `mount.port` oder `MOUNT_SERIAL_PORT`
- Rahmenformat: 13 Byte, Kopf `55 AA 01 09`
- Die Montierung sendet ihre Position von sich aus etwa einmal pro Sekunde
  (Report-ID `0xFF` Position, `0xFE` Standort). Ein ungültiges Kommando
  stoppt dieses Reporting – der Treiber liest deshalb nur passiv mit.
- Koordinaten: **Teleskop-RA/DEC** (Zählung der Montierung), nicht reale
  Himmelskoordinaten – die Umrechnung erfolgt über das Kalibriermodell,
  siehe [roboscope_algorithm.md](roboscope_algorithm.md)

### 5.6 IF-07: Backend ↔ ASTAP

- Aufruf: `astap_cli -f <fits> -r <radius> -fov <fov> -update`
- Programm und Sterndatenbank D50 in `/opt/astap`
- Ergebnis aus dem WCS-Header (`PLTSOLVD`, `CRVAL1/2`, `CROTA2`, `CDELT1/2`)
- Ganzer-Himmel-Blindsolve: Suchradius 200°, Timeout 400 s
- Gemessen auf dem Pi 5 (27.09.2026, Aufnahme im Feld von M57): Blind-Solve
  ohne Positionshinweis in 24 s, Abstand zur Startposition 79°, Pixelskala
  1,175″/px

### 5.7 IF-08: Zeit und Standort

- Zeit: Systemuhr des Pi, synchronisiert per chrony; ohne Netz nur mit
  RTC-Pufferbatterie verlässlich. 1 s Zeitfehler ≈ 15″ Fehler in RA.
- Standort: `site` in `config/telescopes.yaml` (nicht versioniert)
- Die EXOS II meldet zusätzlich ihren eigenen Standort (Report `0xFE`);
  maßgeblich für die Berechnung ist die Config.

## 6. Kabelplan

| Nr. | Von | Nach | Kabel | Überquert Achse? |
|---|---|---|---|---|
| K1 | ASI178MM | Pi, USB-3-Port | USB 3.0 | nein (beides am Tubus) |
| K2 | HQ Camera | Pi, CAM-Buchse | CSI-Flachband | nein (beides am Tubus) |
| K3 | Pi, USB-Port | EXOS II Steuerung | USB | **ja, RA und DEC** |
| K4 | USB-C-Netzteil | Pi | USB-C | **ja, RA und DEC** |
| K5 | Netzteil Montierung | Montierung | 12-V-DC-Kabel | nein |
| K6 | Handsteuerbox | Montierung | Spiralkabel | nein |
| K7 | Steckdosenleiste | 230 V | Netzkabel | nein |

**Gestaltungsprinzip:** Weil der Pi am Tubus sitzt, bleiben die Kamerakabel
mit hoher Datenrate (K1, K2) kurz und ohne Bewegung. Nur zwei Kabel (K3, K4)
müssen die Achsen überqueren. Diese beiden mit Schlaufe an der
Montierung führen, sodass sie bei vollem Schwenk in RA und DEC nicht
spannen oder hängen bleiben. Vor jedem ersten GoTo nach einem Umbau
einmal alle Endlagen von Hand prüfen.

## 7. Offene Punkte

- [ ] Kabelführung K3 an der Montierung prüfen: direkt zur Steuerung oder
      über die Handsteuerbox?
- [ ] Netzteil der Montierung: Spannung, Strom und Stecker dokumentieren
- [ ] Stromaufnahme des Gesamtsystems messen (Grundlage für Akkubetrieb)
- [ ] RTC-Pufferbatterie für den Pi 5 einsetzen
- [ ] Sucherfunktion: Konzept, CSI-Adapterkabel, Einbindung ins Backend,
      Einmessen des Versatzes zur Hauptoptik
- [ ] Balance nach Einbau von Pi und Sucher prüfen
