"""Laden der Teleskop-/Kamera-/Standort-Konfiguration aus config/telescopes.yaml
(Fallback: config/telescopes.example.yaml, falls lokale Datei noch nicht
angelegt wurde – siehe scripts/setup_dev.sh).
"""

from __future__ import annotations

import functools
import logging
from pathlib import Path

import yaml
from pydantic import BaseModel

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
    # Suchradius für ASTAPs Spiralsuche um die (unbekannte) Zielposition -
    # ohne RA/DEC-Hinweis (siehe astap.py: wir kennen die reale Himmels-
    # position ja gerade noch nicht, das soll das Solving erst liefern)
    # muss das weit genug sein, um blind zu finden. 60° ist ein Kompromiss
    # zwischen Trefferwahrscheinlichkeit und Dauer; bei Bedarf hochsetzen
    # (bis 180° = ganzer Himmel, laut ASTAP-Doku ca. 380s Suchdauer).
    search_radius_deg: float = 60.0


class AppConfig(BaseModel):
    site: SiteConfig = SiteConfig()
    mount: MountConfig = MountConfig()
    active_profile: str
    profiles: dict[str, Profile]
    platesolve: PlatesolveConfig = PlatesolveConfig()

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
