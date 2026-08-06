"""RoboScope Backend – FastAPI-Einstiegspunkt.

Start (Dev): uvicorn backend.app.main:app --reload

Bindet die einzelnen API-Router ein (siehe backend/app/api/) und liefert das
Web-Frontend (frontend/index.html) unter "/" mit aus – dieselbe FastAPI-
Instanz bedient später auch den Raspberry Pi, kein separater Webserver
nötig.
"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from backend.app.api import calibration, camera, goto, mount

app = FastAPI(
    title="RoboScope",
    description="Steuerung für selbstausrichtendes Roboter-Teleskop (EXOS II + ZWO ASI)",
    version="0.1.0",
)

app.include_router(camera.router, prefix="/api/camera", tags=["camera"])
app.include_router(mount.router, prefix="/api/mount", tags=["mount"])
app.include_router(calibration.router, prefix="/api/calibration", tags=["calibration"])
app.include_router(goto.router, prefix="/api/goto", tags=["goto"])


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


# Muss NACH den API-Routern gemountet werden, sonst würde der Catch-All von
# StaticFiles ("/") die /api/... Routen verdecken.
_FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
if _FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(_FRONTEND_DIR), html=True), name="frontend")
