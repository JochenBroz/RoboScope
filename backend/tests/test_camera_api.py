"""Tests für die Kamera-API mit einer Fake-Kamera (keine echte Hardware nötig).

Deckt den vollen Zyklus ab: connect -> settings -> capture -> Liste ->
FITS-Download -> Vorschau -> disconnect.
"""

from __future__ import annotations

import numpy as np
import pytest
from astropy.io import fits
from fastapi.testclient import TestClient

from backend.app.api.camera import get_camera
from backend.app.api.mount import get_mount
from backend.app.main import app


class FakeAsiCamera:
    """Erfüllt dieselbe Schnittstelle wie AsiCamera, ohne Hardware/SDK."""

    def __init__(self, max_captures: int | None = None):
        self._connected = False
        self.gain = 250
        self.exposure_s = 2.0
        self._max_captures = max_captures
        self._capture_count = 0

    def connect(self) -> None:
        self._connected = True

    def disconnect(self) -> None:
        self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    def set_gain(self, gain: int) -> None:
        self.gain = gain

    def set_exposure(self, exposure_s: float) -> None:
        self.exposure_s = exposure_s

    def capture(self) -> np.ndarray:
        self._capture_count += 1
        if self._max_captures is not None and self._capture_count > self._max_captures:
            # Simuliert das Ende eines (Test-)Streams, damit der MJPEG-
            # Generator in Tests nicht endlos weiterläuft.
            raise RuntimeError("Testreihe beendet")
        rng = np.random.default_rng(42)
        return rng.integers(0, 65535, size=(64, 48), dtype=np.uint16)

    def capture_fits(self, path: str, header_extra: dict | None = None) -> str:
        data = self.capture()
        header = fits.Header()
        header["GAIN"] = self.gain
        header["EXPTIME"] = self.exposure_s
        header["DATE-OBS"] = "2026-08-06T20:00:00+00:00"
        if header_extra:
            for key, value in header_extra.items():
                header[key] = value
        fits.PrimaryHDU(data=data, header=header).writeto(path, overwrite=True)
        return path


@pytest.fixture
def fake_camera(tmp_path, monkeypatch):
    # Aufnahmen in ein Testverzeichnis umleiten, damit keine echten
    # data/captures/ Dateien angelegt werden.
    import backend.app.api.camera as camera_module

    monkeypatch.setattr(camera_module, "CAPTURES_DIR", tmp_path)

    fake = FakeAsiCamera()
    app.dependency_overrides[get_camera] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_camera, None)


@pytest.fixture
def client():
    return TestClient(app)


def test_status_disconnected_by_default(client, fake_camera):
    resp = client.get("/api/camera/status")
    assert resp.status_code == 200
    assert resp.json() == {"connected": False, "gain": 250, "exposure_s": 2.0}


def test_capture_without_connection_fails(client, fake_camera):
    resp = client.post("/api/camera/capture")
    assert resp.status_code == 409


def test_full_cycle(client, fake_camera):
    resp = client.post("/api/camera/connect")
    assert resp.status_code == 200
    assert resp.json()["connected"] is True

    resp = client.post("/api/camera/settings", json={"gain": 180, "exposure_s": 5.0})
    assert resp.status_code == 200
    assert resp.json() == {"connected": True, "gain": 180, "exposure_s": 5.0}

    resp = client.post("/api/camera/capture")
    assert resp.status_code == 200
    info = resp.json()
    assert info["gain"] == 180
    assert info["exposure_s"] == 5.0
    assert info["width"] == 48
    assert info["height"] == 64
    assert info["frame_type"] == "LIGHT"
    capture_id = info["id"]
    assert capture_id == info["id"] and not capture_id.endswith(("_dark", "_flat"))  # Light-Dateiname unverändert

    resp = client.get("/api/camera/captures")
    assert resp.status_code == 200
    assert any(c["id"] == capture_id for c in resp.json())

    resp = client.get(f"/api/camera/captures/{capture_id}/fits")
    assert resp.status_code == 200
    assert resp.headers["content-type"] in ("application/fits", "application/octet-stream")

    resp = client.get(f"/api/camera/captures/{capture_id}/preview")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"

    resp = client.post("/api/camera/disconnect")
    assert resp.status_code == 200
    assert resp.json()["connected"] is False


