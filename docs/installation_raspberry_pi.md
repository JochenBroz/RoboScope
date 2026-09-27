# Installation auf dem Raspberry Pi

Diese Anleitung beschreibt, wie RoboScope auf einem Raspberry Pi direkt am
Teleskop betrieben wird. Entwickelt wird weiterhin auf dem Laptop; der Pi
holt sich den Stand per `git pull` und betreibt das Backend als
systemd-Dienst. Das Web-Frontend wird vom selben Dienst ausgeliefert.

## Überblick

```
 Laptop (Entwicklung)                    Raspberry Pi (am Teleskop)
 ─────────────────────                   ─────────────────────────────────
 Code ändern, testen                     git pull
 git commit / git push  ──► GitHub ──►   ./scripts/setup_pi.sh
                                         systemd-Dienst "roboscope"
                                           ├─ FastAPI-Backend  :8000
                                           ├─ Web-Frontend     :8000/
                                           ├─ ZWO ASI Kamera   (USB 3)
                                           ├─ EXOS II          (USB-Seriell)
                                           └─ ASTAP            (/opt/astap)
 Browser ─────────── WLAN ──────────────► http://<hostname>.local:8000
```

## Voraussetzungen

**Hardware**

- Raspberry Pi 5 (Pi 4 sollte ebenfalls funktionieren, ist nicht getestet)
- Netzteil 5 V / 5 A (offizielles 27-W-Netzteil). Mit einem 3-A-Netzteil
  begrenzt der Pi 5 den Strom aller USB-Ports zusammen auf 600 mA – zu wenig
  für Kamera und Seriell-Adapter.
- Optional: RTC-Pufferbatterie für den J5-Anschluss des Pi 5. Ohne Netz und
  ohne Batterie stimmt die Uhr nach dem Einschalten nicht – und jede Sekunde
  Zeitfehler bedeutet ca. 15″ Fehler in RA (siehe Abschnitt Uhrzeit).
- ZWO-ASI-Kamera an einem **blauen USB-3-Port**
- Bresser EXOS II mit USB-Seriell-Verbindung

**Software**

- Raspberry Pi OS **64-bit** (Lite genügt), getestet mit Python 3.13.
  Im Raspberry Pi Imager vorab Hostname, Benutzer, WLAN und SSH-Schlüssel
  einrichten.

Prüfen:

```bash
uname -m            # muss "aarch64" ausgeben
python3 --version
```

## 1. Repository klonen

Der Pi braucht Lesezugriff auf das (private) Repository. Am einfachsten mit
einem eigenen SSH-Schlüssel, der auf GitHub als **Deploy Key** (nur lesen)
hinterlegt wird:

```bash
ssh-keygen -t ed25519 -C "roboscope-pi" -f ~/.ssh/id_ed25519 -N ""
cat ~/.ssh/id_ed25519.pub     # auf GitHub: Repo → Settings → Deploy keys
ssh -T git@github.com
```

Dann klonen – **Achtung: der Arbeitsstand liegt auf dem Branch `BASE`**:

```bash
git clone -b BASE git@github.com:JochenBroz/RoboScope.git ~/roboscope
cd ~/roboscope
git branch          # muss "* BASE" zeigen
```

## 2. Dateien, die nicht im Repository liegen

Zwei Dinge müssen einmalig vom Laptop auf den Pi kopiert werden.

**ZWO ASI SDK, 64-bit-ARM-Bibliothek.** Die im Repo unter
`backend/app/drivers/vendor/libASI/` liegende `libASICamera2.so` ist eine
**32-bit-ARM**-Bibliothek und lädt auf einem 64-bit-System nicht. Aus dem
ZWO-SDK ("ASI Camera SDK" für Linux/Mac, Download bei ZWO) wird stattdessen
`lib/armv8/libASICamera2.so` benötigt:

```bash
# auf dem Laptop
scp <SDK-Ordner>/lib/armv8/libASICamera2.so <user>@<hostname>.local:~/
```

**Konfiguration mit Standort.** `config/telescopes.yaml` ist in `.gitignore`,
weil sie die Standortkoordinaten enthält. Entweder vom Laptop kopieren oder
aus der Vorlage anlegen:

```bash
# Variante A: vom Laptop kopieren
scp config/telescopes.yaml <user>@<hostname>.local:~/roboscope/config/

# Variante B: auf dem Pi aus der Vorlage anlegen und site: anpassen
cp config/telescopes.example.yaml config/telescopes.yaml
nano config/telescopes.yaml
```

Wichtige Einträge:

| Schlüssel | Bedeutung |
|---|---|
| `site.latitude_deg`, `site.longitude_deg`, `site.elevation_m` | Beobachtungsort |
| `active_profile` | aktive Teleskop/Kamera-Kombination (z. B. `ts70ed_asi178mm`) |
| `mount.port` | `auto` oder fester Port (z. B. `/dev/ttyUSB0`) |
| `platesolve.executable` | auf dem Pi `/opt/astap/astap_cli` |

## 3. Setup-Skript ausführen

```bash
cd ~/roboscope
./scripts/setup_pi.sh ~/libASICamera2.so
sudo reboot
```

Das Skript ist wiederholbar und erledigt:

1. Systempakete (`python3-venv`, `libusb`, `chrony`, Build-Tools)
2. Python-Umgebung `.venv` und Installation aus `pyproject.toml`
   (`pip install -e .` – es gibt bewusst keine `requirements.txt`)
3. Installation der ASI-Bibliothek nach `/usr/local/lib/libASICamera2.so`
   (mit Prüfung, dass es wirklich eine aarch64-Bibliothek ist)
