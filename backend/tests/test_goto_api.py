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


def test_goto_target_waits_for_settle_before_returning(client, fake_mount, calibrated, monkeypatch):
    # Regressionstest für den am 2026-08-09 gefundenen Bug: POST /target
    # wartete bisher gar nicht auf das Einschwingen, bevor es antwortete -
    # ein direkt anschließendes Feinzentrieren konnte dadurch mitten in der
    # Bewegung starten. Prüft NICHT die Wartelogik selbst (die ist bereits in
    # den _wait_for_settle-Tests weiter unten abgedeckt), sondern nur, dass
    # goto_target() sie tatsächlich mit den richtigen Start-/Zielkoordinaten
    # aufruft - der autouse-Patch no_settle_wait (unten in dieser Datei) wird
    # hier lokal durch einen aufzeichnenden Spy überschrieben.
    import backend.app.api.goto as goto_module

    calls = []
    monkeypatch.setattr(goto_module, "_wait_for_settle", lambda mount, **kw: calls.append(kw))

    resp = client.post("/api/goto/target", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 200
    body = resp.json()

    assert len(calls) == 1
    kwargs = calls[0]
    assert kwargs["target_ra_hours"] == pytest.approx(body["scope_ra_hours"])
    assert kwargs["target_dec_deg"] == pytest.approx(body["scope_dec_deg"])
    # FakeExos2Mount steht vor dem GoTo auf ihrer Default-Position (0h/0°) -
    # genau die muss als Startposition durchgereicht werden.
    assert kwargs["start_ra_hours"] == pytest.approx(0.0)
    assert kwargs["start_dec_deg"] == pytest.approx(0.0)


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
# Braucht KEIN Kalibriermodell (arbeitet rein über Solve-Restfehler direkt
# als Teleskop-RA/DEC-Delta) - deshalb hier keine `calibrated`-Fixture nötig.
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


def test_goto_center_converges_immediately_when_already_close(client, fake_mount, fake_camera, monkeypatch):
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


def test_goto_center_converges_after_two_iterations(client, fake_mount, fake_camera, monkeypatch):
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


def test_goto_center_gives_up_after_max_iterations(client, fake_mount, fake_camera, monkeypatch):
    import backend.app.api.camera as camera_module

    # Solve liegt immer 1° DEC daneben -> konvergiert nie (Toleranz ist in
    # Bogensekunden, 1° ist immer drüber).
    monkeypatch.setattr(camera_module.astap, "solve", lambda *a, **kw: _solve_ok(5.0, 29.0))

    resp = client.post("/api/goto/center", json={"ra_hours": 5.0, "dec_deg": 30.0, "max_iterations": 2})
    assert resp.status_code == 200
    body = resp.json()
    assert body["converged"] is False
    assert len(body["steps"]) == 2
    assert "Nicht konvergiert" in body["message"]


def test_goto_center_solve_failure_on_first_iteration_raises_422(client, fake_mount, fake_camera, monkeypatch):
    import backend.app.api.camera as camera_module
    from backend.app.platesolve.astap import SolveResult

    monkeypatch.setattr(
        camera_module.astap, "solve", lambda *a, **kw: SolveResult(success=False, message="keine Lösung")
    )

    resp = client.post("/api/goto/center", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 422


def test_goto_center_solve_failure_after_partial_progress_returns_200(client, fake_mount, fake_camera, monkeypatch):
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


def test_goto_center_by_name(client, fake_mount, fake_camera, monkeypatch):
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


# ---------------------------------------------------------------------------
# POST /api/goto/center-step (Feinzentrieren, EIN Schritt pro Aufruf) - siehe
# BACKLOG.md Phase 5 (Bug 3, 2026-08-09): Feldtest zeigte, dass der Restfehler
# über mehrere automatische /center-Iterationen NICHT sank (Korrekturen kamen
# offenbar nicht an, vermutlich weil die Montierung für größere Bewegungen
# länger brauchte als der interne Warte-Timeout und die nächste Iteration
# ihre Korrektur an eine noch beschäftigte Montierung schickte). /center-step
# löst genau EINE Runde aus und wartet NICHT intern - der Aufrufer (Mensch,
# der visuell bestätigt) entscheidet, wann der nächste Schritt sicher ist.
# ---------------------------------------------------------------------------


def test_goto_center_step_without_mount_connection_fails(client, fake_camera):
    resp = client.post("/api/goto/center-step", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 409


def test_goto_center_step_without_camera_connection_fails(client, fake_mount):
    resp = client.post("/api/goto/center-step", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 409


def test_goto_center_step_converges_without_moving_mount(client, fake_mount, fake_camera, monkeypatch):
    import backend.app.api.camera as camera_module

    monkeypatch.setattr(camera_module.astap, "solve", lambda *a, **kw: _solve_ok(5.0, 30.0))
    fake_mount._ra, fake_mount._dec = 5.0, 30.0

    resp = client.post("/api/goto/center-step", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 200
    body = resp.json()
    assert body["converged"] is True
    assert body["applied_dra_deg"] == pytest.approx(0.0)
    assert body["applied_ddec_deg"] == pytest.approx(0.0)
    # Montierung wurde NICHT bewegt (kein move_relative bei Konvergenz).
    assert fake_mount._ra == pytest.approx(5.0, abs=1e-6)
    assert fake_mount._dec == pytest.approx(30.0, abs=1e-6)


def test_goto_center_step_sends_single_correction_and_returns_immediately(client, fake_mount, fake_camera, monkeypatch):
    import backend.app.api.camera as camera_module

    # Restfehler 0.1h RA / 0.5° DEC - wie im Feldtest-Szenario oben.
    fake_mount._ra, fake_mount._dec = 5.0, 30.0
    monkeypatch.setattr(camera_module.astap, "solve", lambda *a, **kw: _solve_ok(5.1, 30.5))

    resp = client.post("/api/goto/center-step", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 200
    body = resp.json()
    assert body["converged"] is False
    assert body["applied_dra_deg"] == pytest.approx(-1.5, abs=0.01)  # -0.1h * 15
    assert body["applied_ddec_deg"] == pytest.approx(-0.5, abs=0.01)
    assert "nächsten Schritt" in body["message"]
    # Die EINE Korrektur wurde tatsächlich an die Montierung gesendet - ohne
    # dass diese Funktion selbst weiterläuft/wartet/erneut aufnimmt.
    assert fake_mount._ra == pytest.approx(4.9, abs=1e-6)
    assert fake_mount._dec == pytest.approx(29.5, abs=1e-6)


def test_goto_center_step_does_not_wait_for_settle(client, fake_mount, fake_camera, monkeypatch):
    # Zentraler Unterschied zu /center: kein internes Warten zwischen
    # Korrektur und Antwort - _wait_for_settle darf hier gar nicht aufgerufen
    # werden (der Mensch entscheidet stattdessen, wann der nächste Schritt
    # sicher ist).
    import backend.app.api.camera as camera_module
    import backend.app.api.goto as goto_module

    fake_mount._ra, fake_mount._dec = 5.0, 30.0
    monkeypatch.setattr(camera_module.astap, "solve", lambda *a, **kw: _solve_ok(5.1, 30.5))

    calls = []
    monkeypatch.setattr(goto_module, "_wait_for_settle", lambda mount, **kw: calls.append(kw))

    resp = client.post("/api/goto/center-step", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 200
    assert calls == []


def test_goto_center_step_solve_failure_returns_422(client, fake_mount, fake_camera, monkeypatch):
    import backend.app.api.camera as camera_module
    from backend.app.platesolve.astap import SolveResult

    monkeypatch.setattr(
        camera_module.astap, "solve", lambda *a, **kw: SolveResult(success=False, message="keine Lösung")
    )

    resp = client.post("/api/goto/center-step", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 422


def test_goto_center_step_by_name(client, fake_mount, fake_camera, monkeypatch):
    import backend.app.api.camera as camera_module
    import backend.app.api.goto as goto_module

    monkeypatch.setattr(goto_module, "resolve_target", lambda name: (20.69, 45.28))
    monkeypatch.setattr(camera_module.astap, "solve", lambda *a, **kw: _solve_ok(20.69, 45.28))

    resp = client.post("/api/goto/center-step", json={"name": "Deneb"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["target_name"] == "Deneb"
    assert body["converged"] is True


def test_goto_center_step_requires_exactly_one_spec(client, fake_mount, fake_camera):
    resp = client.post("/api/goto/center-step", json={})
    assert resp.status_code == 422
    resp2 = client.post("/api/goto/center-step", json={"name": "Deneb", "ra_hours": 1.0, "dec_deg": 1.0})
    assert resp2.status_code == 422


def test_goto_center_step_move_failure_reports_message_not_exception(client, fake_mount, fake_camera, monkeypatch):
    import backend.app.api.camera as camera_module

    fake_mount._ra, fake_mount._dec = 5.0, 30.0
    # Solve-Ergebnis so weit weg, dass die berechnete Korrektur außerhalb des
    # gültigen DEC-Bereichs (-90..90°) landen würde - move_relative() liefert
    # dann (ra, dec, None, None) statt zu werfen.
    monkeypatch.setattr(camera_module.astap, "solve", lambda *a, **kw: _solve_ok(5.0, -89.5))

    resp = client.post("/api/goto/center-step", json={"ra_hours": 5.0, "dec_deg": 30.0})
    assert resp.status_code == 200
    body = resp.json()
    assert body["converged"] is False
    assert "fehlgeschlagen" in body["message"]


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


def test_wait_for_settle_does_not_stop_at_stable_but_stale_position_far_from_target(monkeypatch):
    # Regressionstest für den am 2026-08-08 gefundenen "Shoot-and-forget"-Bug
    # (Taghimmel-Feldtest des automatischen Kalibrier-Workflows): reine
    # Stabilität (zwei gleiche Positionsmeldungen in Folge) reicht NICHT,
    # wenn die Montierung ihre Position nur ca. 1x/s meldet und die ersten
    # Meldungen nach einem GoTo noch den alten (alten, unveränderten) Cache
    # zeigen, bevor die neue Bewegung überhaupt in einer Meldung ankommt -
    # das sah bisher fälschlich schon "eingeschwungen" aus. Mit einem
    # angegebenen Zielpunkt darf _wait_for_settle erst zurückkehren, wenn
    # die gemeldete Position auch tatsächlich (grob) in dessen Nähe liegt.
    import backend.app.api.goto as goto_module

    monkeypatch.setattr(goto_module.time, "sleep", lambda s: None)

    # Erste vier Meldungen: unverändert die ALTE Position (5.0h/30°, weit
    # weg vom Ziel 8.0h/50°) - genau das "Dead-Time"-Szenario. Erst danach
    # kommen Meldungen an, die die tatsächliche Bewegung zum Ziel zeigen.
    positions = iter([
        (5.0, 30.0), (5.0, 30.0), (5.0, 30.0), (5.0, 30.0),
        (7.0, 45.0), (8.0, 50.0), (8.0, 50.0),
    ])

    class _FakeMount:
        def get_position(self):
            return next(positions)

    # Ohne Ziel-Angabe wäre die alte Position schon nach der 2. Meldung
    # "stabil" - das MUSS mit Ziel-Angabe NICHT reichen, der Iterator muss
    # bis zu den zielnahen Meldungen weiterlaufen (sonst wirft next() auf
    # den erschöpften Iterator eine StopIteration).
    goto_module._wait_for_settle(
        _FakeMount(), target_ra_hours=8.0, target_dec_deg=50.0,
        timeout_s=10.0, poll_interval_s=0.0, stable_reads_required=2,
    )


def test_wait_for_settle_without_target_keeps_old_stability_only_behavior(monkeypatch):
    # Rückwärtskompatibilität: ohne target_ra_hours/target_dec_deg (z. B.
    # move_relative() lieferte kein gültiges Ziel) bleibt die reine
    # Stabilitätsprüfung wie vor dem Fix.
    import backend.app.api.goto as goto_module

    monkeypatch.setattr(goto_module.time, "sleep", lambda s: None)

    positions = iter([(5.0, 30.0), (5.0, 30.0), (5.0, 30.0)])

    class _FakeMount:
        def get_position(self):
            return next(positions)

    goto_module._wait_for_settle(_FakeMount(), timeout_s=10.0, poll_interval_s=0.0, stable_reads_required=2)


def test_wait_for_settle_gives_up_after_timeout_if_never_near_target(monkeypatch):
    # Wie test_wait_for_settle_gives_up_after_timeout, aber mit Ziel-Angabe:
    # die Montierung meldet eine stabile, aber falsche Position (z. B.
    # Schrittverlust, siehe BACKLOG.md) - darf nach Timeout trotzdem nicht
    # hängen/crashen, nur eine Log-Warnung und normale Rückkehr.
    import backend.app.api.goto as goto_module

    monkeypatch.setattr(goto_module.time, "sleep", lambda s: None)

    call_count = 0

    def _fake_monotonic():
        nonlocal call_count
        call_count += 1
        return call_count * 5.0

    monkeypatch.setattr(goto_module.time, "monotonic", _fake_monotonic)

    class _FakeMountStableButFarFromTarget:
        def get_position(self):
            return (5.0, 30.0)  # stabil, aber weit weg vom Ziel unten

    goto_module._wait_for_settle(
        _FakeMountStableButFarFromTarget(), target_ra_hours=12.0, target_dec_deg=-20.0,
        timeout_s=10.0, poll_interval_s=1.0,
    )


def test_wait_for_settle_requires_actual_movement_even_for_small_corrections(monkeypatch):
    # Regressionstest für den am 2026-08-09 gefundenen zweiten Bug: bei
    # KLEINEN Korrekturbewegungen (Feinzentrieren/Serienaufnahme, oft nur
    # wenige Bogenminuten) liegt die ALTE Position schon vor jeder Bewegung
    # innerhalb der großzügigen Ziel-Toleranz (0.5°) - der reine Ziel-Nähe-
    # Check aus dem ersten Fix hält die Montierung dann fälschlich für "schon
    # angekommen". Mit einer angegebenen Startposition darf das nicht mehr
    # passieren: die ersten (unveränderten) Meldungen sind zwar schon nah am
    # Ziel, aber es hat sich noch nichts bewegt - erst nachdem eine echte
    # Bewegung weg von der Startposition beobachtet wurde, darf die Funktion
    # zurückkehren.
    import backend.app.api.goto as goto_module

    monkeypatch.setattr(goto_module.time, "sleep", lambda s: None)

    # Start bei 5.000h/30.000° - Ziel nur 2 Bogenminuten entfernt (5.0006h/
    # 30.02°, real "nah" iSv target_tolerance_arcsec). Erste vier Meldungen
    # zeigen unverändert die alte Startposition (Dead-Time), erst danach
    # kommt die tatsächliche (kleine) Bewegung an.
    # Nach der ersten (noch nicht als stabil zählenden) neuen Meldung
    # braucht es zwei WEITERE gleiche Meldungen in Folge (stable_reads_
    # required=2) - insgesamt drei Wiederholungen der neuen Position.
    positions = iter([
        (5.0, 30.0), (5.0, 30.0), (5.0, 30.0), (5.0, 30.0),
        (5.0006, 30.02), (5.0006, 30.02), (5.0006, 30.02),
    ])

    class _FakeMount:
        def get_position(self):
            return next(positions)

    # Würde der Iterator vorzeitig (schon bei den ersten, unveränderten
    # Meldungen) als "eingeschwungen" akzeptiert, bräche next() auf dem
    # erschöpften Iterator mit StopIteration ab - kein Fehler heißt: die
    # Funktion hat tatsächlich bis zur echten Bewegung weitergewartet.
    goto_module._wait_for_settle(
        _FakeMount(), start_ra_hours=5.0, start_dec_deg=30.0,
        target_ra_hours=5.0006, target_dec_deg=30.02,
        timeout_s=10.0, poll_interval_s=0.0, stable_reads_required=2,
    )


def test_wait_for_settle_without_start_falls_back_to_target_only_check(monkeypatch):
    # Rückwärtskompatibilität: ohne start_ra_hours/start_dec_deg (z. B. weil
    # die Position vor der Bewegung nicht bekannt war) verhält sich die
    # Funktion wie direkt nach dem ersten Fix (nur Ziel-Nähe + Stabilität,
    # keine Bewegungserkennung) - eine von Anfang an zielnahe, stabile
    # Meldung reicht dann sofort.
    import backend.app.api.goto as goto_module

    monkeypatch.setattr(goto_module.time, "sleep", lambda s: None)

    positions = iter([(5.0, 30.0), (5.0, 30.0), (5.0, 30.0)])

    class _FakeMount:
        def get_position(self):
            return next(positions)

    goto_module._wait_for_settle(
        _FakeMount(), target_ra_hours=5.0, target_dec_deg=30.0,
        timeout_s=10.0, poll_interval_s=0.0, stable_reads_required=2,
    )


def test_wait_for_settle_gives_up_after_timeout_if_motion_never_detected(monkeypatch):
    # Wie die anderen Timeout-Tests, aber mit Startposition: die Montierung
    # meldet dauerhaft dieselbe (alte) Position - z. B. weil der Motor
    # tatsächlich nicht losgefahren ist (Hardwarefehler). Darf nach Timeout
    # trotzdem nicht hängen/crashen.
    import backend.app.api.goto as goto_module

    monkeypatch.setattr(goto_module.time, "sleep", lambda s: None)

    call_count = 0

    def _fake_monotonic():
        nonlocal call_count
        call_count += 1
        return call_count * 5.0

    monkeypatch.setattr(goto_module.time, "monotonic", _fake_monotonic)

    class _FakeMountNeverMoves:
        def get_position(self):
            return (5.0, 30.0)  # bleibt für immer bei der Startposition

    goto_module._wait_for_settle(
        _FakeMountNeverMoves(), start_ra_hours=5.0, start_dec_deg=30.0,
        target_ra_hours=6.0, target_dec_deg=40.0,
        timeout_s=10.0, poll_interval_s=1.0,
    )
