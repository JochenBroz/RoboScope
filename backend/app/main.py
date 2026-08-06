"""RoboScope Backend – FastAPI-Einstiegspunkt.

Start (Dev): uvicorn backend.app.main:app --reload

Bindet die einzelnen API-Router ein. Die Router selbst enthalten noch keine
Logik, nur die Struktur (siehe backend/app/api/).
"""

from fastapi import FastAPI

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
