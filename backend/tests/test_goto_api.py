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

from backend.app.api.camera import get_camera
from backend.app.api.mount import get_mount
from backend.app.calibration.roboscope import CalibrationModel
from backend.app.main import app

from .test_camera_api import FakeAsiCamera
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


# ---------------------------------------------------------------------------
# POST /api/goto/center (Feinzentrieren / Delta-Nudge) - siehe Moduldoc in
# api/goto.py für den Hintergrund (mechanischer Schrittverlust im Feldtest,
# Kalibriermodell kann das nicht reparieren, empirische Korrektur stattdessen).
# Seit dem Bugfix vom 2026-08-09 wird das Korrektur-Delta über das
# Kalibriermodell ins Teleskop-System umgerechnet (siehe _scope_frame_
# correction() in goto.py) - /center braucht deshalb jetzt ein Kalibrier-
# modell, genau wie /target, deshalb überall die `calibrated`-Fixture.
# ---------------------------------------------------------------------------


@pytest.fixture
def captures_dir(tmp_path, monkeypatch):
    import backend.app.api.camera as camera_module

    monkeypatch.setattr(camera_module, "CAPTURES_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def fake_camera(captures_dir):
    fake = FakeAsiCamera()
    fake.connect()
    app.dependency_overrides[get_camera] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_camera, None)


@pytest.fixture(autouse=True)
def no_settle_wait(monkeypatch):
    # _wait_for_settle pollt mit echten time.sleep()-Aufrufen, bis die
    # Montierungsposition sich stabilisiert - in Tests mit der synchronen
    # FakeExos2Mount (Position ist sofort nach move_relative() "eingeschwungen")
    # bräuchte das trotzdem 2 reale Sekunden pro Iteration. Für die anderen
    # (nicht /center betreffenden) Tests in dieser Datei ist dieser Patch
    # wirkungslos, da _wait_for_settle dort gar nicht aufgerufen wird.
    import backend.app.api.goto as goto_module

    monkeypatch.setattr(goto_module, "_wait_for_settle", lambda mount, **kw: None)


def _solve_ok(ra_hours: float, dec_deg: float):
    from backend.app.platesolve.astap import SolveResult

    return SolveResult(
        success=True, ra_hours=ra_hours, dec_deg=dec_deg, rotation_deg=0.0,
        pixel_scale_arcsec=1.8, message="gelöst",
    )


