"""Tests für backend/app/drivers/camera_asi.py, die keine echte Kamera
brauchen (nur AsiCamera.capture() wird gemockt, kein zwoasi/SDK nötig).
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

import numpy as np
from astropy.io import fits

from backend.app.drivers.camera_asi import AsiCamera


def test_date_obs_is_stamped_before_exposure_not_after(tmp_path, monkeypatch):
    """Regressionstest: DATE-OBS wurde früher NACH der (blockierenden)
    Belichtung gestempelt statt davor - FITS-Konvention ist Belichtungs-
    BEGINN, und die RoboScope-Kalibrierung nutzt DATE-OBS als Zeitreferenz
    für die RA/DEC<->Alt/Az-Umrechnung (ein Versatz um die Belichtungsdauer
    wäre bei 15-30s Belichtung ein Fehler von mehreren hundert Bogensekunden
    gewesen, siehe Chat-Historie / commit message)."""
    cam = AsiCamera()
    cam.gain = 100
    cam.exposure_s = 2.0

    def fake_capture() -> np.ndarray:
        time.sleep(0.2)  # simuliert eine spürbar lange Belichtung
        return np.zeros((4, 4), dtype=np.uint16)

    monkeypatch.setattr(cam, "capture", fake_capture)

    before = datetime.now(timezone.utc)
    path = cam.capture_fits(str(tmp_path / "test.fits"))
    after = datetime.now(timezone.utc)

    date_obs = datetime.fromisoformat(fits.getheader(path)["DATE-OBS"])

    assert before <= date_obs
    # DATE-OBS muss klar VOR dem Ende liegen (mit Sicherheitsabstand zur
    # simulierten 0.2s-Belichtung) - alte, fehlerhafte Implementierung hätte
    # hier einen Wert sehr nah an `after` geliefert.
    assert (after - date_obs).total_seconds() > 0.15
