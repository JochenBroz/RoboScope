"""Tests für die Serienaufnahme (api/goto.py: POST /api/goto/series/start,
POST /series/stop, GET /series/status) - kontinuierliche Aufnahme -> Solve
-> Delta-Nudge-Schleife gegen ein festes Ziel, ohne max_iterations/Toleranz-
Abbruch (siehe BACKLOG.md Phase 5 "Nachführung"/"Periodische Korrektur").

Läuft als Hintergrund-Thread - die Tests steuern das Ende deterministisch,
indem der solve()-Mock nach einer festgelegten Rundenzahl selbst
_series_runner.stop() aufruft, statt über reale Wartezeiten/Sleeps zu
raten. GET /series/status wird danach kurz gepollt, bis running=False
zurückkommt (der Thread braucht noch einen Moment, um die letzte Runde
abzuschließen und sich selbst zu beenden).
"""

from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient

from backend.app.api.camera import get_camera
from backend.app.api.mount import get_mount
from backend.app.main import app
from backend.app.platesolve.astap import SolveResult

from .test_camera_api import FakeAsiCamera
from .test_mount_api import FakeExos2Mount


@pytest.fixture(autouse=True)
def reset_series_runner():
    """_series_runner ist ein Modul-Singleton (wie _mount/_camera) - ohne
    Reset würde der Zustand (und im schlimmsten Fall ein noch laufender
    Hintergrund-Thread) zwischen Tests durchsickern."""
    import backend.app.api.goto as goto_module

    goto_module._series_runner = goto_module._SeriesRunner()
    yield
    # Sicherheitsnetz: falls ein Test fehlschlägt, bevor er selbst stoppt,
    # nicht mit einem laufenden Thread in den nächsten Test weiterlaufen.
    goto_module._series_runner.stop()
    thread = goto_module._series_runner._thread
    if thread is not None:
        thread.join(timeout=2.0)


@pytest.fixture(autouse=True)
def no_settle_wait(monkeypatch):
    import backend.app.api.goto as goto_module

    monkeypatch.setattr(goto_module, "_wait_for_settle", lambda mount, **kw: None)


@pytest.fixture
def captures_dir(tmp_path, monkeypatch):
    import backend.app.api.camera as camera_module

    monkeypatch.setattr(camera_module, "CAPTURES_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def fake_mount():
    fake = FakeExos2Mount()
    fake.connect()
    app.dependency_overrides[get_mount] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_mount, None)


@pytest.fixture
def fake_camera(captures_dir):
    fake = FakeAsiCamera()
    fake.connect()
    app.dependency_overrides[get_camera] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_camera, None)


@pytest.fixture
def client():
    return TestClient(app)


def _solve_ok(ra_hours: float, dec_deg: float) -> SolveResult:
    return SolveResult(
        success=True, ra_hours=ra_hours, dec_deg=dec_deg, rotation_deg=0.0,
        pixel_scale_arcsec=1.8, message="gelöst",
    )


def _wait_until_stopped(client, timeout_s: float = 5.0):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        status = client.get("/api/goto/series/status").json()
        if not status["running"]:
            return status
        time.sleep(0.01)
    raise TimeoutError("Serienaufnahme wurde nicht innerhalb des Timeouts gestoppt")


