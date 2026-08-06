# RoboScope: Selbstausrichtung & GoTo unabhängig von der Einnordung

Formalisierte Fassung der Projektidee als Grundlage für die Implementierung.

## Problem

Die Montierung liefert Positionen in **Teleskop-Koordinaten** (Teleskop-RA,
Teleskop-DEC) – das, was der GoTo-Controller intern zählt. Diese stimmen nur
dann mit den **realen Himmelskoordinaten** (RA, DEC am Himmel, J2000 o. ä.)
überein, wenn:

1. die Polachse exakt Richtung Himmelspol zeigt (perfekte Einnordung), und
2. der Nullpunkt von Teleskop-RA/DEC korrekt auf die reale RA/DEC des
   Referenzsterns beim Initialisieren gesetzt wurde.

Beides ist bei grober Aufstellung nicht gegeben. RoboScope bestimmt diese
Abweichungen messtechnisch, statt sie zu verlangen.

## Schritt 1: Testaufnahmen

Nach grober Nordausrichtung fährt die Montierung eine Serie von *N* (z. B.
6–10) unterschiedlichen Teleskop-RA/DEC-Positionen an, die über den
zugänglichen Himmel verteilt sind. An jeder Position:

- kurze Belichtung (z. B. 10 s, mittlerer Gain)
- Zeitstempel der Aufnahme (UTC) festhalten
- Teleskop-RA/DEC-Sollposition (vom Controller) festhalten

## Schritt 2: Plate-Solving

Jede Aufnahme wird per ASTAP gelöst und liefert die **reale** RA/DEC (J2000),
auf die die Kamera zum Aufnahmezeitpunkt tatsächlich zeigte.

Damit liegt für jede Testaufnahme *i* ein Tupel vor:

```
(RA_scope_i, DEC_scope_i)   – Teleskop-Koordinaten (vom Controller)
(RA_real_i,  DEC_real_i)    – reale Koordinaten (aus Plate-Solving)
t_i                         – Aufnahmezeitpunkt (UTC)
```

## Schritt 3: Umrechnung in Alt/Az

Mit dem bekannten Beobachtungsort (Breite, Länge, Höhe) und `t_i` werden die
realen RA/DEC in **Alt/Az** umgerechnet (Standardtransformation, z. B. über
`astropy.coordinates`):

```
(Alt_i, Az_i) = radec_to_altaz(RA_real_i, DEC_real_i, location, t_i)
```

Alt/Az ist die für die Achslage relevante Größe, da sie ortsfest ist – anders
als RA/DEC, das sich mit der Erddrehung ändert.

## Schritt 4: Achslage & Offset bestimmen

Eine ideal eingenordete Montierung hätte eine feste, einfache Beziehung
zwischen Teleskop-RA/DEC und Alt/Az (nur abhängig von Sternzeit und
Standortbreite). Eine real fehlerhaft eingenordete Montierung entspricht einer
**Rotation der scheinbaren Polachse** um einen kleinen, aber unbekannten
Vektor (Polhöhenfehler + Azimutfehler der Achse) plus einem konstanten
**RA/DEC-Nullpunkt-Offset**.

Aus den *N* Messpunkten (Teleskop-RA/DEC ⟷ Alt/Az, je mit Zeitstempel) wird
per Ausgleichsrechnung (kleinste Quadrate) das Modell mit den Parametern

- Polachsen-Fehlvektor der Montierung (2 Freiheitsgrade: z. B.
  Azimut-Fehlwinkel, Höhen-Fehlwinkel der Achse relativ zum wahren Pol)
- RA/DEC-Nullpunkt-Offset (2 Freiheitsgrade)

bestimmt, das die gemessenen Zuordnungen bestmöglich erklärt. Mit *N ≥ 4*
gut verteilten Messpunkten ist das Modell überbestimmt (Redundanz für
Robustheit gegen Ausreißer/Fehlmessungen).

Das Ergebnis wird als Kalibriermodell in `data/calibration/` gespeichert.

## Schritt 5: GoTo mit dem Kalibriermodell

Für ein Zielobjekt:

1. Reale RA/DEC des Ziels (aus Katalog oder Nutzereingabe) → Alt/Az für
   aktuellen Standort/Zeitpunkt (Standardtransformation).
2. Alt/Az → Teleskop-RA/DEC **unter Anwendung des inversen Kalibriermodells**
   (Achsfehler + Offset rückgängig gerechnet).
3. Montierung fährt die berechnete Teleskop-RA/DEC an.

Da sich die Beziehung Teleskop-RA/DEC ⟷ Alt/Az durch die Achsfehlstellung
über die Zeit *nicht linear mitdreht wie bei einer idealen Montierung*
(Nachführfehler durch Schiefstellung), muss das Ziel periodisch neu berechnet
bzw. die Position korrigiert werden – ähnlich wie bei klassischer
Polhöhenfehler-Korrektur, nur eben automatisiert und ohne dass eine gute
Einnordung vorausgesetzt wird.

## Optional: Verifikation

Nach einem GoTo kann optional eine weitere Aufnahme + Plate-Solving erfolgen,
um zu prüfen, ob das Ziel tatsächlich im Feld ist, und um das Kalibriermodell
laufend zu verfeinern (mehr Messpunkte über die Session verteilt = robusteres
Modell).

## Offene Punkte für die Implementierung

- Konkrete Parametrisierung des Achsfehlermodells (z. B. Analogon zu den
  "Polar Alignment Error" Formeln aus der Amateurastronomie, oder generische
  3D-Rotationsmatrix-Schätzung zwischen Teleskop- und Horizontsystem).
- Strategie zur Auswahl der Testaufnahme-Richtungen (Abdeckung, Vermeidung
  von Horizont/Hindernissen).
- Fehlerbehandlung: Was passiert, wenn ein Plate-Solve fehlschlägt (zu wenige
  Sterne, Wolken)?
