"""Pytest-weite Fixtures.

Autouse: isoliert die Beobachtungs-Session (backend/app/session.py) für
JEDEN Test in ein temporäres Verzeichnis (session.json). Ohne das würde
current_session_id() - aufgerufen aus camera.py: _do_capture() UND
calibration.py: _usable_samples(), also bei praktisch jedem API-Test
implizit mit betroffen - das echte data/calibration/session.json von der
Festplatte lesen, sobald auf der echten Installation einmal eine Session
gestartet wurde; Tests würden dann je nach Zustand der echten Installation
unterschiedlich laufen. Nutzt denselben tmp_path wie ein Test selbst (falls
er zusätzlich CAPTURES_DIR/CALIBRATION_DIR umleitet, siehe z. B.
test_calibration_api.py: calibration_dir-Fixture) - tmp_path ist pro Test
eindeutig, beide Fixtures landen also im selben temporären Verzeichnisbaum,
genau wie session.json und model.json in der echten Installation beide
unter data/calibration/ liegen."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _isolate_session_state(tmp_path, monkeypatch):
    import backend.app.session as session_module

    monkeypatch.setattr(session_module, "CALIBRATION_DIR", tmp_path / "calibration")
