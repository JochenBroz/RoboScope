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
| `RS uhr --stellen` | Datum, Uhrzeit und Standort an die Handbox senden, ohne Bewegung |
| `RS anfahren "M 13"` | **bewegt**, wartet auf das Ende (bis 5 min) |
| `RS zentrieren "M 13"` | **bewegt**: Bild, Lösung, Sync, erneutes Anfahren |
| `RS bild --s 10 --gain 250 --n 3` | Aufnahmen mit Messwerten und Vorschaubild |
| `RS transite [--tage 14] [--alle]` | sichtbare Exoplaneten-Transite und Minima aus dem Jahresplan |
| `RS reihe "HAT-P-32 b" --s 30 --gain 0 [--bis 01:20] [--halten]` | Aufnahmereihe mit Lichtkurve; `--halten` **bewegt** in kleinen Schritten |
| `RS reihe --dunkel --s 30 --gain 0 --n 30` | Dunkelbilder (Deckel drauf), ebenso `--flat` |
| `RS reihe-zustand` / `RS reihe-ende` | Fortschritt und Messgüte / nach dem laufenden Bild beenden |
| `RS stop` / `RS parken` | anhalten / **bewegt** in die Grundstellung |

## Regeln

1. **Vor der ersten Fahrt einer Sitzung fragen**, ob jemand bei der Montierung steht, der Weg für Rohr und Kabel frei ist und der Deckel ab (nachts) oder drauf (Probe am Tag) ist. Danach reicht der Auftrag des Nutzers für die einzelnen Ziele. Du siehst weder Kabel noch Stativ noch Regen.
2. **„Stop“, „halt“ oder ein Hinweis auf Gefahr: sofort `RS stop`**, erst danach nachfragen. Meldet der Befehl einen Fehler, dem Nutzer sagen: Taste 0 an der Handbox, sonst Strom aus.
3. **Tagbetrieb** (`RS tagbetrieb --deckel-ist-drauf`) nur, wenn der Nutzer in diesem Gespräch ausdrücklich bestätigt hat, dass der Deckel jetzt auf dem Teleskop ist. Nie aus dem Zusammenhang schließen. Auch vor `RS parken` am Tag nach dem Deckel fragen, Parken ist nicht gesperrt.
4. **Eine Ablehnung ist endgültig.** Kein anderer Platz, kein Platz `frei` und keine geänderte Konfiguration, um ein gesperrtes Ziel zu erreichen, außer der Nutzer verlangt genau das. Stattdessen den Grund nennen und eine Alternative aus `RS plan` anbieten.
5. **Nur diese Befehle zum Bewegen.** Keinen Sync von Hand (`/api/mount/sync`): Ein falscher Messpunkt verdirbt die Ausrichtung. Während `anfahren` oder `zentrieren` läuft, keinen zweiten Fahrbefehl senden.
6. **Uhr der Handbox:** Ist sie falsch, zeigt das Rohr woandershin als gemeldet, und der Schutz vor Sonne, Bäumen und Häusern gilt nicht. `RS uhr --an-der-handbox-geprueft` nur, wenn der Nutzer in diesem Gespräch Datum, Uhrzeit, Zeitzone und Standort an der Handbox abgelesen und genannt hat.
7. **Aufnahmen nie ungefragt löschen.** Standort, Horizontlinien und Firmware des Nutzers sind privat und gehören nicht ins Repository.

In der Shell (zsh) `rs() { uv run python .claude/skills/roboscope/scripts/rs.py "$@"; }` benutzen, keine Variable mit Leerzeichen.

## Ablauf

**Server:** `RS zustand`. Ist er nicht erreichbar, im Hintergrund starten: `uv run uvicorn backend.app.main:app --host 127.0.0.1 --port 8000`. Er endet mit der Sitzung, das dem Nutzer sagen. Vor dem Beenden parken und trennen.

**Vorbereitung durch den Nutzer:** Montierung in Grundstellung grob nach Norden, einschalten und die Einrichtung an der Handbox (Datum, Sommerzeit, Standort) mit Enter **ganz** abschließen. Die Uhr läuft ausgeschaltet nicht zuverlässig weiter. Erst dann `RS verbinden`. „Durch die Handbox (K4b)“ muss erscheinen, sonst abbrechen: Ohne diese Firmware gelten die Angaben hier nicht. Dann den Platz bestätigen lassen, RoboScope merkt sich den letzten.

**Uhr:** `RS zustand` zeigt, ob die Uhr der Handbox stimmt. Nach dem Einschalten immer `RS uhr --stellen`, das ist genauer als Eintippen. Gemessen wird in Grundstellung an der Sternzeit, und nur bis auf 12 Stunden: Ein Fehler von genau 12 Stunden oder einem halben Jahr im Datum fällt nicht auf. Drückt der Nutzer danach noch Enter in der Einrichtung, ist die Uhr wieder verstellt. RoboScope meldet 0°/0° als Standort, wenn noch keiner gesendet wurde; das ist kein Fehler.