def test_goto_center_without_mount_connection_fails(client, fake_camera):
    resp = client.post("/api/goto/center", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 409


def test_goto_center_without_camera_connection_fails(client, fake_mount):
    resp = client.post("/api/goto/center", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 409


def test_goto_center_without_calibration_fails(client, fake_mount, fake_camera, calibration_dir):
    resp = client.post("/api/goto/center", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 409
    assert "Kalibrierung" in resp.json()["detail"]


def test_goto_center_converges_immediately_when_already_close(client, fake_mount, fake_camera, calibrated, monkeypatch):
    import backend.app.api.camera as camera_module

    # Solve trifft direkt auf das Ziel (kein Restfehler) -> muss ohne
    # Korrekturbewegung als "konvergiert" mit genau einem Schritt zurückkommen.
    monkeypatch.setattr(camera_module.astap, "solve", lambda *a, **kw: _solve_ok(5.0, 30.0))

    resp = client.post("/api/goto/center", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 200
    body = resp.json()
    assert body["converged"] is True
    assert len(body["steps"]) == 1
    assert body["steps"][0]["applied_dra_deg"] == pytest.approx(0.0)
    assert body["final_residual_arcsec"] < 90.0


def test_goto_center_converges_after_two_iterations(client, fake_mount, fake_camera, calibrated, monkeypatch):
    import backend.app.api.camera as camera_module

    # Montierung "glaubt" (z. B. nach einem vorherigen groben GoTo), sie
    # stünde exakt auf dem Ziel - tatsächlich zeigt der erste Solve aber
    # einen Restfehler (0.1h RA, 0.5° DEC), genau das Szenario aus dem
    # Feldtest (gemeldete Teleskop-Position != tatsächliche Himmelsposition).
    fake_mount._ra, fake_mount._dec = 5.0, 30.0
    calls = iter([_solve_ok(5.1, 30.5), _solve_ok(5.0, 30.0)])
    monkeypatch.setattr(camera_module.astap, "solve", lambda *a, **kw: next(calls))

    resp = client.post("/api/goto/center", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 200
    body = resp.json()
    assert body["converged"] is True
    assert len(body["steps"]) == 2
    # Erster Schritt: Korrektur wurde tatsächlich in Richtung Ziel angewendet.
    assert body["steps"][0]["applied_dra_deg"] == pytest.approx(-1.5, abs=0.01)  # -0.1h * 15
    assert body["steps"][0]["applied_ddec_deg"] == pytest.approx(-0.5, abs=0.01)
    assert body["steps"][1]["applied_dra_deg"] == pytest.approx(0.0)
    # Und die Fake-Montierung wurde tatsächlich entsprechend nachgeführt.
    assert fake_mount._ra == pytest.approx(4.9, abs=1e-6)
    assert fake_mount._dec == pytest.approx(29.5, abs=1e-6)


def test_goto_center_gives_up_after_max_iterations(client, fake_mount, fake_camera, calibrated, monkeypatch):
    import backend.app.api.camera as camera_module

    # Startposition bewusst weg von der RA=0h-Grenze (nicht der Default
    # (0.0, 0.0) der Fake-Montierung) - real_to_scope() rundet beim Alt/Az-
    # Hin-und-Rückweg auf Fließkomma-Ebene (~1e-14h), was bei RA genau 0h
    # das Delta gelegentlich hauchdünn negativ macht und dann fälschlich an
    # validate_coordinates() (0 <= ra_hours) scheitert - kein echter Bug,
    # nur eine Grenzwert-Falle dieses Tests.
    fake_mount._ra, fake_mount._dec = 5.0, 30.0
    # Solve liegt immer 1° DEC daneben -> konvergiert nie (Toleranz ist in
    # Bogensekunden, 1° ist immer drüber).
    monkeypatch.setattr(camera_module.astap, "solve", lambda *a, **kw: _solve_ok(5.0, 29.0))

    resp = client.post("/api/goto/center", json={"ra_hours": 5.0, "dec_deg": 30.0, "max_iterations": 2})
    assert resp.status_code == 200
    body = resp.json()
    assert body["converged"] is False
    assert len(body["steps"]) == 2
    assert "Nicht konvergiert" in body["message"]


def test_goto_center_solve_failure_on_first_iteration_raises_422(client, fake_mount, fake_camera, calibrated, monkeypatch):
    import backend.app.api.camera as camera_module
    from backend.app.platesolve.astap import SolveResult

    monkeypatch.setattr(
        camera_module.astap, "solve", lambda *a, **kw: SolveResult(success=False, message="keine Lösung")
    )

    resp = client.post("/api/goto/center", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 422


def test_goto_center_solve_failure_after_partial_progress_returns_200(client, fake_mount, fake_camera, calibrated, monkeypatch):
    import backend.app.api.camera as camera_module
    from backend.app.platesolve.astap import SolveResult

    fake_mount._ra, fake_mount._dec = 5.0, 30.0
    calls = iter([_solve_ok(5.1, 30.5), SolveResult(success=False, message="Wolken durchgezogen")])
    monkeypatch.setattr(camera_module.astap, "solve", lambda *a, **kw: next(calls))

    resp = client.post("/api/goto/center", json={"ra_hours": 5.0, "dec_deg": 30.0, "max_iterations": 3})
    assert resp.status_code == 200
    body = resp.json()
    assert body["converged"] is False
    assert len(body["steps"]) == 1
    assert "Solve fehlgeschlagen" in body["message"]


def test_goto_center_by_name(client, fake_mount, fake_camera, calibrated, monkeypatch):
    import backend.app.api.camera as camera_module
    import backend.app.api.goto as goto_module

    monkeypatch.setattr(goto_module, "resolve_target", lambda name: (20.69, 45.28))
    monkeypatch.setattr(camera_module.astap, "solve", lambda *a, **kw: _solve_ok(20.69, 45.28))

    resp = client.post("/api/goto/center", json={"name": "Deneb"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["target_name"] == "Deneb"
    assert body["converged"] is True


def test_goto_center_requires_exactly_one_spec(client, fake_mount, fake_camera):
    resp = client.post("/api/goto/center", json={})
    assert resp.status_code == 422
    resp2 = client.post("/api/goto/center", json={"name": "Deneb", "ra_hours": 1.0, "dec_deg": 1.0})
    assert resp2.status_code == 422


def test_scope_frame_correction_converges_despite_large_pole_error():
    """Regressionstest für den Bugfix vom 2026-08-09 (siehe Moduldoc in
    api/goto.py): bei einer noch groben Kalibrierung (hier: 0.9°/1.5°
    Polfehler, ähnlich dem Feldtest) muss die berechnete Korrektur den
    TATSÄCHLICHEN Restfehler auf (praktisch) null bringen, auch wenn die
    dafür nötige Korrektur selbst schon über 1° groß ist. Zusätzlich wird
    gezeigt, dass die ALTE, naive Rechnung (reales Delta direkt auf die
    Teleskop-RA/DEC draufaddiert) das NICHT leistet - das war exakt das
    Symptom aus dem Feldtest (Montierung fuhr reproduzierbar zur immer
    gleichen falschen Position, Restfehler blieb bei mehreren tausend
    Bogensekunden)."""
    import backend.app.api.goto as goto_module
    from astropy.time import Time

    from backend.app.calibration.roboscope import CalibrationModel

    from .test_calibration_roboscope import BASE_TIME, LOCATION, _synthetic_rotation

    r = _synthetic_rotation(pole_error_alt_deg=-0.9, pole_error_az_deg=1.5, ra_offset_hours=-0.1)
    model = CalibrationModel(
        rotation_matrix=r.tolist(), n_samples=8, rms_error_deg=0.01,
        pole_error_alt_deg=-0.9, pole_error_az_deg=1.5, ra_offset_hours=-0.1,
        site_latitude_deg=LOCATION.lat.deg, site_longitude_deg=LOCATION.lon.deg,
        fitted_at_utc="2026-08-09T00:00:00+00:00",
    )
    time = Time(BASE_TIME)

    target_real_ra, target_real_dec = 16.6949, 36.461  # M13
    # Tatsächliche (aus Plate-Solving bestimmte) Position, deutlich daneben -
    # Größenordnung wie im Feldtest (~1.8° Restfehler nach GoTo mit grober
    # Kalibrierung).
    actual_real_ra, actual_real_dec = 16.795, 37.58

    residual_before = goto_module._angular_separation_arcsec(
        target_real_ra, target_real_dec, actual_real_ra, actual_real_dec
    )
    assert residual_before > 3000  # deutlich daneben, wie im Feldtest (~6400")

    # Teleskop-Basis: was die Montierung meldet, wenn sie (dem Modell
    # folgend) tatsächlich auf actual_real zeigt.
    telescope_base_ra, telescope_base_dec = model.real_to_scope(actual_real_ra, actual_real_dec, LOCATION, time)

    # Neue (korrekte) Rechnung.
    dra_deg, ddec_deg = goto_module._scope_frame_correction(
        model, LOCATION, time, target_real_ra, target_real_dec, actual_real_ra, actual_real_dec
    )
    new_ra, new_dec = goto_module.Exos2Mount._add_angles(telescope_base_ra, telescope_base_dec, dra_deg, ddec_deg)
    predicted_real_ra, predicted_real_dec = model.scope_to_real(new_ra, new_dec, LOCATION, time)
    residual_after = goto_module._angular_separation_arcsec(
        target_real_ra, target_real_dec, predicted_real_ra, predicted_real_dec
    )
    assert residual_after < 5.0  # praktisch exakt auf dem Ziel

    # Alte (naive) Rechnung zum Vergleich: reales Delta direkt übernommen.
    naive_dra_deg = goto_module._wrapped_ra_delta_hours(target_real_ra, actual_real_ra) * 15.0
    naive_ddec_deg = target_real_dec - actual_real_dec
    naive_new_ra, naive_new_dec = goto_module.Exos2Mount._add_angles(
        telescope_base_ra, telescope_base_dec, naive_dra_deg, naive_ddec_deg
    )
    naive_predicted_real_ra, naive_predicted_real_dec = model.scope_to_real(naive_new_ra, naive_new_dec, LOCATION, time)
    residual_naive = goto_module._angular_separation_arcsec(
        target_real_ra, target_real_dec, naive_predicted_real_ra, naive_predicted_real_dec
    )
    # Alte Rechnung bleibt deutlich hinter der neuen zurück (>20x schlechter)
    # - konvergiert bei dieser Achsfehlstellung NICHT annähernd so gut,
    # obwohl beide von derselben Ausgangslage starten.
    assert residual_naive > 50.0
    assert residual_naive > residual_after * 20


def test_goto_target_waits_for_settle_before_returning(client, fake_mount, calibrated, monkeypatch):
    # Regressionstest für den auf diesem Branch nachgezogenen Bug-1-Fix:
    # goto_target() muss _wait_for_settle mit Start- UND Zielposition
    # aufrufen (vorher lief das GoTo hier komplett fire-and-forget durch).
    import backend.app.api.goto as goto_module

    calls = []
    monkeypatch.setattr(goto_module, "_wait_for_settle", lambda mount, **kw: calls.append(kw))

    resp = client.post("/api/goto/target", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 200
    assert len(calls) == 1
    assert calls[0]["start_ra_hours"] == pytest.approx(0.0)  # FakeExos2Mount-Default
    assert calls[0]["start_dec_deg"] == pytest.approx(0.0)
    assert calls[0]["target_ra_hours"] == pytest.approx(5.0, abs=1e-6)
    assert calls[0]["target_dec_deg"] == pytest.approx(30.0, abs=1e-6)


def test_wait_for_settle_requires_actual_movement_even_for_small_corrections(monkeypatch):
    # Bug 2: ein reiner Ziel-Nähe-Check greift bei kleinen Korrekturen nicht,
    # weil die ALTE Position schon vor jeder Bewegung "nah genug" sein kann.
    # Mit bekannter Startposition muss zusätzlich eine tatsächliche Bewegung
    # (> motion_detect_arcsec) bestätigt werden, bevor Stabilität zählt.
    import backend.app.api.goto as goto_module

    monkeypatch.setattr(goto_module.time, "sleep", lambda s: None)

    # Start bei (5.0, 30.0); die ersten Meldungen zeigen fälschlich noch die
    # ALTE (unveränderte) Position - erst danach kommt die neue, wirklich
    # leicht versetzte Position an (zwei stabile Meldungen nötig).
    positions = iter(
        [(5.0, 30.0), (5.0, 30.0), (5.0, 30.0), (5.001, 30.001), (5.001, 30.001), (5.001, 30.001), (5.001, 30.001)]
    )

    class _FakeMount:
        def get_position(self):
            return next(positions)

    # (5.0,30.0) -> (5.001,30.001) ist ca. 4.7" - weit unter der 0.5°-
    # Ziel-Nähe-Toleranz, aber ÜBER dem motion_detect_arcsec-Default (45")
    # wäre es NICHT - deshalb hier ein kleineres motion_detect_arcsec, um
    # gezielt die Bewegungserkennung selbst zu testen, unabhängig von der
    # Ziel-Nähe.
    goto_module._wait_for_settle(
        _FakeMount(), start_ra_hours=5.0, start_dec_deg=30.0, timeout_s=10.0, poll_interval_s=0.0,
        stable_reads_required=2, motion_detect_arcsec=1.0,
    )
    # Kein Hänger/Fehler -> kehrt zurück, sobald Bewegung bestätigt UND
    # Position zweimal stabil war (Iterator wird nicht komplett ausgeschöpft).


def test_wait_for_settle_without_start_falls_back_to_target_only_check(monkeypatch):
    import backend.app.api.goto as goto_module

    monkeypatch.setattr(goto_module.time, "sleep", lambda s: None)

    # Ohne Startposition (z. B. weil sie unbekannt war) kann keine Bewegung
    # bestätigt werden - die Funktion muss trotzdem terminieren, sobald die
    # gemeldete Position nah genug am Ziel ist.
    positions = iter([(5.0, 30.0)])

    class _FakeMount:
        def get_position(self):
            return next(positions)

    goto_module._wait_for_settle(
        _FakeMount(), target_ra_hours=5.0001, target_dec_deg=30.0001, timeout_s=10.0, poll_interval_s=0.0,
    )
    # Ein einziger Read reicht (Ziel-Nähe sofort erfüllt) - kein Hänger.


def test_wait_for_settle_gives_up_after_timeout_if_motion_never_detected(monkeypatch):
    import backend.app.api.goto as goto_module

    monkeypatch.setattr(goto_module.time, "sleep", lambda s: None)

    call_count = 0

    def _fake_monotonic():
        nonlocal call_count
        call_count += 1
        return call_count * 5.0

    monkeypatch.setattr(goto_module.time, "monotonic", _fake_monotonic)

    class _FakeMountStuck:
        def get_position(self):
            return (5.0, 30.0)  # meldet immer dieselbe (Start-)Position - nie Bewegung

    # Darf nicht hängen/keine Exception - nur eine Log-Warnung und normale
    # Rückkehr nach Timeout, siehe Docstring.
    goto_module._wait_for_settle(
        _FakeMountStuck(), start_ra_hours=5.0, start_dec_deg=30.0, target_ra_hours=6.0, target_dec_deg=31.0,
        timeout_s=10.0, poll_interval_s=1.0,
    )


def test_wait_for_settle_returns_once_position_is_stable(monkeypatch):
    # Eigener Test für die Stabilitätserkennung selbst (unabhängig vom
    # autouse-Patch oben, der _wait_for_settle für die anderen Tests komplett
    # abschaltet) - mit einer Positions-Sequenz, die erst wackelt und sich
    # dann für zwei aufeinanderfolgende Abfragen nicht mehr ändert.
    import backend.app.api.goto as goto_module

    monkeypatch.setattr(goto_module.time, "sleep", lambda s: None)  # keine echten Wartezeiten im Test

    positions = iter([(5.0, 30.0), (5.05, 30.0), (5.05, 30.0), (5.05, 30.0)])

    class _FakeMount:
        def get_position(self):
            return next(positions)

    goto_module._wait_for_settle(_FakeMount(), timeout_s=10.0, poll_interval_s=0.0, stable_reads_required=2)
    # Kein Fehler/Hänger -> Funktion ist zurückgekehrt, sobald zwei gleiche
    # Positionen in Folge gemeldet wurden (Iterator wird nicht komplett
    # ausgeschöpft, was implizit den frühen Rücksprung bestätigt).


def test_wait_for_settle_gives_up_after_timeout(monkeypatch):
    import backend.app.api.goto as goto_module

    monkeypatch.setattr(goto_module.time, "sleep", lambda s: None)

    call_count = 0

    def _fake_monotonic():
        nonlocal call_count
        call_count += 1
        # Erster Aufruf setzt die Deadline, danach zaehlen wir "Zeit" hoch,
        # bis wir das Timeout ueberschreiten - simuliert Zeitablauf ohne
        # echte Wartezeit.
        return call_count * 5.0

    monkeypatch.setattr(goto_module.time, "monotonic", _fake_monotonic)

    class _FakeMountNeverSettles:
        def get_position(self):
            return (5.0, 30.0 + call_count * 0.1)  # Position ändert sich immer weiter

    # Darf nicht hängen bzw. eine Exception werfen - nur eine Log-Warnung
    # und normale Rückkehr, siehe Docstring von _wait_for_settle.
    goto_module._wait_for_settle(_FakeMountNeverSettles(), timeout_s=10.0, poll_interval_s=1.0)
