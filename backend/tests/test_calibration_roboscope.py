"""Tests für die RoboScope-Kalibrierrechnung (calibration/roboscope.py).

Der wichtigste Test hier ist `test_fit_recovers_known_pole_error_and_offset`:
er konstruiert synthetische Kalibrierpunkte aus einer BEKANNTEN
Achsfehlstellung + RA-Offset und prüft, dass `fit_calibration()` genau diese
Werte zurückgewinnt (nicht nur "irgendeine" Rotation, die zufällig passt).
Ohne echte Hardware ist das die einzige verlässliche Art, die Sphären-
trigonometrie/Rotationsschätzung auf Vorzeichen-/Konventionsfehler zu prüfen.
"""

from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import pytest
from astropy.coordinates import EarthLocation
from astropy.time import Time
from astropy import units as u

from backend.app.astro.coordinates import altaz_to_radec, altaz_to_unit_vector, radec_to_altaz, unit_vector_to_altaz
from backend.app.calibration.roboscope import (
    CalibrationModel,
    CalibrationSample,
    _rotation_between_vectors,
    fit_calibration,
)

LOCATION = EarthLocation(lat=48.0 * u.deg, lon=11.0 * u.deg, height=500 * u.m)
BASE_TIME = datetime(2026, 8, 6, 21, 0, 0, tzinfo=timezone.utc)

# "Echte" Himmelspositionen für die synthetischen Kalibrierpunkte - beliebig
# über RA/DEC verteilt, keine besondere Bedeutung, nur Streuung wichtig.
REAL_POSITIONS = [
    (1.0, 40.0), (5.0, 60.0), (9.0, 20.0), (13.0, 50.0),
    (17.0, 10.0), (21.0, 70.0), (3.5, -5.0), (23.0, 35.0),
]


def _synthetic_rotation(pole_error_alt_deg: float, pole_error_az_deg: float, ra_offset_hours: float) -> np.ndarray:
    """Baut eine 3D-Rotation R mit GENAU der gewünschten Polachsenfehlstellung
    und dem gewünschten RA-Offset - die Umkehrung der Zerlegung in
    fit_calibration(), zum Testen der Rückgewinnung."""
    lat = LOCATION.lat.deg
    pole_alt, pole_az = abs(lat), (0.0 if lat >= 0 else 180.0)
    v_true_pole = altaz_to_unit_vector(pole_alt, pole_az)

    ra_offset_deg = ra_offset_hours * 15.0
    cos_a, sin_a = np.cos(np.radians(ra_offset_deg)), np.sin(np.radians(ra_offset_deg))
    axis = v_true_pole / np.linalg.norm(v_true_pole)
    # Rodrigues-Rotationsformel um `axis` um ra_offset_deg.
    k = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
    r_ra = np.eye(3) + sin_a * k + (1 - cos_a) * (k @ k)

    v_real_pole = altaz_to_unit_vector(pole_alt + pole_error_alt_deg, pole_az + pole_error_az_deg)
    r_tilt = _rotation_between_vectors(v_true_pole, v_real_pole)

    return r_tilt @ r_ra


def _make_synthetic_samples(r_known: np.ndarray) -> list[CalibrationSample]:
    samples = []
    for i, (ra, dec) in enumerate(REAL_POSITIONS):
        time = Time(BASE_TIME)
        alt_r, az_r = radec_to_altaz(ra, dec, LOCATION, time)
        v_real = altaz_to_unit_vector(alt_r, az_r)
        v_scope = r_known.T @ v_real  # Umkehrung von v_real = R @ v_scope
        alt_s, az_s = unit_vector_to_altaz(v_scope)
        scope_ra, scope_dec = altaz_to_radec(alt_s, az_s, LOCATION, time)
        samples.append(
            CalibrationSample(
                scope_ra_hours=scope_ra,
                scope_dec_deg=scope_dec,
                real_ra_hours=ra,
                real_dec_deg=dec,
                timestamp_utc=BASE_TIME,
                capture_id=f"sample_{i}",
            )
        )
    return samples


def test_fit_recovers_known_pole_error_and_offset():
    known_pole_alt_error = 0.6   # Grad
    known_pole_az_error = -1.1   # Grad
    known_ra_offset_hours = 0.15  # ~2.25 Grad

    r_known = _synthetic_rotation(known_pole_alt_error, known_pole_az_error, known_ra_offset_hours)
    samples = _make_synthetic_samples(r_known)

    model = fit_calibration(samples, LOCATION)

    assert model.n_samples == len(REAL_POSITIONS)
    assert model.rms_error_deg < 1e-6  # synthetische Daten sind exakt
    assert model.pole_error_alt_deg == pytest.approx(known_pole_alt_error, abs=1e-4)
    assert model.pole_error_az_deg == pytest.approx(known_pole_az_error, abs=1e-4)
    assert model.ra_offset_hours == pytest.approx(known_ra_offset_hours, abs=1e-4)
    assert model.sample_capture_ids == [f"sample_{i}" for i in range(len(REAL_POSITIONS))]
    assert len(model.sample_residuals_arcsec) == len(REAL_POSITIONS)
    assert all(r < 0.01 for r in model.sample_residuals_arcsec)  # synthetische Daten sind exakt


