"""Regressionstest: resolve_port() hat auf einem echten Mac
/dev/cu.debug-console (Kernel-Debug-Port, keine Montierung) gewählt statt
/dev/cu.usbserial-AQ00C6CN (dem tatsächlichen USB-Adapter der EXOS II).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.app.drivers import mount_exos2


def _port(device: str, description: str = "") -> SimpleNamespace:
    return SimpleNamespace(device=device, description=description)


def test_prefers_usbserial_over_debug_console_and_bluetooth(monkeypatch):
    # Exakte Situation aus dem Bugreport.
    ports = [
        _port("/dev/cu.debug-console", "n/a"),
        _port("/dev/cu.Bluetooth-Incoming-Port", "n/a"),
        _port("/dev/cu.Android-Vlink", "n/a"),
        _port("/dev/cu.JBLFlip5", "n/a"),
        _port("/dev/cu.usbserial-AQ00C6CN", "USB-Serial Controller"),
    ]
    monkeypatch.setattr(mount_exos2.serial.tools.list_ports, "comports", lambda: ports)
    monkeypatch.delenv("MOUNT_SERIAL_PORT", raising=False)

    assert mount_exos2.resolve_port() == "/dev/cu.usbserial-AQ00C6CN"


def test_env_var_overrides_autodetect(monkeypatch):
    ports = [_port("/dev/cu.usbserial-AQ00C6CN")]
    monkeypatch.setattr(mount_exos2.serial.tools.list_ports, "comports", lambda: ports)
    monkeypatch.setenv("MOUNT_SERIAL_PORT", "/dev/cu.custom-override")

    assert mount_exos2.resolve_port() == "/dev/cu.custom-override"


def test_falls_back_to_first_non_excluded_port_when_no_usbserial_pattern(monkeypatch):
    ports = [_port("/dev/cu.debug-console"), _port("/dev/cu.SomeOtherAdapter")]
    monkeypatch.setattr(mount_exos2.serial.tools.list_ports, "comports", lambda: ports)
    monkeypatch.delenv("MOUNT_SERIAL_PORT", raising=False)

    assert mount_exos2.resolve_port() == "/dev/cu.SomeOtherAdapter"


def test_raises_with_helpful_message_when_no_ports(monkeypatch):
    monkeypatch.setattr(mount_exos2.serial.tools.list_ports, "comports", lambda: [])
    monkeypatch.delenv("MOUNT_SERIAL_PORT", raising=False)

    with pytest.raises(FileNotFoundError, match="MOUNT_SERIAL_PORT"):
        mount_exos2.resolve_port()
