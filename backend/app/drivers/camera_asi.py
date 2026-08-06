"""Ansteuerung von ZWO-ASI-Kameras (aktuell: ASI178MM) über die zwoasi-Bindings.

Grundeinstellungen (RAW16, Default-Controls, ROI) übernommen aus dem
ursprünglichen Exos2-Repo (github.com/JochenBroz/Exos2, asi_server.py /
asi_snap.py), auf eine wiederverwendbare Treiberklasse umgestellt: kein
Flask, keine automatische Verbindung beim Import. Speichert Aufnahmen als
FITS (RAW) statt PNG, damit sie unverändert weiterverarbeitet werden können
(Plate-Solving, Download).

Die native ASI-SDK-Bibliothek liegt in backend/app/drivers/vendor/libASI/
(aus dem Exos2-Repo übernommen). Für andere Betriebssysteme/Architekturen
ggf. passende libASICamera2.so gegen die dort liegende austauschen.
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, timezone

import numpy as np
import zwoasi as asi
from astropy.io import fits

logger = logging.getLogger(__name__)

_VENDOR_LIB_DIR = os.path.join(os.path.dirname(__file__), "vendor", "libASI")
_DEFAULT_LIB_PATH = os.path.join(_VENDOR_LIB_DIR, "libASICamera2.so")


class AsiCamera:
    def __init__(self, lib_path: str = _DEFAULT_LIB_PATH, camera_index: int = 0):
        self._lib_path = lib_path
        self._camera_index = camera_index
        self._camera: asi.Camera | None = None
        self._lock = threading.Lock()
        self.gain: int = 250
        self.exposure_s: float = 2.0

    # -- Verbindung -------------------------------------------------------
    def connect(self) -> None:
        if asi.zwolib is None:
            asi.init(self._lib_path)
        if asi.get_num_cameras() == 0:
            raise RuntimeError("Keine ASI-Kamera gefunden (USB-Verbindung prüfen)")
        self._camera = asi.Camera(self._camera_index)
        self._apply_default_settings()
        info = self._camera.get_camera_property()
        logger.info("ASI-Kamera verbunden: %s", info.get("Name"))

    def disconnect(self) -> None:
        if self._camera is not None:
            self._camera.close()
            self._camera = None

    @property
    def is_connected(self) -> bool:
        return self._camera is not None

    def _apply_default_settings(self) -> None:
        for _, settings in self._camera.get_controls().items():
            if settings["IsWritable"]:
                self._camera.set_control_value(settings["ControlType"], settings["DefaultValue"])
        props = self._camera.get_camera_property()
        self._camera.set_roi_start_position(0, 0)
        self._camera.set_roi_format(props["MaxWidth"], props["MaxHeight"], 1, asi.ASI_IMG_RAW16)
        self.set_gain(self.gain)
        self.set_exposure(self.exposure_s)

    # -- Einstellungen ------------------------------------------------------
    def set_gain(self, gain: int) -> None:
        self.gain = gain
        with self._lock:
            self._camera.set_control_value(asi.ASI_GAIN, gain)

    def set_exposure(self, exposure_s: float) -> None:
        self.exposure_s = exposure_s
        with self._lock:
            self._camera.set_control_value(asi.ASI_EXPOSURE, int(exposure_s * 1e6))

    # -- Aufnahme -------------------------------------------------------------
    def capture(self) -> np.ndarray:
        """Nimmt ein RAW16-Bild mit aktuellem Gain/Exposure auf."""
        with self._lock:
            return self._camera.capture()

    def capture_fits(self, path: str, header_extra: dict | None = None) -> str:
        """Nimmt ein Bild auf und speichert es als FITS (RAW) unter `path`."""
        data = self.capture()
        header = fits.Header()
        header["GAIN"] = self.gain
        header["EXPTIME"] = self.exposure_s
        header["DATE-OBS"] = datetime.now(timezone.utc).isoformat()
        if header_extra:
            for key, value in header_extra.items():
                header[key] = value
        fits.PrimaryHDU(data=data, header=header).writeto(path, overwrite=True)
        return path