def test_scope_to_real_and_back_round_trip():
    r_known = _synthetic_rotation(0.6, -1.1, 0.15)
    samples = _make_synthetic_samples(r_known)
    model = fit_calibration(samples, LOCATION)

    time = Time(BASE_TIME)
    real_ra, real_dec = 8.0, 33.0
    scope_ra, scope_dec = model.real_to_scope(real_ra, real_dec, LOCATION, time)
    recovered_ra, recovered_dec = model.scope_to_real(scope_ra, scope_dec, LOCATION, time)

    assert recovered_ra == pytest.approx(real_ra, abs=1e-6)
    assert recovered_dec == pytest.approx(real_dec, abs=1e-6)


def test_perfect_alignment_gives_near_identity_rotation_and_zero_error():
    # Keine Fehlstellung, kein Offset -> Teleskop-RA/DEC == reale RA/DEC.
    samples = [
        CalibrationSample(
            scope_ra_hours=ra, scope_dec_deg=dec, real_ra_hours=ra, real_dec_deg=dec, timestamp_utc=BASE_TIME,
        )
        for ra, dec in REAL_POSITIONS
    ]
    model = fit_calibration(samples, LOCATION)

    # Toleranz grosszuegig genug fuer Gleitkomma-/Rundungsrauschen aus den
    # astropy-Hin-und-Rueck-Transformationen (SVD selbst ist exakt, aber
    # radec<->altaz laeuft durch mehrere trigonometrische Schritte) - immer
    # noch weit unterhalb jeder praktisch relevanten Groessenordnung.
    assert model.rms_error_deg < 1e-4
    assert model.pole_error_alt_deg == pytest.approx(0.0, abs=1e-4)
    assert model.pole_error_az_deg == pytest.approx(0.0, abs=1e-4)
    assert model.ra_offset_hours == pytest.approx(0.0, abs=1e-4)


def test_fit_requires_at_least_three_samples():
    samples = [
        CalibrationSample(
            scope_ra_hours=ra, scope_dec_deg=dec, real_ra_hours=ra, real_dec_deg=dec, timestamp_utc=BASE_TIME,
        )
        for ra, dec in REAL_POSITIONS[:2]
    ]
    with pytest.raises(ValueError, match="Mindestens 3"):
        fit_calibration(samples, LOCATION)


# ---------------------------------------------------------------------------
# CalibrationModel.identity() - Annahme perfekter Poleinnordung, Startpunkt
# für den automatischen Kalibrier-Workflow (api/calibration.py: auto_run()),
# solange noch kein echtes Kalibriermodell existiert (siehe BACKLOG.md Phase 4).
# ---------------------------------------------------------------------------


def test_identity_model_has_no_tilt_and_zero_samples():
    model = CalibrationModel.identity(LOCATION)
    assert np.allclose(model.rotation_matrix, np.eye(3))
    assert model.n_samples == 0
    assert model.rms_error_deg == pytest.approx(0.0)
    assert model.pole_error_alt_deg == pytest.approx(0.0)
    assert model.pole_error_az_deg == pytest.approx(0.0)
    assert model.ra_offset_hours == pytest.approx(0.0)
    assert model.site_latitude_deg == pytest.approx(LOCATION.lat.deg)
    assert model.site_longitude_deg == pytest.approx(LOCATION.lon.deg)


def test_identity_model_treats_scope_and_real_coordinates_as_equal():
    # Kernaussage der Annahme "perfekte Poleinnordung": Teleskop-RA/DEC und
    # reale RA/DEC sind (bis auf Gleitkomma-Rauschen aus dem Alt/Az-Hin-und-
    # Rückweg) identisch - genau das, was der automatische Workflow braucht,
    # um die konfigurierten Alt/Az-Punkte beim allerersten Lauf (noch ohne
    # gemessene Kalibrierung) überhaupt in Teleskop-RA/DEC umrechnen zu können.
    model = CalibrationModel.identity(LOCATION)
    time = Time(BASE_TIME)
    for real_ra, real_dec in REAL_POSITIONS:
        scope_ra, scope_dec = model.real_to_scope(real_ra, real_dec, LOCATION, time)
        assert scope_ra == pytest.approx(real_ra, abs=1e-6)
        assert scope_dec == pytest.approx(real_dec, abs=1e-6)
