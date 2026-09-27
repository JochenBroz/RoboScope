#!/usr/bin/env bash
# Einrichtung von RoboScope auf einem Raspberry Pi (64-bit Raspberry Pi OS).
# Aufruf aus dem Repo-Wurzelverzeichnis:
#   ./scripts/setup_pi.sh [Pfad/zur/armv8/libASICamera2.so]
# Das Skript ist wiederholbar (idempotent) und kann nach jedem git pull
# erneut laufen.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
USER_NAME="$(id -un)"
ASI_LIB_SRC="${1:-}"
ASI_LIB_DST=/usr/local/lib/libASICamera2.so

cd "$ROOT"

echo "== Systempakete"
sudo apt-get update
sudo apt-get install -y git python3-venv python3-dev build-essential libusb-1.0-0 chrony

echo "== Python-Umgebung"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -e .

echo "== ZWO ASI SDK (64-bit ARM)"
if [ -n "$ASI_LIB_SRC" ]; then
    if ! file -L "$ASI_LIB_SRC" | grep -q "ELF 64-bit.*aarch64"; then
        echo "FEHLER: $ASI_LIB_SRC ist keine aarch64-Bibliothek (lib/armv8 aus dem SDK verwenden)." >&2
        exit 1
    fi
    sudo install -m 755 "$ASI_LIB_SRC" "$ASI_LIB_DST"
    sudo ldconfig
fi
if [ ! -f "$ASI_LIB_DST" ]; then
    echo "WARNUNG: $ASI_LIB_DST fehlt - Kamera funktioniert erst nach Aufruf mit Lib-Pfad."
fi
sudo install -m 644 backend/app/drivers/vendor/libASI/asi.rules /etc/udev/rules.d/asi.rules
sudo udevadm control --reload
sudo udevadm trigger

echo "== Serielle Schnittstelle (Gruppe dialout)"
if ! id -nG "$USER_NAME" | grep -qw dialout; then
    sudo usermod -aG dialout "$USER_NAME"
    echo "Hinweis: $USER_NAME zur Gruppe dialout hinzugefügt (gilt nach Neuanmeldung/Neustart)."
fi

echo "== Konfiguration"
if [ ! -f config/telescopes.yaml ]; then
    cp config/telescopes.example.yaml config/telescopes.yaml
    echo "config/telescopes.yaml aus Beispiel angelegt - Standortdaten prüfen!"
fi

echo "== systemd-Dienst"
sed -e "s|__USER__|$USER_NAME|g" -e "s|__ROOT__|$ROOT|g" deploy/roboscope.service \
    | sudo tee /etc/systemd/system/roboscope.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable roboscope
sudo systemctl restart roboscope

echo
echo "Fertig. Logs: journalctl -u roboscope -f"
echo "Frontend:     http://$(hostname).local:8000"
