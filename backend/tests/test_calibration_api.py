"""Tests für die Kalibrier-API (calibration.py) - schreibt echte, minimale
FITS-Dateien mit den relevanten Headern (SCOPERA/SCOPEDEC, PLTSOLVD/CRVAL1/2,
DATE-OBS) direkt in ein Test-CAPTURES_DIR, statt über Kamera/ASTAP zu gehen -
die sind bereits einzeln in test_camera_api.py bzw. test_platesolve_astap.py
abgedeckt. Hier geht es nur um die Verdrahtung: taugliche Aufnahmen finden,
fitten, Ergebnis speichern/abrufen.
"""

from __future__ import annotations

import numpy as np
import pytest
from astropy.io import fits
from fastapi.testclient import TestClient

from backend.app.main import app

# Dieselben synthetischen "echten" Himmelspositionen wie in
# test_calibration_roboscope.py, hier aber direkt als (scope==real)-Paare
# verwendet (keine Fehlstellung) - für die API-Tests interessiert nur, dass
# die Verdrahtung stimmt, nicht nochmal die Sphärentrigonometrie (die ist in
# test_calibration_roboscope.py bereits mit bekannten Fehlstellungen geprüft).
POSITIONS = [
    (1.0, 40.0), (5.0, 60.0), (9.0, 20.0), (13.0, 50.0), (17.0, 10.0), (21.0, 70.0),
]


def _write_capture(
    path,
    *,
    scope_ra=None,
    scope_dec=None,
    solved_ra_deg=None,
    solved_dec_deg=None,
    date_obs="2026-08-06T21:00:00+00:00",
    frame_type=None,
):
    header = fits.Header()
    header["GAIN"] = 200
    header["EXPTIME"] = 5.0
    header["DATE-OBS"] = date_obs
    if scope_ra is not None:
        header["SCOPERA"] = scope_ra
        header["SCOPEDEC"] = scope_dec
    if solved_ra_deg is not None:
        header["PLTSOLVD"] = "T"
        header["CRVAL1"] = solved_ra_deg
        header["CRVAL2"] = solved_dec_deg
    if frame_type is not None:
        header["IMAGETYP"] = frame_type
    data = np.zeros((16, 16), dtype=np.uint16)
    fits.PrimaryHDU(data=data, header=header).writeto(path, overwrite=True)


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
def client():
    return TestClient(app)


def _seed_usable_captures(captures_dir, n=6, with_extra_unsolved=0, with_extra_no_scope=0):
    for i, (ra, dec) in enumerate(POSITIONS[:n]):
        _write_capture(
            captures_dir / f"20260806T2100{i:02d}0000Z.fits",
            scope_ra=ra, scope_dec=dec, solved_ra_deg=ra * 15.0, solved_dec_deg=dec,
        )
    for i in range(with_extra_unsolved):
        _write_capture(captures_dir / f"unsolved_{i}.fits", scope_ra=2.0, scope_dec=10.0)
    for i in range(with_extra_no_scope):
        _write_capture(captures_dir / f"noscope_{i}.fits", solved_ra_deg=30.0, solved_dec_deg=10.0)


def test_samples_lists_only_captures_with_scope_and_solved_position(client, captures_dir):
    _seed_usable_captures(captures_dir, n=3, with_extra_unsolved=1, with_extra_no_scope=1)

    resp = client.get("/api/calibration/samples")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 3
    assert all(s["scope_ra_hours"] is not None and s["solved_ra_hours"] is not None for s in body)


def test_samples_excludes_dark_and_flat_frames_even_with_scope_and_solved_position(client, captures_dir):
    # In der Praxis bekommen Dark/Flat nie eine Teleskop-Position eingebettet
    # (siehe camera.py) - dieser Test simuliert trotzdem den (eigentlich
    # unmöglichen) Fall eines manuell nachbearbeiteten Headers, um die
    # explizite frame_type-Prüfung in _usable_samples() als zweite
    # Absicherung ("Verteidigung in der Tiefe") zu verifizieren.
    _seed_usable_captures(captures_dir, n=3)
    _write_capture(
        captures_dir / "dark_with_fake_scope_and_solve.fits",
        scope_ra=5.0, scope_dec=30.0, solved_ra_deg=75.0, solved_dec_deg=30.0, frame_type="DARK",
    )
    _write_capture(
        captures_dir / "flat_with_fake_scope_and_solve.fits",
        scope_ra=9.0, scope_dec=20.0, solved_ra_deg=135.0, solved_dec_deg=20.0, frame_type="FLAT",
    )

    resp = client.get("/api/calibration/samples")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 3  # nur die 3 echten Light-Punkte, Dark/Flat ausgeschlossen
    assert all("dark" not in s["capture_id"] and "flat" not in s["capture_id"] for s in body)


def test_fit_requires_at_least_three_samples(client, captures_dir, calibration_dir):
    _seed_usable_captures(captures_dir, n=2)
    resp = client.post("/api/calibration/fit")
    assert resp.status_code == 422


def test_fit_succeeds_and_persists_result(client, captures_dir, calibration_dir):
    _seed_usable_captures(captures_dir, n=6)

    resp = client.post("/api/calibration/fit")
    assert resp.status_code == 200
    body = resp.json()
    assert body["n_samples"] == 6
    assert body["rms_error_deg"] < 1e-3  # scope == real hier, keine Fehlstellung eingebaut
    assert len(body["sample_capture_ids"]) == 6
    assert len(body["rotation_matrix"]) == 3

    # Ergebnis wurde gespeichert und ist per GET wieder abrufbar.
    resp2 = client.get("/api/calibration/result")
    assert resp2.status_code == 200
    assert resp2.json()["n_samples"] == 6


def test_fit_with_explicit_capture_id_subset(client, captures_dir, calibration_dir):
    _seed_usable_captures(captures_dir, n=6)
    ids = [s["capture_id"] for s in client.get("/api/calibration/samples").json()][:4]

    resp = client.post("/api/calibration/fit", json={"capture_ids": ids})
    assert resp.status_code == 200
    assert resp.json()["n_samples"] == 4
    assert sorted(resp.json()["sample_capture_ids"]) == sorted(ids)


def test_fit_with_unknown_capture_id_returns_422(client, captures_dir, calibration_dir):
    _seed_usable_captures(captures_dir, n=3)
    resp = client.post("/api/calibration/fit", json={"capture_ids": ["does-not-exist"]})
    assert resp.status_code == 422


def test_result_without_prior_fit_returns_404(client, calibration_dir):
    resp = client.get("/api/calibration/result")
    assert resp.status_code == 404
