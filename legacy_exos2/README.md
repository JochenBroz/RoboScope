# Exos2 (Ausgangscode)

Hierher sollte der bestehende Code aus `git@github.com:JochenBroz/Exos2.git`
(Montierungsansteuerung + erste ZWO-ASI-Anbindung).

**Automatischer Klon ist fehlgeschlagen:** In dieser Sandbox ist weder ein
SSH-Key für dein GitHub-Konto hinterlegt, noch besteht Zugriff auf ein
privates Repo per HTTPS (kein Terminal für Login/Token). `api.github.com` ist
zudem für diese Umgebung generell gesperrt.

## Optionen, um den Code hier reinzubekommen

1. **Repo lokal klonen und Dateien reinkopieren** – am einfachsten: du klonst
   `Exos2` auf deinem Rechner und kopierst die relevanten Dateien (Mount-
   Ansteuerung, ASI-Anbindung) manuell in diesen Ordner bzw. nach
   `backend/app/drivers/`.
2. **Repo temporär public schalten**, dann kann ich es per HTTPS klonen und
   direkt einsortieren.
3. **Inhalt hier reinziehen**, indem du die Dateien einfach in diesen
   `legacy_exos2/`-Ordner ziehst (Finder) – ich baue dann die
   `backend/app/drivers/`-Module darauf auf.

Sobald der Code hier liegt, überführe ich die Montierungs- und
Kamera-Ansteuerung in `backend/app/drivers/mount_exos2.py` bzw.
`backend/app/drivers/camera_asi.py` und binde sie an die neue API an.
