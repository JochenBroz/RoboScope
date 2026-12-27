"""RoboScope Backend – FastAPI-Einstiegspunkt.

Start (Dev): uvicorn backend.app.main:app --reload

Bindet die einzelnen API-Router ein (siehe backend/app/api/) und liefert das
Web-Frontend (frontend/index.html) unter "/" mit aus – dieselbe FastAPI-
Instanz bedient später auch den Raspberry Pi, kein separater Webserver
nötig.
"""

import logging
from pathlib import Path

# Muss VOR den backend.app.api-Importen passieren: sobald irgendein
# importiertes Modul (z. B. zwoasi) selbst als erstes eine logging.warning()
# o.ä. absetzt, konfiguriert Python beim ersten Aufruf implizit einen
# Default-Handler auf Level WARNING - ein späteres basicConfig() ohne
# force=True wäre dann wirkungslos und logger.info(...) bliebe stumm.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    force=True,
)

from fastapi import FastAPI  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from backend.app.api import calibration, camera, goto, limits, mount, series  # noqa: E402

app = FastAPI(
    title="RoboScope",
    description="Steuerung für selbstausrichtendes Roboter-Teleskop (EXOS II + ZWO ASI)",
    version="0.1.0",
)

app.include_router(camera.router, prefix="/api/camera", tags=["camera"])
app.include_router(mount.router, prefix="/api/mount", tags=["mount"])
app.include_router(calibration.router, prefix="/api/calibration", tags=["calibration"])
app.include_router(goto.router, prefix="/api/goto", tags=["goto"])
app.include_router(limits.router, prefix="/api/limits", tags=["limits"])
app.include_router(series.router, prefix="/api/series", tags=["series"])


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


# Muss NACH den API-Routern gemountet werden, sonst würde der Catch-All von
# StaticFiles ("/") die /api/... Routen verdecken.
_FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
if _FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(_FRONTEND_DIR), html=True), name="frontend")