4. udev-Regel `asi.rules` (Kamerazugriff ohne root, größerer USB-Puffer)
5. Benutzer in die Gruppe `dialout` (serieller Port der Montierung)
6. Anlegen von `config/telescopes.yaml` aus der Vorlage, falls sie fehlt
7. Installation und Start des systemd-Dienstes `roboscope`
   (Vorlage: `deploy/roboscope.service`)

Der Neustart ist einmalig nötig, damit die Gruppe `dialout` wirksam wird.

Danach ist das Frontend erreichbar unter `http://<hostname>.local:8000`.

## 4. Plate-Solving mit ASTAP

ASTAP besteht aus zwei Teilen: dem kleinen Kommandozeilenprogramm und der
großen Sterndatenbank. Für das Bildfeld von 70/420 mm mit ASI178MM
(ca. 1,0° × 0,7°) passt die Datenbank **D50** (bei unzuverlässigem Solving
D80). Downloads: <https://www.hnsky.org/astap.htm>

```bash
# Sterndatenbank (installiert nach /opt/astap, Download dauert länger)
wget -O d50_star_database.deb \
  https://sourceforge.net/projects/astap-program/files/star_databases/d50_star_database.deb/download
sudo apt install -y ./d50_star_database.deb

# Kommandozeilenversion für aarch64
wget -O astap_cli_aarch64.zip \
  https://sourceforge.net/projects/astap-program/files/linux_installer/astap_command-line_version_Linux_aarch64.zip/download
unzip astap_cli_aarch64.zip -d astap_cli_tmp
sudo install -m 755 astap_cli_tmp/astap_cli /opt/astap/astap_cli
```

`astap_cli` gehört **in dasselbe Verzeichnis wie die Datenbank**:
`backend/app/platesolve/astap.py` übergibt keinen Datenbankpfad, ASTAP sucht
die Sterndaten dann im eigenen Programmverzeichnis.

Test direkt auf der Kommandozeile (auf einer Kopie, `-update` schreibt
den WCS-Header in die Datei):

```bash
cp <aufnahme>.fits /tmp/t.fits
time /opt/astap/astap_cli -f /tmp/t.fits -fov 0.68 -r 200 -update
```

Referenz: Auf dem Pi 5 dauert ein Ganzer-Himmel-Blindsolve mit D50 etwa
25 s.

Anschließend in `config/telescopes.yaml`:

```yaml
platesolve:
  engine: astap
  executable: /opt/astap/astap_cli
```

## 5. Betrieb

```bash
sudo systemctl status roboscope      # Status
sudo systemctl restart roboscope     # Neustart, z. B. nach Config-Änderung
journalctl -u roboscope -f           # Log live verfolgen
journalctl -u roboscope -n 100       # letzte 100 Zeilen
```

Die Konfiguration wird beim Start eingelesen und zwischengespeichert –
nach Änderungen an `config/telescopes.yaml` den Dienst neu starten.

## 6. Update-Prozess

```
Laptop:  entwickeln → testen → git commit → git push
Pi:      cd ~/roboscope && git pull && ./scripts/setup_pi.sh
```

`setup_pi.sh` ohne Bibliotheks-Argument lässt die bereits installierte
ASI-Bibliothek unverändert, aktualisiert die Python-Pakete und startet den
Dienst neu. Wenn sich nur Python-Code geändert hat, genügt auch
`git pull && sudo systemctl restart roboscope`.

## 7. Uhrzeit

Für die Kalibrierung müssen Zeit und Standort stimmen. Mit Netzverbindung
synchronisiert `chrony` die Uhr automatisch. Draußen ohne Internet hält die
eingebaute RTC des Pi 5 die Zeit nur mit eingesetzter Pufferbatterie.
Prüfen mit:

```bash
timedatectl
chronyc tracking
```

## 8. Optional: WLAN-Hotspot für den Einsatz im Feld

Ohne Router kann der Pi ein eigenes WLAN aufspannen:

```bash
sudo nmcli con add type wifi ifname wlan0 con-name roboscope-ap ssid RoboScope \
  802-11-wireless.mode ap ipv4.method shared \
  wifi-sec.key-mgmt wpa-psk wifi-sec.psk "<Passwort>"
sudo nmcli con modify roboscope-ap connection.autoconnect-priority -10
sudo nmcli con up roboscope-ap        # im Feld einschalten
```

Durch die niedrige Priorität bevorzugt der Pi zu Hause weiterhin das normale
WLAN.

## Fehlersuche

| Symptom | Ursache / Lösung |
|---|---|
| `setup_pi.sh: No such file or directory` | Falscher Branch ausgecheckt → `git checkout BASE` |
| Kamera: Bibliothek lädt nicht / `wrong ELF class` | 32-bit-Lib statt `lib/armv8` → Setup-Skript mit armv8-Lib erneut aufrufen |
| Kamera wird nicht gefunden | `lsusb` prüfen, blauen USB-3-Port nutzen, Netzteil ≥ 5 A |
| Abgebrochene Frames bei voller Auflösung | udev-Regel `asi.rules` fehlt → `setup_pi.sh` erneut ausführen, neu starten |
| Montierung: `Permission denied` auf `/dev/ttyUSB0` | Gruppe `dialout` noch nicht aktiv → neu starten |
| Montierung: falscher Port gewählt | Port fest setzen: `mount.port` in der Config oder `MOUNT_SERIAL_PORT` in `deploy/roboscope.service` |
| Plate-Solve: „keine Sterndatenbank gefunden“ | `astap_cli` liegt nicht neben der Datenbank in `/opt/astap` |
| Kalibrierung liefert unplausible Werte | Uhrzeit prüfen (`timedatectl`), Standort in der Config prüfen |
