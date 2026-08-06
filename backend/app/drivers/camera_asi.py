"""Ansteuerung von ZWO-ASI-Kameras (aktuell: ASI178MM) über die zwoasi-Bindings.

Grundeinstellungen (RAW16, Default-Controls, ROI) übernommen aus dem
ursprünglichen Exos2-Repo (github.com/JochenBroz/Exos2, asi_server.py /
asi_snap.py), auf eine wiederverwendbare Treiberklasse umgestellt: kein
Flask, keine automatische Verbindung beim Import. Speichert Aufnahmen als
FITS (RAW) statt PNG, damit sie unverändert weiterverarbeitet werden können
(Plate-Solving, Download).

Die native ASI-SDK-Bibliothek liegt in backend/app/drivers/vendor/libASI/.
Aus dem Exos2-Repo (Raspberry Pi/Linux) ist nur libASICamera2.so dabei. Für
macOS (Laptop-Entwicklung) fehlt die Datei bewusst, da ZWO sie nicht frei
redistribuierbar über GitHub o. ä. anbietet – siehe Fehlermeldung beim
Verbinden bzw. README-Hinweis für den Download-Link und wo die Datei
abzulegen ist.

Pfad-Auflösung (erster Treffer gewinnt):
  1. explizit übergebener `lib_path`
  2. Umgebungsvariable ASI_SDK_LIB_PATH
  3. backend/app/drivers/vendor/libASI/<plattformspezifischer Dateiname>
  4. ein paar gängige Systempfade (Homebrew, /usr/local/lib)
"""

from __future__ import annotations

import logging
import os
import platform
import threading
from datetime import datetime, timezone

import numpy as np
import zwoasi as asi
from astropy.io import fits

logger = logging.getLogger(__name__)

_VENDOR_LIB_DIR = os.path.join(os.path.dirname(__file__), "vendor", "libASI")

_LIB_FILENAMES = {
    "Darwin": "libASICamera2.dylib",
    "Linux": "libASICamera2.so",
    "Windows": "ASICamera2.dll",
}


def _candidate_lib_paths() -> list[str]:
    filename = _LIB_FILENAMES.get(platform.system(), "libASICamera2.so")
    candidates = [
        os.environ.get("ASI_SDK_LIB_PATH"),
        os.path.join(_VENDOR_LIB_DIR, filename),
        f"/opt/homebrew/lib/{filename}",
        f"/usr/local/lib/{filename}",
    ]
    return [c for c in candidates if c]


def resolve_lib_path() -> str:
    """Sucht die native ASI-SDK-Bibliothek an den bekannten Orten.

    Wirft FileNotFoundError mit einer Anleitung, falls nichts gefunden wird.
    """
    candidates = _candidate_lib_paths()
    for path in candidates:
        if os.path.exists(path):
            return path
    searched = "\n  - ".join(candidates)
    raise FileNotFoundError(
        "ASI-SDK-Bibliothek nicht gefunden. Gesucht an:\n  - "
        f"{searched}\n\n"
        "Download: https://download.astronomy-imaging-camera.com/download/asi-camera-sdk-linux-mac/\n"
        "(ZIP enthält je Plattform einen lib/-Ordner, z. B. lib/mac/libASICamera2.dylib "
        "bzw. für Apple Silicon eine arm64-Variante ab SDK-Version 1.4x.)\n"
        f"Datei nach {os.path.join(_VENDOR_LIB_DIR, _LIB_FILENAMES.get(platform.system(), 'libASICamera2.so'))} "
        "kopieren, oder Pfad über die Umgebungsvariable ASI_SDK_LIB_PATH setzen.\n"
        "Auf Apple Silicon zusätzlich 'brew install libusb' (wird von der SDK-Lib benötigt)."
    )


class AsiCamera:
    def __init__(self, lib_path: str | None = None, camera_index: int = 0):
        self._lib_path = lib_path
        self._camera_index = camera_index
        self._camera: asi.Camera | None = None
        self._lock = threading.Lock()
        self.gain: int = 250
        self.exposure_s: float = 2.0

    # -- Verbindung -------------------------------------------------------
    def connect(self) -> None:
        if asi.zwolib is None:
            asi.init(self._lib_path or resolve_lib_path())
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
        """Nimmt ein Bild auf und speichert es als FITS (RAW) unter `path`.

        DATE-OBS wird VOR dem eigentlichen (blockierenden, bis zu mehrere
        zehn Sekunden dauernden) Belichtungsaufruf gestempelt, nicht danach
        - FITS-Konvention ist DATE-OBS = Beginn der Belichtung, nicht Ende.
        Das ist nicht nur Kosmetik: die RoboScope-Kalibrierung (siehe
        calibration/roboscope.py) nutzt DATE-OBS als Zeitreferenz für die
        RA/DEC<->Alt/Az-Umrechnung - ein systematischer Versatz um die
        Belichtungsdauer (bei 15-30s Belichtung mehrere hundert Bogen-
        sekunden Fehler durch die Erddrehung) hätte sich sonst direkt in die
        Ausgleichsrechnung eingeschlichen."""
        started_at = datetime.now(timezone.utc)
        data = self.capture()
        header = fits.Header()
        header["GAIN"] = self.gain
        header["EXPTIME"] = self.exposure_s
        header["DATE-OBS"] = started_at.isoformat()
        if header_extra:
            for key, value in header_extra.items():
                header[key] = value
        fits.PrimaryHDU(data=data, header=header).writeto(path, overwrite=True)
        return path
