---
name: roboscope
description: Bedient das Teleskop über RoboScope (EXOS-II-Montierung mit Handbox-Firmware K4b, ASI-Kamera). Verwenden, wenn der Nutzer Ziele am Himmel vorgeschlagen, geprüft, angefahren, zentriert oder fotografiert haben will, den Beobachtungsabend planen oder das Teleskop verbinden, anhalten oder parken möchte.
---

# RoboScope bedienen

Alle Befehle im Ordner RoboScope, `RS` steht für `uv run python .claude/skills/roboscope/scripts/rs.py`:

| Befehl | Wirkung |
|---|---|
| `RS zustand` | Server, Montierung, Kamera, Platz, Sonne |
| `RS platz [KENNUNG]` | Beobachtungsplatz zeigen oder wählen |
| `RS plan [--um 21:30]` | freie Ziele am Platz, ohne Bewegung |
| `RS pruefen "M 13" [--um 21:30]` | ein Ziel, ohne Bewegung |
| `RS verbinden` / `RS trennen` | Montierung und Kamera |
| `RS anfahren "M 13"` | **bewegt**, wartet auf das Ende (bis 5 min) |
| `RS zentrieren "M 13"` | **bewegt**: Bild, Lösung, Sync, erneutes Anfahren |
| `RS bild --s 10 --gain 250 --n 3` | Aufnahmen mit Messwerten und Vorschaubild |
| `RS stop` / `RS parken` | anhalten / **bewegt** in die Grundstellung |

## Regeln

1. **Vor der ersten Fahrt einer Sitzung fragen**, ob jemand bei der Montierung steht, der Weg für Rohr und Kabel frei ist und der Deckel ab (nachts) oder drauf (Probe am Tag) ist. Danach reicht der Auftrag des Nutzers für die einzelnen Ziele. Du siehst weder Kabel noch Stativ noch Regen.
2. **„Stop“, „halt“ oder ein Hinweis auf Gefahr: sofort `RS stop`**, erst danach nachfragen. Meldet der Befehl einen Fehler, dem Nutzer sagen: Taste 0 an der Handbox, sonst Strom aus.
3. **Tagbetrieb** (`RS tagbetrieb --deckel-ist-drauf`) nur, wenn der Nutzer in diesem Gespräch ausdrücklich bestätigt hat, dass der Deckel jetzt auf dem Teleskop ist. Nie aus dem Zusammenhang schließen. Auch vor `RS parken` am Tag nach dem Deckel fragen, Parken ist nicht gesperrt.
4. **Eine Ablehnung ist endgültig.** Kein anderer Platz, kein Platz `frei` und keine geänderte Konfiguration, um ein gesperrtes Ziel zu erreichen, außer der Nutzer verlangt genau das. Stattdessen den Grund nennen und eine Alternative aus `RS plan` anbieten.
5. **Nur diese Befehle zum Bewegen.** Keinen Sync von Hand (`/api/mount/sync`): Ein falscher Messpunkt verdirbt die Ausrichtung. Während `anfahren` oder `zentrieren` läuft, keinen zweiten Fahrbefehl senden.
6. **Aufnahmen nie ungefragt löschen.** Standort, Horizontlinien und Firmware des Nutzers sind privat und gehören nicht ins Repository.

## Ablauf

**Server:** `RS zustand`. Ist er nicht erreichbar, im Hintergrund starten: `uv run uvicorn backend.app.main:app --host 127.0.0.1 --port 8000`. Er endet mit der Sitzung, das dem Nutzer sagen. Vor dem Beenden parken und trennen.

**Vorbereitung durch den Nutzer:** Montierung in Grundstellung grob nach Norden, einschalten, Datum, Uhrzeit und Standort an der Handbox kontrollieren. Erst dann `RS verbinden`. „Durch die Handbox (K4b)“ muss erscheinen, sonst abbrechen: Ohne diese Firmware gelten die Angaben hier nicht. Dann den Platz bestätigen lassen, RoboScope merkt sich den letzten.

**Scharfstellen:** `RS anfahren` auf einen hellen Stern, `RS bild --s 0.5`. Der Nutzer dreht am Fokus, am besten mit der Live-Vorschau im Browser (http://127.0.0.1:8000); solange sie läuft, keine eigenen Aufnahmen. Danach `RS bild --s 2` und den Sterndurchmesser vergleichen: kleiner ist schärfer.

**Ausrichten:** Eine Ausrichtung an der Handbox ist nicht nötig. Zwei bis drei Ziele in verschiedenen Richtungen, mindestens 30° auseinander, jeweils `anfahren` und `zentrieren`. Alle dürfen auf derselben Himmelsseite liegen. Der erste Restfehler sollte von Ziel zu Ziel kleiner werden.

**Ziel aufnehmen:** `pruefen`, `anfahren`, `zentrieren`, dann eine Probeaufnahme und das Vorschaubild mit dem Lesewerkzeug ansehen. Erst wenn es stimmt, die Reihe aufnehmen.
- `zentrieren` im Hintergrund starten: Das erste Lösen sucht den ganzen Himmel ab und kann bis zu 7 Minuten dauern.
- Belichtung: Hintergrund etwa 10 bis 30 %, möglichst wenig gesättigt. Mit 2 bis 10 s anfangen. Die Montierung hat keine Nachführkontrolle, längere Zeiten erst nach Prüfung auf Striche.
- Restlaufzeit aus `pruefen` beachten. Die Montierung hält **nicht** an, wenn ein Ziel hinter Bäume wandert. Vorher ein neues Ziel nehmen.
- Meridian: Bei Zielen im Osten hält die Handbox die Nachführung kurz vor dem Meridian an, die Bilder werden dann strichförmig. Keine Reihe über diesen Zeitpunkt planen; danach neu `anfahren` (die Montierung schlägt um, also großer Schwenk) und `zentrieren`.

**Ende:** `RS parken`, mit `RS zustand` warten, bis DEC nahe 90° steht, `RS trennen`. Dann schaltet der Nutzer aus und setzt den Deckel auf.

## Wenn etwas nicht klappt

| Meldung | Bedeutung |
|---|---|
| ohne Positionsmeldung | Handbox aus oder neu gestartet: `trennen`, `verbinden` |
| Lösen fehlgeschlagen | Vorschaubild ansehen: unscharf, Wolken, Deckel, zu kurz belichtet, Striche? Erst Ursache beheben, dann einmal wiederholen |
| Sync NICHT übernommen | Messpunkt widerspricht den früheren. Beim nächsten gleichen Ergebnis beginnt die Handbox neu; wiederholt es sich, Achsklemmen und Balance prüfen lassen |
| Restfehler wird nicht kleiner | nicht weiter wiederholen: Achse rutscht, Spiel oder falsche Uhrzeit |
| Name nicht auflösbar, Suchdienst antwortet nicht | Tippfehler, kein Internet oder Dienst gestört: `RA_STUNDEN,DEC_GRAD` (J2000) angeben. Die Ziele aus `plan` und helle Sterne gehen immer |

Dem Nutzer berichten, was wirklich gemessen wurde (Restfehler, Sterndurchmesser), und nicht aus „Zentriert“ auf ein gutes Bild schließen.