def test_unknown_capture_returns_404(client, fake_camera):
    resp = client.get("/api/camera/captures/does-not-exist/fits")
    assert resp.status_code == 404


def test_delete_capture(client, fake_camera):
    client.post("/api/camera/connect")
    capture_id = client.post("/api/camera/capture").json()["id"]

    resp = client.get("/api/camera/captures")
    assert any(c["id"] == capture_id for c in resp.json())

    resp = client.delete(f"/api/camera/captures/{capture_id}")
    assert resp.status_code == 200
    assert resp.json() == {"deleted": capture_id}

    resp = client.get("/api/camera/captures")
    assert not any(c["id"] == capture_id for c in resp.json())

    # Datei ist jetzt weg -> auch Preview/FITS-Download liefern sauber 404
    assert client.get(f"/api/camera/captures/{capture_id}/preview").status_code == 404


def test_delete_unknown_capture_returns_404(client, fake_camera):
    resp = client.delete("/api/camera/captures/does-not-exist")
    assert resp.status_code == 404


def test_solve_capture(client, fake_camera, monkeypatch):
    import backend.app.api.camera as camera_module
    from backend.app.platesolve.astap import SolveResult

    client.post("/api/camera/connect")
    capture_id = client.post("/api/camera/capture").json()["id"]

    monkeypatch.setattr(
        camera_module.astap,
        "solve",
        lambda *a, **kw: SolveResult(
            success=True, ra_hours=5.575, dec_deg=-5.39, rotation_deg=1.5, pixel_scale_arcsec=1.8, message="gelöst"
        ),
    )

    resp = client.post(f"/api/camera/captures/{capture_id}/solve")
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["ra_hours"] == pytest.approx(5.575)
    assert body["dec_deg"] == pytest.approx(-5.39)


def test_solve_capture_failure_is_reported_not_raised(client, fake_camera, monkeypatch):
    import backend.app.api.camera as camera_module
    from backend.app.platesolve.astap import SolveResult

    client.post("/api/camera/connect")
    capture_id = client.post("/api/camera/capture").json()["id"]

    monkeypatch.setattr(
        camera_module.astap,
        "solve",
        lambda *a, **kw: SolveResult(success=False, message="keine Lösung gefunden"),
    )

    resp = client.post(f"/api/camera/captures/{capture_id}/solve")
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert body["ra_hours"] is None


def test_solve_unknown_capture_returns_404(client, fake_camera):
    resp = client.post("/api/camera/captures/does-not-exist/solve")
    assert resp.status_code == 404


def test_capture_without_mount_connected_has_no_scope_position(client, fake_camera):
    # Kein dependency_override für get_mount -> reale (aber nie verbundene)
    # Exos2Mount-Singleton-Instanz, is_connected ist False. Aufnahme muss
    # trotzdem klappen, nur ohne Teleskop-Position im Header.
    client.post("/api/camera/connect")
    info = client.post("/api/camera/capture").json()
    assert info["scope_ra_hours"] is None
    assert info["scope_dec_deg"] is None


def test_capture_embeds_mount_position_when_connected(client, fake_camera):
    class FakeConnectedMount:
        is_connected = True

        def get_position(self):
            return 5.575, -5.39

    app.dependency_overrides[get_mount] = lambda: FakeConnectedMount()
    try:
        client.post("/api/camera/connect")
        info = client.post("/api/camera/capture").json()
        assert info["scope_ra_hours"] == pytest.approx(5.575)
        assert info["scope_dec_deg"] == pytest.approx(-5.39)

        # Auch in der Liste (aus dem FITS-Header neu gelesen) sichtbar.
        listed = next(c for c in client.get("/api/camera/captures").json() if c["id"] == info["id"])
        assert listed["scope_ra_hours"] == pytest.approx(5.575)
    finally:
        app.dependency_overrides.pop(get_mount, None)


