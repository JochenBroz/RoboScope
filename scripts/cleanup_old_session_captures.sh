#!/usr/bin/env bash
# Räumt alte RoboScope-Kalibrier-Sessions auf: löscht Aufnahmen (FITS) aus
# data/captures/, deren SESSION-FITS-Header (siehe backend/app/session.py)
# nicht mehr gebraucht wird - z. B. nach dem Ab-/Wiederaufbau der Montierung,
# wenn eine neue Session gestartet wurde (POST /api/calibration/session/new)
# und die alten Aufnahmen ohnehin nicht mehr in die Kalibrierung einfließen
# (siehe backend/app/api/calibration.py: _usable_samples()).
#
# Nutzung:
#   scripts/cleanup_old_session_captures.sh --list
#       Zeigt alle vorhandenen Session-IDs mit Anzahl Aufnahmen (zur
#       Orientierung, welche Session gelöscht werden soll).
#   scripts/cleanup_old_session_captures.sh <SESSION_ID> [--dry-run] [--yes]
#       Löscht alle Aufnahmen genau dieser Session.
#   scripts/cleanup_old_session_captures.sh --all-except-current [--dry-run] [--yes]
#       Löscht alle Aufnahmen, die NICHT zur aktuell aktiven Session gehören
#       (data/calibration/session.json).
#
# --dry-run zeigt nur an, was gelöscht würde, ohne etwas zu löschen.
# --yes überspringt die Sicherheitsabfrage (z. B. für Automatisierung).
#
# Aufnahmen ganz OHNE SESSION-Header (vor Einführung des Features
# aufgenommen, oder nie in einer Session gemacht) werden NIE automatisch
# gelöscht - die lassen sich keiner Session eindeutig zuordnen.
#
# Nutzt python3/astropy zum Lesen der FITS-Header (astropy ist ohnehin
# Projekt-Abhängigkeit, siehe pyproject.toml) statt fragilem grep/sed auf
# Binärdateien - robuster gegenüber Header-Formatvarianten.

set -euo pipefail
cd "$(dirname "$0")/.."

CAPTURES_DIR="data/captures"
SESSION_FILE="data/calibration/session.json"

DRY_RUN=0
ASSUME_YES=0
MODE=""
TARGET_SESSION=""

for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=1 ;;
        --yes) ASSUME_YES=1 ;;
        --list) MODE="list" ;;
        --all-except-current) MODE="all_except_current" ;;
        -h|--help) sed -n '2,26p' "$0"; exit 0 ;;
        *) MODE="specific"; TARGET_SESSION="$arg" ;;
    esac
done

if [ -z "$MODE" ]; then
    echo "Bitte Session-ID, --all-except-current oder --list angeben (siehe --help)." >&2
    exit 1
fi

CURRENT_SESSION=""
if [ -f "$SESSION_FILE" ]; then
    CURRENT_SESSION=$(python3 -c "import json; print(json.load(open('$SESSION_FILE')).get('session_id',''))")
fi

if [ "$MODE" = "list" ]; then
    python3 - "$CAPTURES_DIR" "$CURRENT_SESSION" <<'PYEOF'
import sys, collections
from pathlib import Path
from astropy.io import fits

captures_dir, current_session = Path(sys.argv[1]), sys.argv[2]
counts = collections.Counter()
for path in sorted(captures_dir.glob("*.fits")):
    counts[fits.getheader(path).get("SESSION", "(ohne Session)")] += 1

if not counts:
    print("Keine Aufnahmen gefunden.")
for session_id, n in sorted(counts.items()):
    marker = "  <- aktuell" if session_id == current_session else ""
    print(f"{session_id}: {n} Aufnahme(n){marker}")
PYEOF
    exit 0
fi

if [ "$MODE" = "all_except_current" ]; then
    if [ -z "$CURRENT_SESSION" ]; then
        echo "Keine aktuelle Session gefunden ($SESSION_FILE fehlt) - bitte stattdessen eine Session-ID explizit angeben (siehe --list)." >&2
        exit 1
    fi
    echo "Suche Aufnahmen AUSSER der aktuellen Session ($CURRENT_SESSION)..."
else
    echo "Suche Aufnahmen der Session '$TARGET_SESSION'..."
fi

MATCHES=$(python3 - "$CAPTURES_DIR" "$MODE" "$TARGET_SESSION" "$CURRENT_SESSION" <<'PYEOF'
import sys
from pathlib import Path
from astropy.io import fits

captures_dir, mode, target_session, current_session = sys.argv[1:5]
for path in sorted(Path(captures_dir).glob("*.fits")):
    session_id = fits.getheader(path).get("SESSION")
    if not session_id:
        continue  # kein SESSION-Header -> nie automatisch löschen
    if mode == "specific" and session_id == target_session:
        print(path)
    elif mode == "all_except_current" and session_id != current_session:
        print(path)
PYEOF
)

if [ -z "$MATCHES" ]; then
    echo "Keine passenden Aufnahmen gefunden."
    exit 0
fi

COUNT=$(echo "$MATCHES" | wc -l | tr -d ' ')
echo "$MATCHES"
echo "$COUNT Datei(en) gefunden."

if [ "$DRY_RUN" = "1" ]; then
    echo "(--dry-run: nichts gelöscht)"
    exit 0
fi

if [ "$ASSUME_YES" != "1" ]; then
    read -r -p "Wirklich $COUNT Datei(en) unwiderruflich löschen? [y/N] " confirm
    if [ "$confirm" != "y" ] && [ "$confirm" != "Y" ]; then
        echo "Abgebrochen."
        exit 0
    fi
fi

echo "$MATCHES" | while IFS= read -r file; do
    rm -f "$file"
done
echo "$COUNT Datei(en) gelöscht."
