"""Regressionstest für den Stretch-Bug: ein komplett übersteuertes (flaches,
nahezu maximales) Rohbild wurde fälschlich als Schwarz statt Weiß dargestellt,
weil der Fallback bei fehlender Kontrastspanne nicht zwischen "ganz dunkel"
und "ganz hell" unterschied.
"""

from __future__ import annotations

import numpy as np

from backend.app.imaging import stretch_to_uint8


def test_flat_saturated_image_renders_near_white():
    data = np.full((10, 10), 65528, dtype=np.uint16)
    out = stretch_to_uint8(data)
    assert out.min() >= 250  # nahe 255, nicht 0


def test_flat_dark_image_renders_black():
    data = np.zeros((10, 10), dtype=np.uint16)
    out = stretch_to_uint8(data)
    assert out.max() == 0


def test_flat_mid_gray_image_renders_mid_gray():
    data = np.full((10, 10), 32768, dtype=np.uint16)
    out = stretch_to_uint8(data)
    assert 100 < out[0, 0] < 150


def test_normal_varying_image_uses_full_contrast_range():
    rng = np.random.default_rng(0)
    data = rng.integers(1000, 5000, size=(64, 64), dtype=np.uint16)
    out = stretch_to_uint8(data)
    assert out.min() == 0
    assert out.max() == 255