def test_solved_coordinates_appear_in_capture_list(client, fake_camera):
    import backend.app.api.camera as camera_module

    client.post("/api/camera/connect")
    capture_id = client.post("/api/camera/capture").json()["id"]

    # Simuliert, was astap.solve() bei Erfolg ins Original-FITS schreibt
    # (siehe platesolve/astap.py, persist_wcs) - hier direkt nachgestellt,
    # ohne echtes ASTAP zu brauchen.
    path = camera_module._capture_path(capture_id)
    with fits.open(path, mode="update") as hdul:
        hdul[0].header["PLTSOLVD"] = "T"
        hdul[0].header["CRVAL1"] = 213.915  # entspricht 14.261h
        hdul[0].header["CRVAL2"] = 19.182
        hdul.flush()

    listed = next(c for c in client.get("/api/camera/captures").json() if c["id"] == capture_id)
    assert listed["solved_ra_hours"] == pytest.approx(213.915 / 15.0)
    assert listed["solved_dec_deg"] == pytest.approx(19.182)


def test_unsolved_capture_has_no_solved_coordinates(client, fake_camera):
    client.post("/api/camera/connect")
    capture_id = client.post("/api/camera/capture").json()["id"]
    listed = next(c for c in client.get("/api/camera/captures").json() if c["id"] == capture_id)
    assert listed["solved_ra_hours"] is None
    assert listed["solved_dec_deg"] is None


def test_capture_with_mount_connected_but_no_position_yet(client, fake_camera):
    class FakeConnectedMountNoFix:
        is_connected = True

        def get_position(self):
            return None, None  # z. B. direkt nach connect(), noch keine Meldung eingetroffen

    app.dependency_overrides[get_mount] = lambda: FakeConnectedMountNoFix()
    try:
        client.post("/api/camera/connect")
        info = client.post("/api/camera/capture").json()
        assert info["scope_ra_hours"] is None
        assert info["scope_dec_deg"] is None
    finally:
        app.dependency_overrides.pop(get_mount, None)


def test_live_view_without_connection_fails(client, fake_camera):
    resp = client.get("/api/camera/live")
    assert resp.status_code == 409


def test_live_view_streams_mjpeg_frames(client, monkeypatch, tmp_path):
    import backend.app.api.camera as camera_module

    monkeypatch.setattr(camera_module, "CAPTURES_DIR", tmp_path)
    fake = FakeAsiCamera(max_captures=3)
    fake.connect()
    app.dependency_overrides[get_camera] = lambda: fake
    try:
        resp = client.get("/api/camera/live")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "multipart/x-mixed-replace; boundary=frame"
        # Generator läuft bis FakeAsiCamera.capture() nach 3 Frames abbricht
        # (simuliert Stream-Ende) -> Response muss trotzdem sauber durchlaufen.
        body = resp.content
        assert body.count(b"--frame\r\n") == 3
        assert b"Content-Type: image/jpeg" in body
    finally:
        app.dependency_overrides.pop(get_camera, None)


# ---------------------------------------------------------------------------
# Frame-Typ (Light/Dark/Flat) und POST /capture-batch - siehe api/camera.py-
# Moduldoc: IMAGETYP-Header, Dateiname-Suffix nur bei Dark/Flat, keine
# Teleskop-Position bei Dark/Flat (verhindert versehentliche Kalibrierpunkte).
# ---------------------------------------------------------------------------


