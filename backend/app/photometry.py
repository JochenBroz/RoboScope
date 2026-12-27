"""Helligkeitsmessung für Lichtkurven: Sterne finden, Bilder aufeinander beziehen,
Zielstern gegen Vergleichssterne messen. Reine Rechnung auf numpy-Feldern, ohne
Kamera und Dateien. Positionen sind (x, y) in Pixeln, 0-basiert.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

FULL_SCALE = 65535.0
SATURATED = 0.9 * FULL_SCALE  # darüber ist die Messung nicht mehr verlässlich


@dataclass
class Star:
    x: float
    y: float
    flux: float
    peak: float
    hfr: float  # Radius, in dem die Hälfte des Lichts liegt


def _smooth(a: np.ndarray) -> np.ndarray:
    p = np.pad(a, 1, mode="edge")
    rows = p[:-2] + p[1:-1] + p[2:]
    return (rows[:, :-2] + rows[:, 1:-1] + rows[:, 2:]) / 9.0


def _background(a: np.ndarray, block: int = 32) -> np.ndarray:
    h, w = a.shape
    ny, nx = max(1, h // block), max(1, w // block)
    by, bx = h // ny, w // nx
    med = np.median(a[: ny * by, : nx * bx].reshape(ny, by, nx, bx), axis=(1, 3))
    full = np.repeat(np.repeat(_smooth(med), by, axis=0), bx, axis=1)
    return np.pad(full, ((0, h - full.shape[0]), (0, w - full.shape[1])), mode="edge")


def remove_hot_pixels(img: np.ndarray) -> np.ndarray:
    """Einzelne helle Pixel, die kein Stern sein können, durch ihre Nachbarn ersetzen.
    Beim Wandern des Feldes laufen sie sonst durch die Messblenden."""
    a = img.astype(np.float32)
    p = np.pad(a, 1, mode="edge")
    near = np.maximum(np.maximum(p[:-2, 1:-1], p[2:, 1:-1]), np.maximum(p[1:-1, :-2], p[1:-1, 2:]))
    sample = a[::7, ::7]
    sky = float(np.median(sample))
    noise = 1.4826 * float(np.median(np.abs(sample - sky))) or 1.0
    hot = a - sky > 4.0 * np.maximum(near - sky, 0.0) + 8.0 * noise
    a[hot] = near[hot]
    return a


def _measure(img: np.ndarray, x: float, y: float, radius: int = 15) -> Star | None:
    """Schwerpunkt, Fluss und Durchmesser in einem Fenster um (x, y)"""
    h, w = img.shape
    for _ in range(3):
        cx, cy = int(round(x)), int(round(y))
        if cx < radius or cy < radius or cx >= w - radius or cy >= h - radius:
            return None
        cut = img[cy - radius : cy + radius + 1, cx - radius : cx + radius + 1].astype(np.float32)
        yy, xx = np.mgrid[-radius : radius + 1, -radius : radius + 1]
        r = np.hypot(xx - (x - cx), yy - (y - cy))
        ring = cut[r > radius - 3]
        sky = float(np.median(ring))
        noise = 1.4826 * float(np.median(np.abs(ring - sky)))
        light = np.where((r <= radius - 3) & (cut - sky > 2.0 * noise), cut - sky, 0.0)
        flux = float(light.sum())
        if flux <= 0:
            return None
        x, y = cx + float((light * xx).sum()) / flux, cy + float((light * yy).sum()) / flux
    order = np.argsort(r, axis=None)
    grown = np.cumsum(light.ravel()[order])
    hfr = float(r.ravel()[order][np.searchsorted(grown, 0.5 * flux)])
    if light.max() > 0.6 * flux:
        return None  # heißes Pixel
    return Star(x, y, flux, float(cut.max()), hfr)


def find_stars(img: np.ndarray, limit: int = 150, sigma: float = 6.0, apart: int = 16) -> list[Star]:
    """Sterne, hellste zuerst. Auch leicht unscharfe Sterne gelten als einer."""
    h, w = img.shape[0] // 2 * 2, img.shape[1] // 2 * 2
    small = img[:h, :w].reshape(h // 2, 2, w // 2, 2).mean(axis=(1, 3), dtype=np.float32)
    net = _smooth(small - _background(small))
    noise = 1.4826 * float(np.median(np.abs(net - np.median(net)))) or 1.0
    ys, xs = np.nonzero(net > sigma * noise)
    values = net[ys, xs]
    order = np.argsort(values)[::-1][:60000]
    taken = np.zeros(net.shape, bool)
    gap, out = apart // 2, []
    for i in order:
        y, x = int(ys[i]), int(xs[i])
        if taken[y, x]:
            continue
        taken[max(0, y - gap) : y + gap + 1, max(0, x - gap) : x + gap + 1] = True
        star = _measure(img, 2 * x + 0.5, 2 * y + 0.5)
        if star is not None:
            out.append(star)
            if len(out) >= limit:
                break
    return sorted(out, key=lambda s: -s.flux)


@dataclass(frozen=True)
class Shift:
    """Lage eines Bildes gegen das Bezugsbild: Drehung um den Ursprung, dann Verschiebung"""

    angle: float = 0.0
    dx: float = 0.0
    dy: float = 0.0
    matched: int = 0

    def apply(self, xy: np.ndarray) -> np.ndarray:
        c, s = math.cos(self.angle), math.sin(self.angle)
        return np.asarray(xy, float) @ np.array([[c, s], [-s, c]]) + (self.dx, self.dy)


def find_shift(ref: np.ndarray, cur: np.ndarray, last: Shift = Shift(), tolerance: float = 4.0) -> Shift | None:
    """Verschiebung und Drehung von ref nach cur (je hellste zuerst). Geht von der
    letzten bekannten Lage aus, findet aber auch große Sprünge. None ohne klare Zuordnung."""
    ref, cur = np.asarray(ref, float)[:60], np.asarray(cur, float)[:90]
    if len(ref) < 4 or len(cur) < 4:
        return None
    base = last.apply(ref)
    diff = (cur[None] - base[:, None]).reshape(-1, 2)
    cells = np.round(diff / tolerance).astype(int)
    keys, counts = np.unique(cells, axis=0, return_counts=True)
    table = {tuple(k): int(n) for k, n in zip(keys, counts)}
    best = max(table, key=lambda k: (sum(table.get((k[0] + i, k[1] + j), 0) for i in (-1, 0, 1) for j in (-1, 0, 1)), table[k]))
    guess = np.array(best) * tolerance
    for tol in (2 * tolerance, tolerance / 2):
        dist = np.linalg.norm(cur[None] - (base + guess)[:, None], axis=2)
        i = np.arange(len(ref))
        j = dist.argmin(axis=1)
        mutual = (dist[i, j] < tol) & (dist.argmin(axis=0)[j] == i)
        n = int(mutual.sum())
        if n < max(4, 0.25 * min(len(ref), len(cur))):
            return None
        a, b = ref[mutual], cur[j[mutual]]
        a0, b0 = a.mean(axis=0), b.mean(axis=0)
        u, v = a - a0, b - b0
        angle = math.atan2(float((u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]).sum()), float((u * v).sum()))
        fit = Shift(angle, 0.0, 0.0, n)
        dx, dy = b0 - fit.apply(a0)
        fit = Shift(angle, float(dx), float(dy), n)
        base, guess = fit.apply(ref), np.zeros(2)
    return fit


def aperture_flux(img: np.ndarray, x: float, y: float, radius: float) -> tuple[float, float, float]:
    """(Fluss, Himmel je Pixel, hellstes Pixel); NaN, wenn der Stern am Rand liegt"""
    outer = int(math.ceil(radius + 16))
    cx, cy = int(round(x)), int(round(y))
    h, w = img.shape
    if cx < outer or cy < outer or cx >= w - outer or cy >= h - outer:
        return math.nan, math.nan, math.nan
    cut = img[cy - outer : cy + outer + 1, cx - outer : cx + outer + 1].astype(np.float32)
    yy, xx = np.mgrid[-outer : outer + 1, -outer : outer + 1]
    r = np.hypot(xx - (x - cx), yy - (y - cy))
    ring = cut[(r > radius + 5) & (r <= radius + 16)]
    for _ in range(3):
        m, s = float(ring.mean()), float(ring.std())
        ring = ring[np.abs(ring - m) <= 3.0 * s + 1e-6]
    sky = float(ring.mean())
    weight = np.clip(radius + 0.5 - r, 0.0, 1.0)
    return float(((cut - sky) * weight).sum()), sky, float(cut[weight > 0].max())


def aperture_radius(stars: list[Star]) -> float:
    good = [s.hfr for s in stars[:40] if s.peak < SATURATED]
    return float(np.clip(3.0 * np.median(good), 5.0, 30.0)) if good else 8.0


def choose_comparisons(
    stars: list[Star], target: tuple[float, float], target_flux: float, shape: tuple[int, int], radius: float, limit: int = 20
) -> list[Star]:
    """Vergleichssterne: nicht gesättigt, ähnlich hell, ungestört, nicht am Rand"""
    h, w = shape
    margin = radius + 60
    out = []
    for s in stars:
        if math.hypot(s.x - target[0], s.y - target[1]) < 2 * radius + 6:
            continue
        if s.peak > 0.8 * FULL_SCALE or not 0.25 <= s.flux / target_flux <= 5.0:
            continue
        if not (margin < s.x < w - margin and margin < s.y < h - margin):
            continue
        if any(o is not s and o.flux > 0.02 * s.flux and math.hypot(o.x - s.x, o.y - s.y) < 2 * radius + 6 for o in stars):
            continue
        out.append(s)
    return sorted(out, key=lambda s: abs(math.log(s.flux / target_flux)))[:limit]


def outliers(values: np.ndarray, sigma: float = 6.0) -> np.ndarray:
    """Einzelne Punkte weit neben ihren Nachbarn (Satellit, heißes Pixel). Ein- und
    Austritt eines Transits dauern viele Punkte und bleiben unberührt."""
    bad = np.zeros(len(values), bool)
    idx = np.nonzero(np.isfinite(values))[0]
    if len(idx) < 9:
        return bad
    v = values[idx]
    near = np.lib.stride_tricks.sliding_window_view(np.pad(v, 3, mode="reflect"), 7)
    off = np.abs(v - np.median(near, axis=1))
    bad[idx] = off > sigma * max(1.4826 * float(np.median(np.abs(np.diff(v)))) / math.sqrt(2), 1e-6)
    return bad


@dataclass
class Curve:
    relative: np.ndarray  # Helligkeit des Ziels, 1 = normal, NaN = nicht brauchbar
    transparency: np.ndarray  # Licht der Vergleichssterne, 1 = bestes Bild
    used: np.ndarray  # welche Vergleichssterne zählen


def light_curve(target: np.ndarray, comparisons: np.ndarray, min_transparency: float = 0.5) -> Curve:
    """Ziel geteilt durch das gewichtete Mittel der Vergleichssterne. Unruhige
    Vergleichssterne zählen wenig oder gar nicht."""
    target, comps = np.asarray(target, float), np.asarray(comparisons, float)
    n, k = comps.shape if comps.ndim == 2 else (len(target), 0)
    empty = Curve(np.full(n, np.nan), np.full(n, np.nan), np.zeros(k, bool))
    if n == 0 or k == 0:
        return empty
    ok = np.isfinite(comps).mean(axis=0) > 0.8
    ok &= np.nan_to_num(np.nanmedian(np.where(np.isfinite(comps), comps, np.nan), axis=0) if ok.any() else np.zeros(k)) > 0
    if not ok.any():
        return empty
    norm = np.where(ok, comps / np.where(ok, np.nanmedian(comps, axis=0), 1.0), np.nan)
    weight = ok.astype(float)

    def mean_of(w: np.ndarray) -> np.ndarray:
        valid = np.isfinite(norm)
        total = (valid * w).sum(axis=1)
        return np.where(total > 0, np.where(valid, norm, 0.0) @ w / np.where(total > 0, total, 1.0), np.nan)

    if n >= 8 and ok.sum() >= 3:
        for _ in range(4):
            scatter = np.full(k, np.nan)
            for i in np.nonzero(weight > 0)[0]:
                rest = weight.copy()
                rest[i] = 0.0
                if rest.sum() > 0:
                    ratio = norm[:, i] / mean_of(rest)
                    scatter[i] = 1.4826 * np.nanmedian(np.abs(ratio - np.nanmedian(ratio))) + 0.5 * np.nanstd(ratio)
            limit = 3.0 * np.nanmedian(scatter)
            weight = np.where(np.isfinite(scatter) & (scatter <= limit), 1.0 / np.maximum(scatter, 1e-4) ** 2, 0.0)
            weight = np.minimum(weight, 5.0 * np.median(weight[weight > 0]))  # keiner bestimmt allein
    level = mean_of(weight)
    clear = level / np.nanmax(level)
    rel = np.where(clear >= min_transparency, target / level, np.nan)
    rel[outliers(rel)] = np.nan
    return Curve(rel / np.nanmedian(rel) if np.isfinite(rel).any() else rel, clear, weight > 0)


def binned(times_d: np.ndarray, values: np.ndarray, minutes: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Mittel je Zeitabschnitt: (Zeit, Wert, Anzahl)"""
    good = np.isfinite(values)
    t, v = np.asarray(times_d)[good], np.asarray(values)[good]
    if len(t) == 0:
        return np.array([]), np.array([]), np.array([], int)
    cell = np.floor((t - t[0]) * 1440.0 / minutes).astype(int)
    keys, idx, count = np.unique(cell, return_inverse=True, return_counts=True)
    return np.bincount(idx, t) / count, np.bincount(idx, v) / count, count


def scatter_mmag(values: np.ndarray) -> float | None:
    """Streuung von Punkt zu Punkt, langsame Änderungen zählen nicht"""
    v = values[np.isfinite(values)]
    if len(v) < 6:
        return None
    return float(1085.7 * 1.4826 * np.median(np.abs(np.diff(v))) / math.sqrt(2))
