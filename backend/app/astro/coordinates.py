"""Koordinatentransformationen RA/DEC <-> Alt/Az für Standort und Zeitpunkt.

TODO: Implementieren mit astropy.coordinates (EarthLocation, AltAz, SkyCoord,
Time). Geplante Schnittstelle:

def radec_to_altaz(ra_deg, dec_deg, location, time) -> tuple[float, float]: ...
def altaz_to_radec(alt_deg, az_deg, location, time) -> tuple[float, float]: ...

`location` kommt aus config/telescopes.yaml (site.latitude_deg, ...), `time`
ist ein UTC-Zeitstempel (Aufnahmezeit bzw. aktuelle Zeit für GoTo).
"""