class _FakeConnectedMountWithPosition:
    """Wie in test_capture_embeds_mount_position_when_connected - hier
    wiederverwendet, um zu beweisen, dass Dark/Flat die Position AKTIV
    weglassen (nicht nur zufällig, weil keine Montierung verbunden wäre)."""

    is_connected = True

    def get_position(self):
        return 5.575, -5.39


def test_capture_batch_requires_camera_connected(client, fake_camera):
    resp = client.post("/api/camera/capture-batch", json={"frame_type": "DARK", "count": 3})
    assert resp.status_code == 409


def test_capture_batch_dark_creates_suffixed_files_without_scope_position(client, fake_camera):
    client.post("/api/camera/connect")
    app.dependency_overrides[get_mount] = lambda: _FakeConnectedMountWithPosition()
    try:
        resp = client.post("/api/camera/capture-batch", json={"frame_type": "DARK", "count": 3})
    finally:
        app.dependency_overrides.pop(get_mount, None)

    assert resp.status_code == 200
    infos = resp.json()
    assert len(infos) == 3
    ids = {info["id"] for info in infos}
    assert len(ids) == 3  # eindeutige IDs (unterschiedliche Zeitstempel)
    for info in infos:
        assert info["frame_type"] == "DARK"
        assert info["id"].endswith("_dark")
        # Trotz verbundener Montierung MIT bekannter Position: bewusst nicht
        # eingebettet (siehe api/camera.py: _do_capture()).
        assert info["scope_ra_hours"] is None
        assert info["scope_dec_deg"] is None

    listed = client.get("/api/camera/captures").json()
    assert {c["id"] for c in listed} == ids
    assert all(c["frame_type"] == "DARK" for c in listed)


def test_capture_batch_flat_creates_suffixed_files(client, fake_camera):
    client.post("/api/camera/connect")
    resp = client.post("/api/camera/capture-batch", json={"frame_type": "FLAT", "count": 2})
    assert resp.status_code == 200
    infos = resp.json()
    assert len(infos) == 2
    assert all(info["frame_type"] == "FLAT" and info["id"].endswith("_flat") for info in infos)


def test_capture_batch_defaults_to_single_light_frame(client, fake_camera):
    client.post("/api/camera/connect")
    resp = client.post("/api/camera/capture-batch")  # kein Body -> Default LIGHT, count=1
    assert resp.status_code == 200
    infos = resp.json()
    assert len(infos) == 1
    assert infos[0]["frame_type"] == "LIGHT"
    assert not infos[0]["id"].endswith(("_dark", "_flat"))


def test_capture_batch_rejects_invalid_frame_type(client, fake_camera):
    client.post("/api/camera/connect")
    resp = client.post("/api/camera/capture-batch", json={"frame_type": "BIAS", "count": 1})
    assert resp.status_code == 422


def test_capture_batch_rejects_out_of_range_count(client, fake_camera):
    client.post("/api/camera/connect")
    resp = client.post("/api/camera/capture-batch", json={"frame_type": "DARK", "count": 0})
    assert resp.status_code == 422
    resp2 = client.post("/api/camera/capture-batch", json={"frame_type": "DARK", "count": 101})
    assert resp2.status_code == 422


def test_legacy_capture_without_imagetyp_header_defaults_to_light(client, fake_camera):
    import backend.app.api.camera as camera_module

    client.post("/api/camera/connect")
    capture_id = client.post("/api/camera/capture").json()["id"]

    # Simuliert eine VOR dieser Erweiterung aufgenommene Datei (kein
    # IMAGETYP-Header) - direkt am FITS manipuliert statt über die API, denn
    # neue Aufnahmen bekommen den Header ja immer automatisch gesetzt.
    path = camera_module._capture_path(capture_id)
    with fits.open(path, mode="update") as hdul:
        del hdul[0].header["IMAGETYP"]
        hdul.flush()

    listed = next(c for c in client.get("/api/camera/captures").json() if c["id"] == capture_id)
    assert listed["frame_type"] == "LIGHT"
