"""Helligkeitsmessung an künstlichen Sternfeldern"""

import math

import numpy as np
import pytest

from backend.app.photometry import (
    Shift, aperture_flux, aperture_radius, binned, choose_comparisons, find_shift, find_stars, light_curve, remove_hot_pixels, scatter_mmag,
)  # fmt: skip

SHAPE = (700, 900)


def field(n=40, seed=1):
    rng = np.random.default_rng(seed)
    xy = []
    while len(xy) < n:
        p = rng.uniform((60, 60), (SHAPE[1] - 60, SHAPE[0] - 60))
        if all(np.hypot(*(p - q)) > 50 for q in xy):
            xy.append(p)
    return np.array(xy), 10 ** rng.uniform(4.3, 5.7, n)


def render(xy, flux, seed=0, sigma=2.2, sky=900.0, hot=0, shape=SHAPE):
    rng = np.random.default_rng(seed)
    img = np.full(shape, sky)
    for (x, y), f in zip(xy, flux):
        cx, cy = int(round(x)), int(round(y))
        if not (15 <= cx < shape[1] - 15 and 15 <= cy < shape[0] - 15):
            continue
        yy, xx = np.mgrid[cy - 14 : cy + 15, cx - 14 : cx + 15]
        img[cy - 14 : cy + 15, cx - 14 : cx + 15] += f / (2 * math.pi * sigma**2) * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / 2 / sigma**2)
    img = rng.normal(img, np.sqrt(img * 4.0))
    if hot:
        img[rng.integers(0, shape[0], hot), rng.integers(0, shape[1], hot)] = 60000
    return np.clip(img, 0, 65535).astype(np.uint16)


def test_finds_stars_not_hot_pixels():
    xy, flux = field()
    stars = find_stars(remove_hot_pixels(render(xy, flux, hot=200)))
    found = np.array([(s.x, s.y) for s in stars])
    near = np.linalg.norm(found[:, None] - xy[None], axis=2)
    assert (near.min(axis=0) < 0.5).all()
    assert (near.min(axis=1) < 1.0).mean() > 0.95


@pytest.mark.parametrize("angle,dx,dy", [(0, 0, 0), (0, 7.3, -4.8), (0.004, 3, 2), (0, 160, -90), (-0.002, -45, 60)])
def test_shift_and_rotation(angle, dx, dy):
    xy, flux = field()
    true = Shift(angle, dx, dy)
    a, b = find_stars(render(xy, flux)), find_stars(render(true.apply(xy), flux, seed=5, hot=50))
    got = find_shift([(s.x, s.y) for s in a], [(s.x, s.y) for s in b])
    assert got is not None and got.matched >= 10
    assert np.abs(got.apply(xy) - true.apply(xy)).max() < 0.3


def test_unrelated_fields_do_not_match():
    a, b = field(seed=1), field(seed=2)
    assert find_shift(a[0], b[0]) is None
    assert find_shift(a[0][:3], b[0]) is None


def test_aperture_measures_flux_and_rejects_edge():
    img = render(np.array([[300.4, 200.7]]), [2e5])
    flux, sky, peak = aperture_flux(img, 300.4, 200.7, 10)
    assert flux == pytest.approx(2e5, rel=0.02) and sky == pytest.approx(900, abs=5) and peak > 5000
    assert math.isnan(aperture_flux(img, 5, 200, 10)[0])


def test_transit_is_recovered_through_drift_rotation_and_thin_cloud():
    xy, flux = field(30, seed=3)
    target = int(np.argmin(np.abs(xy - (450, 350)).max(axis=1)))
    flux[target] = 5e5
    n = 60
    dip = np.where((np.arange(n) >= 20) & (np.arange(n) < 40), 0.970, 1.0)
    cloud = 1 - 0.3 * np.exp(-((np.arange(n) - 30) ** 2) / 20)
    ref = find_stars(render(xy, flux))
    r = aperture_radius(ref)
    comps = choose_comparisons(ref, tuple(xy[target]), flux[target], SHAPE, r)
    assert len(comps) >= 6 and all(math.hypot(c.x - xy[target][0], c.y - xy[target][1]) > 10 for c in comps)
    pos = np.array([xy[target], *[(c.x, c.y) for c in comps]])
    rows, last = [], Shift()
    for i in range(n):
        true = Shift(i * 5e-5, i * 0.35, -i * 0.2)
        f = flux * cloud[i]
        f[target] *= dip[i]
        img = render(true.apply(xy), f, seed=100 + i)
        last = find_shift([(s.x, s.y) for s in ref], [(s.x, s.y) for s in find_stars(img)], last)
        rows.append([aperture_flux(img, *p, r)[0] for p in last.apply(pos)])
    rows = np.array(rows)
    c = light_curve(rows[:, 0], rows[:, 1:])
    depth = 1 - np.nanmean(c.relative[20:40]) / np.nanmean(np.r_[c.relative[:20], c.relative[40:]])
    assert depth == pytest.approx(0.030, abs=0.003)
    assert c.transparency[30] == pytest.approx(0.7, abs=0.03)


def test_variable_comparison_is_dropped_and_clouded_frames_are_blank():
    rng = np.random.default_rng(4)
    n = 80
    comps = rng.normal(1, 0.004, (n, 8)) * np.linspace(1e5, 3e5, 8)
    comps[:, 2] *= 1 + 0.1 * np.sin(np.arange(n) / 10)
    target = rng.normal(1, 0.004, n) * 2e5
    comps[50:53] *= 0.2
    target[50:53] *= 0.2
    c = light_curve(target, comps)
    assert not c.used[2] and c.used.sum() >= 6
    assert np.isnan(c.relative[50:53]).all() and np.isfinite(c.relative).sum() == n - 3
    assert scatter_mmag(c.relative) == pytest.approx(4.6, abs=1.5)


def test_single_outlier_goes_but_steep_ingress_stays():
    rng = np.random.default_rng(6)
    dip = 1 - 0.03 * np.clip((np.arange(80) - 30) / 5.0, 0, 1)  # Eintritt in nur 5 Punkten
    comps = rng.normal(1, 0.003, (80, 6)) * 2e5
    target = dip * rng.normal(1, 0.003, 80) * 2e5
    target[50] *= 1.09
    c = light_curve(target, comps)
    assert np.isnan(c.relative[50]) and np.isfinite(c.relative[28:38]).all()


def test_light_curve_with_little_data():
    assert np.isnan(light_curve(np.array([1.0, 2.0]), np.empty((2, 0))).relative).all()
    assert light_curve(np.array([]), np.empty((0, 3))).relative.size == 0
    assert np.isfinite(light_curve(np.array([5.0]), np.array([[3.0, 4.0]])).relative).all()


def test_binning():
    t = np.arange(12) / 1440.0
    x, v, n = binned(t, np.arange(12.0), 4)
    assert n.sum() == 12 and v[0] == pytest.approx(1.5) and len(x) == 3