**Scharfstellen:** `RS anfahren` auf einen hellen Stern, `RS bild --s 0.5`. Der Nutzer dreht am Fokus, am besten mit der Live-Vorschau im Browser (http://127.0.0.1:8000); solange sie läuft, keine eigenen Aufnahmen. Danach `RS bild --s 2` und den Sterndurchmesser vergleichen: kleiner ist schärfer.

**Ausrichten:** Eine Ausrichtung an der Handbox ist nicht nötig. Zwei bis drei Ziele in verschiedenen Richtungen, mindestens 30° auseinander, jeweils `anfahren` und `zentrieren`. Alle dürfen auf derselben Himmelsseite liegen. Der erste Restfehler sollte von Ziel zu Ziel kleiner werden.

**Ziel aufnehmen:** `pruefen`, `anfahren`, `zentrieren`, dann eine Probeaufnahme und das Vorschaubild mit dem Lesewerkzeug ansehen. Erst wenn es stimmt, die Reihe aufnehmen.
- `zentrieren` im Hintergrund starten: Das erste Lösen sucht den ganzen Himmel ab und kann bis zu 7 Minuten dauern.
- Belichtung: Hintergrund etwa 10 bis 30 %, möglichst wenig gesättigt. Mit 2 bis 10 s anfangen. Die Montierung hat keine Nachführkontrolle, längere Zeiten erst nach Prüfung auf Striche.
- Restlaufzeit aus `pruefen` beachten. Die Montierung hält **nicht** an, wenn ein Ziel hinter Bäume wandert. Vorher ein neues Ziel nehmen.
- Meridian: Bei Zielen im Osten hält die Handbox die Nachführung kurz vor dem Meridian an, die Bilder werden dann strichförmig. Keine Reihe über diesen Zeitpunkt planen; danach neu `anfahren` (die Montierung schlägt um, also großer Schwenk) und `zentrieren`.

**Lichtkurve (Transit, Veränderlicher):** Plan für ein Jahr mit `uv run python scripts/transitplan.py 2027`, er enthält Standortdaten und bleibt lokal.
1. Eine Stunde vor „Aufnahme ab“ beginnen: scharfstellen, `anfahren`, `zentrieren`. Danach leicht unscharf stellen, Sterndurchmesser etwa 6 bis 10 Pixel.
2. `RS bild --s 30 --gain 0` und dann `reihe`. „Ziel hellstes Pixel“ soll zwischen 15 und 70 % liegen, sonst Reihe beenden und Belichtung ändern. Danach nichts mehr verstellen.
3. Solange die Reihe läuft, sind Kamera und Fahrten gesperrt. `RS stop` und `RS parken` gehen immer und beenden sie. Der Mac bleibt wach, der Deckel des Mac muss offen bleiben.
4. Die Reihe endet von selbst vor dem Horizont, vor dem Meridian und vor dem Durchgang unter dem Pol; dort hält sie auch die Montierung an, weil K4b sonst umschwenkt. Nach dem Meridian neu anfahren, zentrieren und eine zweite Reihe beginnen.
5. `--halten` ist an der echten Montierung noch nicht erprobt: beim ersten Mal in `reihe-zustand` prüfen, ob die Verschiebung klein bleibt. Es schaltet sich ab, wenn Korrekturen nicht helfen.
6. Dunkelbilder und Flats mit gleicher Belichtung (Dunkel) und unverändertem Fokus (Flats) am selben Abend. Die Lichtkurve in RoboScope benutzt sie nicht, sie sind für die spätere Auswertung, z. B. mit HOPS.

Streuung bis 5 mmag je 2 Minuten ist gut genug für tiefe Transite. Einen Transit erst melden, wenn Ein- und Austritt zur erwarteten Zeit zu sehen sind, nicht aus einem einzelnen Abfall.

**Ende:** `RS parken`, mit `RS zustand` warten, bis DEC nahe 90° steht, `RS trennen`. Dann schaltet der Nutzer aus und setzt den Deckel auf.

## Wenn etwas nicht klappt

| Meldung | Bedeutung |
|---|---|
| ohne Positionsmeldung | Handbox aus oder neu gestartet: `trennen`, `verbinden` |
| Uhr oder Standort der Handbox falsch | Einrichtung an der Handbox abschließen, dann `RS uhr --stellen`. Bleibt eine Abweichung, steht die Montierung nicht in Grundstellung: `RS parken`, sonst aus- und in Grundstellung wieder einschalten |
| Uhr der Handbox nicht geprüft | Verbunden, während sie nicht in Grundstellung stand: `RS parken` (Deckel und Weg beachten), oder der Nutzer liest die Uhr ab (Regel 6) |
| Lösen fehlgeschlagen | Vorschaubild ansehen: unscharf, Wolken, Deckel, zu kurz belichtet, Striche? Erst Ursache beheben, dann einmal wiederholen |
| Sync NICHT übernommen | Messpunkt widerspricht den früheren. Beim nächsten gleichen Ergebnis beginnt die Handbox neu; wiederholt es sich, Achsklemmen und Balance prüfen lassen |
| Restfehler wird nicht kleiner | nicht weiter wiederholen: Achse rutscht, Spiel oder falsche Uhrzeit |
| Name nicht auflösbar, Suchdienst antwortet nicht | Tippfehler, kein Internet oder Dienst gestört: `RA_STUNDEN,DEC_GRAD` (J2000) angeben. Die Ziele aus `plan` und helle Sterne gehen immer |

Dem Nutzer berichten, was wirklich gemessen wurde (Restfehler, Sterndurchmesser), und nicht aus „Zentriert“ auf ein gutes Bild schließen.
