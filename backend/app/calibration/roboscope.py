"""Kernlogik der RoboScope-Selbstausrichtung.

Siehe docs/roboscope_algorithm.md für die Herleitung. Geplante Schnittstelle:

class CalibrationSample:
    ra_scope_deg: float
    dec_scope_deg: float
    ra_real_deg: float
    dec_real_deg: float
    timestamp_utc: "datetime"

class CalibrationModel:
    '''Geschätzte Achslage (Polhöhen-/Azimutfehler) + RA/DEC-Nullpunkt-Offset.'''
    def scope_to_altaz(self, ra_scope_deg, dec_scope_deg, time) -> tuple[float, float]: ...
    def altaz_to_scope(self, alt_deg, az_deg, time) -> tuple[float, float]: ...

def fit_calibration(samples: list[CalibrationSample], location) -> CalibrationModel:
    '''Ausgleichsrechnung über die Messpunkte (siehe docs/roboscope_algorithm.md, Schritt 4).'''
"""
