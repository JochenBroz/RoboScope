"""Astronomische Hilfsfunktionen: Koordinatentransformationen (coordinates.py),
Standort-/Zeit-Helfer (site.py).

Deaktiviert astropys automatischen IERS-Tabellen-Download (Erdrotations-
Korrekturdaten für Sub-Bogensekunden-Präzision): RoboScope braucht diese
Präzision nicht (Zielgröße ist "Objekt im Feld", nicht Pixel-genau), und ein
Netzwerk-Download beim Start ist auf dem später geplanten Raspberry-Pi-
Deployment (Phase 7, ggf. ohne zuverlässiges Internet) ein unnötiges
Fehlerrisiko. astropy fällt dann auf die eingebauten IERS-B-Daten zurück
(Genauigkeit im Bereich von unter einer Bogensekunde - für unsere Zwecke
irrelevant)."""

from astropy.utils import iers

iers.conf.auto_download = False
# Ohne aktuelle IERS-Tabelle (s.o.) warnt astropy bei jeder Alt/Az-Umrechnung
# für "zu neue" Zeitpunkte - für uns irrelevant (siehe oben), daher still.
iers.conf.iers_degraded_accuracy = "ignore"
