"""Tests für den automatischen Kalibrier-Workflow (api/calibration.py:
POST /api/calibration/auto-run, siehe BACKLOG.md Phase 4).

Nutzt dieselben Fakes wie test_goto_api.py (FakeExos2Mount, FakeAsiCamera)
und eine eigene, in sich geschlossene Test-Config (statt der echten
config/telescopes.yaml) - siehe Hinweis in test_goto_api.py zu
CALIBRATION_DIR/CAPTURES_DIR: Tests sollen nie versehentlich echte
Projektdateien auf einem geteilten Dateisystem lesen/schreiben.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from astropy.time import Time
from fastapi.testclient import TestClient

from backend.app.api.camera import get_camera
from backend.app.api.mount import get_mount
from backend.app.astro.coordinates import altaz_to_radec
from backend.app.calibration.roboscope import CalibrationModel
from backend.app.config import (
    AppConfig,
    AutoCalibrationConfig,
    CalibrationPoint,
    CameraSpec,
    MountConfig,
    PlatesolveConfig,
    Profile,
    SiteConfig,
    TelescopeSpec,
)
from backend.app.main import app
from backend.app.platesolve.astap import SolveResult

from .test_camera_api import FakeAsiCamera
from .test_mount_api import FakeExos2Mount

LOCATION_LAT = 48.0
LOCATION_LON = 11.0
FIXED_TIME = Time(datetime(2026, 8, 7, 22, 0, 0, tzinfo=timezone.utc))

FOUR_POINTS = [
    CalibrationPoint(label="Nordwesten", alt_deg=45.0, az_deg=315.0),
    CalibrationPoint(label="Zenit", alt_deg=90.0, az_deg=0.0),
    CalibrationPoint(label="Süden", alt_deg=45.0, az_deg=180.0),
    CalibrationPoint(label="Südwesten", alt_deg=35.0, az_deg=225.0),
]


def _make_config(points: list[CalibrationPoint]) -> AppConfig:
    return AppConfig(
        site=SiteConfig(name="Test", latitude_deg=LOCATION_LAT, longitude_deg=LOCATION_LON, elevation_m=500.0),
        mount=MountConfig(),
        active_profile="test",
        profiles={
            "test": Profile(
                label="Test",
                telescope=TelescopeSpec(aperture_mm=70, focal_length_mm=420, f_ratio=6.0),
                camera=CameraSpec(driver="zwo_asi", model="ASI178MM", pixel_size_um=2.4, resolution=[3096, 2080]),
            )
        },
        platesolve=PlatesolveConfig(),
        # settle_timeout_s ist wegen der autouse no_settle_wait-Fixture unten
        # ohne Wirkung (echte Wartezeit wird ohnehin abgeschaltet).
        auto_calibration=AutoCalibrationConfig(points=points, settle_timeout_s=0.0),
    )


@pytest.fixture
def fake_config(monkeypatch):
    """Eigene, deterministische Config statt der echten telescopes.yaml -
    patcht get_config() sowohl in calibration.py (Site/Punkte/Settle-Zeit)
    als auch in camera.py (dort für fov_from_profile() vor dem gemockten
    solve()-Aufruf gebraucht, siehe _do_solve())."""
    import backend.app.api.calibration as calibration_module
    import backend.app.api.camera as camera_module

    cfg = _make_config(FOUR_POINTS)
    monkeypatch.setattr(calibration_module, "get_config", lambda: cfg)
    monkeypatch.setattr(camera_module, "get_config", lambda: cfg)
    return cfg


@pytest.fixture
def fixed_now(monkeypatch):
    """Fixiert now_utc() in calibration.py, damit die Alt/Az->RA/DEC-
    Umrechnung für die Zielpunkte in Tests reproduzierbar ist."""
    import backend.app.api.calibration as calibration_module

    monkeypatch.setattr(calibration_module, "now_utc", lambda: FIXED_TIME)


@pytest.fixture(autouse=True)
def no_settle_wait(monkeypatch):
    # Wie in test_goto_api.py: _wait_for_settle wird von auto_run() per
    # Lazy-Import aus goto.py geholt - das Patchen des Namens im goto-Modul
    # wirkt trotzdem, weil der Import bei jedem Aufruf frisch aufgelöst wird.
    import backend.app.api.goto as goto_module

    monkeypatch.setattr(goto_module, "_wait_for_settle", lambda mount, **kw: None)


@pytest.fixture
def captures_dir(tmp_path, monkeypatch):
    import backend.app.api.camera as camera_module

    monkeypatch.setattr(camera_module, "CAPTURES_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def calibration_dir(tmp_path, monkeypatch):
    import backend.app.api.calibration as calibration_module

    cal_dir = tmp_path / "calibration"
    monkeypatch.setattr(calibration_module, "CALIBRATION_DIR", cal_dir)
    return cal_dir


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


def _real_radec_for_points(points: list[CalibrationPoint]) -> list[tuple[float, float]]:
    """Reale RA/DEC (J2000), die die konfigurierten Alt/Az-Punkte zum
    FIXED_TIME am Testort ergeben - Referenzwerte für die solve()-Mocks
    unten (simuliert eine Montierung ohne jeden Fehler: Solve findet exakt
    die Position, die die Alt/Az-Vorgabe verlangt)."""
    from astropy.coordinates import EarthLocation
    from astropy import units as u

    location = EarthLocation(lat=LOCATION_LAT * u.deg, lon=LOCATION_LON * u.deg, height=500 * u.m)
    return [altaz_to_radec(p.alt_deg, p.az_deg, location, FIXED_TIME) for p in points]


def _solve_sequence(results: list[SolveResult | None]):
    """Liefert eine solve()-Ersatzfunktion, die die übergebenen Ergebnisse
    der Reihe nach zurückgibt (None = Solve-Fehlschlag).

    Schreibt bei Erfolg zusätzlich PLTSOLVD/CRVAL1/2 in die FITS-Datei -
    genau das, was das echte astap.solve() bei Erfolg tut (persist_wcs=True,
    siehe astap.py). Ohne das würde auto_run()'s abschließender Fit-Schritt
    (der über _usable_samples() die FITS-Header erneut liest, nicht die
    Rückgabewerte von solve()) hier keine tauglichen Punkte finden - der
    unmittelbare solve_result wird von auto_run() nur für den "gelöst"-
    Status pro Punkt verwendet, nicht für den Fit selbst."""
    from astropy.io import fits

    it = iter(results)

    def _fake_solve(path, *a, **kw):
        r = next(it)
        if r is None:
            return SolveResult(success=False, message="keine Lösung gefunden")
        with fits.open(path, mode="update") as hdul:
            hdul[0].header["PLTSOLVD"] = "T"
            hdul[0].header["CRVAL1"] = r.ra_hours * 15.0
            hdul[0].header["CRVAL2"] = r.dec_deg
            hdul.flush()
        return r

    return _fake_solve


def test_auto_run_requires_mount_connected(client, fake_camera, fake_config):
    resp = client.post("/api/calibration/auto-run")
    assert resp.status_code == 409
    assert "Montierung" in resp.json()["detail"]


def test_auto_run_requires_camera_connected(client, fake_mount, fake_config):
    resp = client.post("/api/calibration/auto-run")
    assert resp.status_code == 409
    assert "Kamera" in resp.json()["detail"]


def test_auto_run_requires_at_least_three_configured_points(client, fake_mount, fake_camera, monkeypatch):
    import backend.app.api.calibration as calibration_module

    monkeypatch.setattr(calibration_module, "get_config", lambda: _make_config(FOUR_POINTS[:2]))
    resp = client.post("/api/calibration/auto-run")
    assert resp.status_code == 422
    assert "auto_calibration.points" in resp.json()["detail"]


def test_auto_run_full_success_fits_and_persists(
    client, fake_mount, fake_camera, fake_config, fixed_now, calibration_dir, monkeypatch
):
    import backend.app.api.camera as camera_module

    real_positions = _real_radec_for_points(FOUR_POINTS)
    solves = [SolveResult(success=True, ra_hours=ra, dec_deg=dec, rotation_deg=0.0, pixel_scale_arcsec=1.8, message="gelöst")
              for ra, dec in real_positions]
    monkeypatch.setattr(camera_module.astap, "solve", _solve_sequence(solves))

    resp = client.post("/api/calibration/auto-run")
    assert resp.status_code == 200
    body = resp.json()

    assert len(body["points"]) == 4
    assert body["n_solved"] == 4
    assert all(p["solved"] for p in body["points"])
    assert [p["label"] for p in body["points"]] == ["Nordwesten", "Zenit", "Süden", "Südwesten"]

    # Ohne vorherige Kalibrierung wird perfekte Poleinnordung angenommen ->
    # die angefahrenen Teleskop-Koordinaten liegen sehr nah an den realen.
    for p, (real_ra, real_dec) in zip(body["points"], real_positions):
        assert p["scope_ra_hours"] == pytest.approx(real_ra, abs=1e-4)
        assert p["scope_dec_deg"] == pytest.approx(real_dec, abs=1e-4)

    # Genug erfolgreiche Punkte -> es wurde automatisch gefittet und
    # gespeichert (wie POST /fit).
    assert body["fit"] is not None
    assert body["fit"]["n_samples"] == 4
    assert body["fit"]["rms_error_deg"] < 1e-2  # "perfekte" synthetische Montierung
    assert "aktualisiert" in body["message"]
    assert (calibration_dir / "model.json").exists()

    # Und tatsächlich vier neue Aufnahmen wurden angelegt.
    listed = client.get("/api/camera/captures").json()
    assert len(listed) == 4


def test_auto_run_continues_after_single_solve_failure(
    client, fake_mount, fake_camera, fake_config, fixed_now, calibration_dir, monkeypatch
):
    import backend.app.api.camera as camera_module

    real_positions = _real_radec_for_points(FOUR_POINTS)
    solves = [
        SolveResult(success=True, ra_hours=real_positions[0][0], dec_deg=real_positions[0][1], rotation_deg=0.0, pixel_scale_arcsec=1.8, message="gelöst"),
        None,  # Zenit: Solve schlägt fehl (z. B. durchziehende Wolke)
        SolveResult(success=True, ra_hours=real_positions[2][0], dec_deg=real_positions[2][1], rotation_deg=0.0, pixel_scale_arcsec=1.8, message="gelöst"),
        SolveResult(success=True, ra_hours=real_positions[3][0], dec_deg=real_positions[3][1], rotation_deg=0.0, pixel_scale_arcsec=1.8, message="gelöst"),
    ]
    monkeypatch.setattr(camera_module.astap, "solve", _solve_sequence(solves))

    resp = client.post("/api/calibration/auto-run")
    assert resp.status_code == 200
    body = resp.json()

    assert len(body["points"]) == 4  # der fehlgeschlagene Punkt bricht den Lauf NICHT ab
    assert body["n_solved"] == 3
    assert body["points"][1]["solved"] is False
    assert "keine Lösung" in body["points"][1]["message"]
    # Trotzdem genug für einen Fit (>= 3).
    assert body["fit"] is not None
    assert body["fit"]["n_samples"] == 3


def test_auto_run_too_few_solved_points_yields_no_fit(
    client, fake_mount, fake_camera, fake_config, fixed_now, calibration_dir, monkeypatch
):
    import backend.app.api.camera as camera_module

    real_positions = _real_radec_for_points(FOUR_POINTS)
    solves = [
        SolveResult(success=True, ra_hours=real_positions[0][0], dec_deg=real_positions[0][1], rotation_deg=0.0, pixel_scale_arcsec=1.8, message="gelöst"),
        None,
        None,
        None,
    ]
    monkeypatch.setattr(camera_module.astap, "solve", _solve_sequence(solves))

    resp = client.post("/api/calibration/auto-run")
    assert resp.status_code == 200
    body = resp.json()

    assert body["n_solved"] == 1
    assert body["fit"] is None
    assert "Zu wenige" in body["message"]
    assert not (calibration_dir / "model.json").exists()


def test_auto_run_uses_existing_calibration_model_for_targeting(
    client, fake_mount, fake_camera, fake_config, fixed_now, calibration_dir, monkeypatch
):
    """Existiert bereits ein (gemessenes) Kalibriermodell, muss auto_run()
    DESSEN real_to_scope() für die Zielberechnung verwenden statt die
    Annahme perfekter Poleinnordung - hier mit einem Modell mit spürbarem
    RA-Offset, der sich in den berechneten Teleskop-Koordinaten wiederfinden
    muss."""
    import json

    import numpy as np

    from backend.app.astro.coordinates import altaz_to_radec, altaz_to_unit_vector
    from astropy.coordinates import EarthLocation
    from astropy import units as u

    location = EarthLocation(lat=LOCATION_LAT * u.deg, lon=LOCATION_LON * u.deg, height=500 * u.m)

    # Reine RA-Nullpunkt-Rotation um die wahre Pol-Achse (keine Achsfehl-
    # stellung) - WICHTIG: ra_offset_hours ist nur ein abgeleiteter Anzeige-
    # wert (siehe roboscope.py, fit_calibration()); real_to_scope()/
    # scope_to_real() werten AUSSCHLIESSLICH rotation_matrix aus. Der Offset
    # muss also tatsächlich in die Matrix hineinkodiert werden, sonst testet
    # dieser Test nichts (eine Einheitsmatrix + ra_offset_hours=0.2 würde
    # sich wie eine echte Identität verhalten).
    pole_alt, pole_az = abs(LOCATION_LAT), 0.0
    axis = altaz_to_unit_vector(pole_alt, pole_az)
    axis = axis / np.linalg.norm(axis)
    ra_offset_hours = 0.2
    ra_offset_deg = ra_offset_hours * 15.0
    cos_a, sin_a = np.cos(np.radians(ra_offset_deg)), np.sin(np.radians(ra_offset_deg))
    k = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
    rotation_matrix = np.eye(3) + sin_a * k + (1 - cos_a) * (k @ k)

    existing = CalibrationModel(
        rotation_matrix=rotation_matrix.tolist(),
        n_samples=6,
        rms_error_deg=0.01,
        pole_error_alt_deg=0.0,
        pole_error_az_deg=0.0,
        ra_offset_hours=ra_offset_hours,
        site_latitude_deg=LOCATION_LAT,
        site_longitude_deg=LOCATION_LON,
        fitted_at_utc="2026-08-06T21:00:00+00:00",
    )
    calibration_dir.mkdir(parents=True, exist_ok=True)
    (calibration_dir / "model.json").write_text(json.dumps(existing.to_dict()))

    monkeypatch.setattr(
        __import__("backend.app.api.camera", fromlist=["astap"]).astap,
        "solve",
        lambda *a, **kw: SolveResult(success=False, message="wird hier nicht ausgewertet"),
    )

    resp = client.post("/api/calibration/auto-run")
    assert resp.status_code == 200
    body = resp.json()

    real_positions = _real_radec_for_points(FOUR_POINTS)
    for p, (real_ra, real_dec) in zip(body["points"], real_positions):
        expected_ra, expected_dec = existing.real_to_scope(real_ra, real_dec, location, FIXED_TIME)
        assert p["scope_ra_hours"] == pytest.approx(expected_ra, abs=1e-6)
        assert p["scope_dec_deg"] == pytest.approx(expected_dec, abs=1e-6)
        # Und mit dem RA-Offset ist das tatsächlich NICHT mehr ~ die reale RA.
        assert abs(p["scope_ra_hours"] - real_ra) > 0.05

    # Das bereits vorhandene Modell darf durch den (hier komplett
    # fehlschlagenden) Lauf nicht überschrieben worden sein.
    assert json.loads((calibration_dir / "model.json").read_text())["n_samples"] == 6


def test_auto_run_skips_point_with_invalid_scope_coordinates(
    client, fake_mount, fake_camera, fake_config, fixed_now, calibration_dir, monkeypatch
):
    class _AlwaysInvalidMount(FakeExos2Mount):
        @staticmethod
        def validate_coordinates(ra_hours: float, dec_deg: float) -> bool:
            return False

    fake = _AlwaysInvalidMount()
    fake.connect()
    app.dependency_overrides[get_mount] = lambda: fake
    try:
        resp = client.post("/api/calibration/auto-run")
        assert resp.status_code == 200
        body = resp.json()
        assert body["n_solved"] == 0
        assert all(not p["solved"] and p["capture_id"] is None for p in body["points"])
        assert all("außerhalb des gültigen Bereichs" in p["message"] for p in body["points"])
    finally:
        app.dependency_overrides.pop(get_mount, None)