def test_series_start_requires_mount_connected(client, fake_camera):
    resp = client.post("/api/goto/series/start", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 409
    assert "Montierung" in resp.json()["detail"]


def test_series_start_requires_camera_connected(client, fake_mount):
    resp = client.post("/api/goto/series/start", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 409
    assert "Kamera" in resp.json()["detail"]


def test_series_start_requires_exactly_one_target_spec(client, fake_mount, fake_camera):
    resp = client.post("/api/goto/series/start", json={})
    assert resp.status_code == 422
    resp2 = client.post(
        "/api/goto/series/start", json={"name": "Deneb", "ra_hours": 1.0, "dec_deg": 1.0}
    )
    assert resp2.status_code == 422


def test_series_status_without_prior_start_reports_not_running(client):
    resp = client.get("/api/goto/series/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["running"] is False
    assert body["iteration"] == 0
    assert body["steps"] == []


def test_series_runs_fixed_number_of_rounds_then_stops_itself(client, fake_mount, fake_camera, monkeypatch):
    import backend.app.api.camera as camera_module
    import backend.app.api.goto as goto_module

    # Montierung "glaubt" (z. B. nach vorherigem GoTo), exakt auf dem Ziel
    # zu stehen - der Solve zeigt trotzdem konstant einen kleinen Restfehler,
    # der bei jeder Runde erneut korrigiert wird (Restfehler bleibt gleich
    # groß, weil der Solve-Mock jedes Mal dieselbe "gemessene" Position
    # zurückgibt statt die tatsächliche Korrektur zu simulieren - hier
    # interessiert nur, dass die Schleife mehrfach durchläuft und dabei
    # nachjustiert).
    fake_mount._ra, fake_mount._dec = 5.0, 30.0
    call_count = 0

    def _fake_solve(*a, **kw):
        nonlocal call_count
        call_count += 1
        if call_count >= 3:
            goto_module._series_runner.stop()
        return _solve_ok(5.1, 30.5)

    monkeypatch.setattr(camera_module.astap, "solve", _fake_solve)

    resp = client.post("/api/goto/series/start", json={"ra_hours": 5.0, "dec_deg": 30.0, "tolerance_arcsec": 90.0})
    assert resp.status_code == 200
    assert resp.json()["running"] is True

    status = _wait_until_stopped(client)
    assert status["iteration"] == 3
    assert len(status["steps"]) == 3
    assert all(s["applied_dra_deg"] != 0.0 for s in status["steps"])  # Restfehler > Toleranz -> jedes Mal nachjustiert
    assert status["last_residual_arcsec"] > 0.0
    assert status["target_name"] is None
    assert status["real_ra_hours"] == pytest.approx(5.0)

    # Und tatsächlich wurden 3 Aufnahmen angelegt.
    listed = client.get("/api/camera/captures").json()
    assert len(listed) == 3


def test_series_continues_after_solve_failures(client, fake_mount, fake_camera, monkeypatch):
    import backend.app.api.camera as camera_module
    import backend.app.api.goto as goto_module

    fake_mount._ra, fake_mount._dec = 5.0, 30.0
    call_count = 0

    def _fake_solve(*a, **kw):
        nonlocal call_count
        call_count += 1
        if call_count <= 2:
            return SolveResult(success=False, message="keine Sterne (Tag)")
        goto_module._series_runner.stop()
        return _solve_ok(5.0, 30.0)  # trifft exakt -> kein Nudge nötig

    monkeypatch.setattr(camera_module.astap, "solve", _fake_solve)

    resp = client.post("/api/goto/series/start", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 200

    status = _wait_until_stopped(client)
    assert status["iteration"] == 3  # 2 fehlgeschlagene + 1 erfolgreiche Runde
    assert len(status["steps"]) == 1  # nur die erfolgreiche Runde erzeugt einen Schritt
    assert status["steps"][0]["applied_dra_deg"] == pytest.approx(0.0)
    assert status["last_error"] is None  # letzte Runde war wieder erfolgreich


def test_series_start_while_already_running_returns_409(client, fake_mount, fake_camera, monkeypatch):
    import backend.app.api.camera as camera_module

    entered_solve = threading.Event()
    release_solve = threading.Event()

    def _blocking_solve(*a, **kw):
        entered_solve.set()
        release_solve.wait(timeout=5.0)
        return _solve_ok(5.0, 30.0)

    monkeypatch.setattr(camera_module.astap, "solve", _blocking_solve)

    resp = client.post("/api/goto/series/start", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 200
    assert entered_solve.wait(timeout=2.0), "Hintergrund-Thread hat solve() nicht rechtzeitig erreicht"

    resp2 = client.post("/api/goto/series/start", json={"ra_hours": 6.0, "dec_deg": 20.0})
    assert resp2.status_code == 409
    assert "läuft bereits" in resp2.json()["detail"]

    # Aufräumen: laufende Runde freigeben, stoppen, sauber beenden lassen.
    client.post("/api/goto/series/stop")
    release_solve.set()
    _wait_until_stopped(client)


def test_series_stop_without_running_series_is_a_no_op(client):
    resp = client.post("/api/goto/series/stop")
    assert resp.status_code == 200
    assert resp.json()["running"] is False
