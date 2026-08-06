"""Bildaufbereitung fürs Anzeigen im Browser (Perzentil-Stretch RAW16 -> 8-bit).

Reine Darstellungslogik, keine wissenschaftliche Bildverarbeitung – wird von
der Einzelbild-Vorschau (PNG aus gespeichertem FITS) und der Live-Vorschau
(JPEG-Stream direkt aus der Kamera, fürs Fokussieren) gemeinsam genutzt.
"""

from __future__ import annotations

import io

import numpy as np
from PIL import Image


def stretch_to_uint8(
    data: np.ndarray, low_pct: float = 1.0, high_pct: float = 99.5, max_value: float = 65535.0
) -> np.ndarray:
    arr = data.astype(np.float32)
    lo, hi = np.percentile(arr, [low_pct, high_pct])
    if hi <= lo:
        # Flaches Bild ohne Kontrastspanne (z. B. komplett übersteuert oder
        # komplett dunkel/Deckel drauf) - keine Perzentil-Spreizung möglich.
        # Bug bis hierhin: hi wurde einfach auf lo+1 gesetzt, wodurch JEDES
        # Bild (auch ein voll gesättigtes bei ~65535) auf Schwarz kollabierte.
        # Stattdessen die absolute Helligkeit relativ zum Sensor-Wertebereich
        # zeigen, damit Übersteuerung als Weiß und nicht als Schwarz erscheint.
        level = float(np.clip(lo / max_value, 0.0, 1.0))
        return np.full(arr.shape, round(level * 255), dtype=np.uint8)
    stretched = np.clip((arr - lo) / (hi - lo), 0, 1)
    return (stretched * 255).astype(np.uint8)


def to_png_bytes(data: np.ndarray) -> bytes:
    buffer = io.BytesIO()
    Image.fromarray(stretch_to_uint8(data), mode="L").save(buffer, format="PNG")
    return buffer.getvalue()


def to_jpeg_bytes(data: np.ndarray, quality: int = 80) -> bytes:
    buffer = io.BytesIO()
    Image.fromarray(stretch_to_uint8(data), mode="L").save(buffer, format="JPEG", quality=quality)
    return buffer.getvalue()
