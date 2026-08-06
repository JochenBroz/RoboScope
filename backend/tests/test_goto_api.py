"""Tests für die GoTo-API (goto.py): Katalogname/RA-DEC -> Kalibriermodell
(real_to_scope) -> Montierung. Nutzt eine Fake-Montierung (siehe
test_mount_api.py) und ein per Hand geschriebenes Kalibriermodell (kein
echter Fit nötig - die Fit-Mathematik ist bereits in
test_calibration_roboscope.py separat geprüft).
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from backend.app.api.mount import get_mount
from backend.app.calibration.roboscope import CalibrationModel
from backend.app.main import app

from .test_mount_api import FakeExos2Mount


@pytest.fixture
def fake_mount():
    fake = FakeExos2Mount()
    fake.connect()
    app.dependency_overrides[get_mount] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_mount, None)


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def calibration_dir(tmp_path, monkeypatch):
    import backend.app.api.calibration as calibration_module

    cal_dir = tmp_path / "calibration"
    monkeypatch.setattr(calibration_module, "CALIBRATION_DIR", cal_dir)
    return cal_dir


def _identity_model() -> CalibrationModel:
    """Kalibriermodell ohne Fehlstellung (Einheitsmatrix als Rotation) -
    Teleskop-RA/DEC == reale RA/DEC, macht erwartete Werte im Test einfach
    nachvollziehbar (die eigentliche Fit-Mathematik/Rotationsschätzung ist
    bereits separat in test_calibration_roboscope.py geprüft)."""
    return CalibrationModel(
        rotation_matrix=[[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
        n_samples=3,
        rms_error_deg=0.001,
        pole_error_alt_deg=0.0,
        pole_error_az_deg=0.0,
        ra_offset_hours=0.0,
        site_latitude_deg=48.0,
        site_longitude_deg=11.0,
        fitted_at_utc="2026-08-06T21:00:00+00:00",
    )


@pytest.fixture
def calibrated(calibration_dir):
    calibration_dir.mkdir(parents=True, exist_ok=True)
    (calibration_dir / "model.json").write_text(json.dumps(_identity_model().to_dict()))


def test_goto_target_without_connection_fails(client, calibrated):
    resp = client.post("/api/goto/target", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 409


def test_goto_target_without_calibration_fails(client, fake_mount, calibration_dir):
    # calibration_dir (ohne "calibrated"-Fixture) leitet CALIBRATION_DIR auf
    # ein leeres tmp_path um - sonst würde dieser Test versehentlich das
    # echte data/calibration/model.json im Projektordner sehen (auf einem
    # geteilten Dateisystem wie hier durchaus vorhanden, siehe Chat).
    resp = client.post("/api/goto/target", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 409
    assert "Kalibrierung" in resp.json()["detail"]


def test_goto_target_with_direct_coordinates(client, fake_mount, calibrated):
    resp = client.post("/api/goto/target", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 200
    body = resp.json()
    assert body["real_ra_hours"] == pytest.approx(5.0)
    assert body["real_dec_deg"] == pytest.approx(30.0)
    # Identitäts-Kalibriermodell -> Teleskop-RA/DEC (nach Hin- und Rückweg
    # über Alt/Az) liegt sehr nah an den echten Koordinaten.
    assert body["scope_ra_hours"] == pytest.approx(5.0, abs=1e-6)
    assert body["scope_dec_deg"] == pytest.approx(30.0, abs=1e-6)
    # Und die Fake-Montierung hat tatsächlich genau dahin geslewt.
    assert fake_mount._ra == pytest.approx(5.0, abs=1e-6)
    assert fake_mount._dec == pytest.approx(30.0, abs=1e-6)


def test_goto_target_by_name(client, fake_mount, calibrated, monkeypatch):
    import backend.app.api.goto as goto_module

    monkeypatch.setattr(goto_module, "resolve_target", lambda name: (20.69, 45.28))  # Deneb-ish

    resp = client.post("/api/goto/target", json={"name": "Deneb"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["target_name"] == "Deneb"
    assert body["real_ra_hours"] == pytest.approx(20.69)
    assert body["real_dec_deg"] == pytest.approx(45.28)


def test_goto_target_unknown_name_returns_422(client, fake_mount, calibrated, monkeypatch):
    import backend.app.api.goto as goto_module

    def _raise(name):
        raise Exception("nicht gefunden")

    monkeypatch.setattr(goto_module, "resolve_target", _raise)
    resp = client.post("/api/goto/target", json={"name": "Nichtsstern"})
    assert resp.status_code == 422


def test_goto_target_requires_exactly_one_spec(client, fake_mount, calibrated):
    resp = client.post("/api/goto/target", json={})
    assert resp.status_code == 422
    resp2 = client.post("/api/goto/target", json={"name": "Deneb", "ra_hours": 1.0, "dec_deg": 1.0})
    assert resp2.status_code == 422
