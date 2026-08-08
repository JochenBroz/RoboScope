"""Laden der Teleskop-/Kamera-/Standort-Konfiguration aus config/telescopes.yaml
(Fallback: config/telescopes.example.yaml, falls lokale Datei noch nicht
angelegt wurde – siehe scripts/setup_dev.sh).
"""

from __future__ import annotations

import functools
import logging
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

ROOT_DIR = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT_DIR / "config"
DATA_DIR = ROOT_DIR / "data"
CAPTURES_DIR = DATA_DIR / "captures"
CALIBRATION_DIR = DATA_DIR / "calibration"

CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
CALIBRATION_DIR.mkdir(parents=True, exist_ok=True)


class SiteConfig(BaseModel):
    name: str = "Unbekannt"
    latitude_deg: float = 0.0
    longitude_deg: float = 0.0
    elevation_m: float = 0.0


class MountConfig(BaseModel):
    driver: str = "exos2"
    connection: str = "usb"
    port: str = "auto"


class TelescopeSpec(BaseModel):
    aperture_mm: float
    focal_length_mm: float
    f_ratio: float | None = None


class CameraSpec(BaseModel):
    driver: str = "zwo_asi"
    model: str
    pixel_size_um: float | None = None
    resolution: list[int] | None = None
    cooled: bool = False


class Profile(BaseModel):
    label: str
    telescope: TelescopeSpec
    camera: CameraSpec


class PlatesolveConfig(BaseModel):
    engine: str = "astap"
    executable: str = "astap"
    # Suchradius für ASTAPs Spiralsuche. WICHTIG: ohne -ra/-spd-Hinweis (den
    # wir absichtlich nicht geben, siehe astap.py) verankert ASTAP die Suche
    # an einer Default-Position, die mit unserer echten Himmelsposition
    # nichts zu tun hat - ein Radius von z.B. 60° sucht dann nur 60° um die
    # FALSCHE Stelle und findet nichts, ganz unabhängig von Bildqualität!
    # Laut ASTAP/CCDciel-Doku wird ein echter Ganzer-Himmel-Blindsolve erst
    # ab Radius > 180° ausgelöst. Deshalb Default 200° (Suchdauer laut Doku
    # bis ca. 380s im schlechtesten Fall - siehe auch timeout_s unten).
    search_radius_deg: float = 200.0
    # Muss zum Suchradius passen: ein echter Blind-Solve kann laut ASTAP-Doku
    # bis zu ca. 380s dauern, deshalb hier grosszügig bemessen.
    timeout_s: float = 400.0


class CalibrationPoint(BaseModel):
    """Ein Alt/Az-Kalibrierpunkt für den automatischen Kalibrier-Workflow
    (siehe api/calibration.py: POST /api/calibration/auto-run). Bewusst
    Alt/Az statt RA/DEC: eine Alt/Az-Position ist an einem festen Standort
    zeitunabhängig gültig (z. B. "45° über dem Horizont Richtung Südwesten"
    zeigt an einem Beobachtungsplatz mit eingeschränkter Sicht immer auf
    dieselbe freie Stelle), während eine feste RA/DEC im Laufe der Nacht
    durch den Himmel wandert und irgendwann hinter Bäumen/Häusern verschwindet.
    Az zählt wie überall in RoboScope von Nord (0°) über Ost (90°), Süd
    (180°), West (270°) - siehe astro/coordinates.py."""

    label: str = ""
    alt_deg: float = Field(ge=0.0, le=90.0)
    az_deg: float = Field(ge=0.0, lt=360.0)


class AutoCalibrationConfig(BaseModel):
    # Ohne konfigurierte Punkte lehnt POST /api/calibration/auto-run mit
    # einer klaren Fehlermeldung ab (siehe api/calibration.py) - kein
    # sinnvoller Default, da die Punkte von der Horizontsicht am jeweiligen
    # Beobachtungsplatz abhängen.
    points: list[CalibrationPoint] = []
    # Wartezeit nach jedem GoTo, bis die Montierung als eingeschwungen gilt,
    # bevor aufgenommen wird - dieselbe Logik wie beim Feinzentrieren
    # (api/goto.py: _wait_for_settle). Großzügig bemessen (siehe dortige
    # Bug-3-Dokumentation vom 2026-08-09): die tatsächliche Slew-
    # Geschwindigkeit dieser Montierung ist unbekannt, ein zu kurzer Timeout
    # lässt eine Aufnahme/den nächsten Punkt starten, während noch geslewt
    # wird - schlimmer als ein paar Sekunden länger zu warten.
    settle_timeout_s: float = 90.0


class AppConfig(BaseModel):
    site: SiteConfig = SiteConfig()
    mount: MountConfig = MountConfig()
    active_profile: str
    profiles: dict[str, Profile]
    platesolve: PlatesolveConfig = PlatesolveConfig()
    auto_calibration: AutoCalibrationConfig = AutoCalibrationConfig()

    @property
    def active(self) -> Profile:
        return self.profiles[self.active_profile]


def _config_path() -> Path:
    local = CONFIG_DIR / "telescopes.yaml"
    if local.exists():
        return local
    logger.warning(
        "config/telescopes.yaml nicht gefunden, verwende telescopes.example.yaml "
        "(siehe scripts/setup_dev.sh zum Anlegen einer lokalen Kopie)."
    )
    return CONFIG_DIR / "telescopes.example.yaml"


@functools.lru_cache
def get_config() -> AppConfig:
    with open(_config_path()) as f:
        raw = yaml.safe_load(f)
    return AppConfig.model_validate(raw)
