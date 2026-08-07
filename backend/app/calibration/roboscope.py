"""Kernlogik der RoboScope-Selbstausrichtung.

Siehe docs/roboscope_algorithm.md für die Herleitung des Ansatzes (Testauf-
nahmen -> Plate-Solving -> Ausgleichsrechnung). Dieses Modul implementiert
Schritt 4 ("Achslage & Offset bestimmen") konkret als **generische 3D-
Rotationsschätzung zwischen Teleskop- und Horizontsystem** - das war laut
docs/roboscope_algorithm.md ("Offene Punkte") eine der zwei möglichen
Parametrisierungen, und die deutlich robustere: sie braucht keine
handgestrickten Stundenwinkel-Formeln, sondern nur den immer gleichen,
gut getesteten astropy-Weg RA/DEC<->Alt/Az (siehe astro/coordinates.py).

## Der Trick

`astro.coordinates.radec_to_altaz(ra, dec, location, time)` wird für JEDEN
Kalibrierpunkt zweimal aufgerufen: einmal mit der echten (aus Plate-Solving
bestimmten) RA/DEC, und einmal mit der rohen Teleskop-RA/DEC der Montierung
- letztere wird also absichtlich so behandelt, "als wäre sie echt". Das
liefert zwei Alt/Az-Werte pro Kalibrierpunkt: `altaz_real` (wo die Kamera
tatsächlich hinschaute) und `altaz_scope` (wo die Montierung *glaubt*,
hinzuschauen, wenn man ihre Rohwerte naiv wie echte RA/DEC interpretiert).

Warum das gültig ist (Kurzfassung, siehe Commit-Message/Chat-Historie für
die volle Herleitung): die Montierung ist mechanisch fest mit dem Boden
verbunden, ihre (evtl. leicht schiefe) Polachse hat also eine FESTE
Alt/Az-Position, die sich über eine Session nicht ändert - exakt wie die
tatsächliche Himmelsachse auch eine feste Alt/Az-Position hat (Alt=Breite,
Az=Nord). Solange die Nachführung der Montierung näherungsweise mit der
siderischen Rate läuft (Standardannahme bei jeder GoTo-Montierung), ist die
Abbildung "Teleskop-RA/DEC (naiv als RA/DEC interpretiert, zur jeweiligen
Aufnahmezeit) -> Alt/Az" in erster Näherung dieselbe Funktion wie für echte
RA/DEC, nur eben um die (kleine, schiefe) tatsächliche Achse statt um die
wahre Himmelsachse. Der Unterschied zwischen `altaz_real` und `altaz_scope`
ist dadurch (in erster Näherung, gültig für die üblichen "grob eingenordet"
-Fehlergrößen von wenigen Grad) eine EINZIGE, über die ganze Session FESTE
3D-Rotation R - das ist gleichzeitig die Polachsenfehlstellung UND der
RA-Nullpunkt-Offset in einer kompakten Form (3 Freiheitsgrade = 2 für die
Achsrichtung + 1 für die Rotation um die Achse, genau wie eine allgemeine
Rotationsmatrix in SO(3)).

`fit_calibration()` findet dieses R aus N>=3 Kalibrierpunkten per
Kabsch/Wahba-Algorithmus (kleinste Quadrate über Rotationen, SVD-basiert,
numerisch stabil - Standardverfahren, z. B. auch in der Robotik für
Punktwolken-Registrierung verwendet). Für die Anwendung (GoTo, Phase 5) und
zur Verifikation reicht dieses R bereits aus (`scope_to_real`/`real_to_scope`).
Für eine menschenlesbare Zusammenfassung wird R zusätzlich in einen
Polachsen-Höhen-/Azimutfehler (Standard-Sprache der Polausrichtung in der
Amateurastronomie) und einen RA-Nullpunkt-Offset zerlegt.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np
from astropy.coordinates import EarthLocation
from astropy.time import Time

from backend.app.astro.coordinates import altaz_to_radec, altaz_to_unit_vector, radec_to_altaz, unit_vector_to_altaz


@dataclass
class CalibrationSample:
    scope_ra_hours: float
    scope_dec_deg: float
    real_ra_hours: float
    real_dec_deg: float
    timestamp_utc: datetime
    capture_id: str | None = None


@dataclass
class CalibrationModel:
    """Geschätzte Achslage (Polhöhen-/Azimutfehler) + RA-Nullpunkt-Offset,
    kompakt als 3D-Rotationsmatrix R gespeichert (siehe Moduldoc)."""

    rotation_matrix: list[list[float]]
    n_samples: int
    rms_error_deg: float
    pole_error_alt_deg: float
    pole_error_az_deg: float
    ra_offset_hours: float
    site_latitude_deg: float
    site_longitude_deg: float
    fitted_at_utc: str
    sample_capture_ids: list[str] = field(default_factory=list)
    # Abweichung jedes einzelnen Kalibrierpunkts vom gemeinsam gefitteten
    # Modell (Bogensekunden), gleiche Reihenfolge wie sample_capture_ids.
    # Hilft zu unterscheiden: EIN Ausreißer (z. B. Aufnahme während die
    # Montierung nach dem GoTo noch nicht eingeschwungen war) vs. überall
    # ähnlich große Abweichung (spricht für echte mechanische Unzuläng-
    # lichkeiten der Montierung wie Konusfehler/Schneckenfehler, die ein
    # einzelnes starres Rotationsmodell grundsätzlich nicht auffangen kann).
    sample_residuals_arcsec: list[float] = field(default_factory=list)

    @classmethod
    def identity(cls, location: EarthLocation) -> "CalibrationModel":
        """Kalibriermodell für die Annahme perfekter Poleinnordung (Rotation
        = Einheitsmatrix, kein Polfehler, kein RA-Offset) - Teleskop-RA/DEC
        wird dabei 1:1 wie reale RA/DEC behandelt (siehe Moduldoc oben zum
        "so tun, als wäre sie echt"-Trick).

        Dient als Startpunkt für den automatischen Kalibrier-Workflow
        (api/calibration.py: POST /auto-run), solange noch KEIN echtes,
        gemessenes Kalibriermodell existiert - ohne irgendeine Näherung
        könnten die konfigurierten Alt/Az-Kalibrierpunkte nicht in
        Teleskop-RA/DEC umgerechnet und angefahren werden. n_samples=0
        markiert das Ergebnis klar als Annahme statt als Messung; der
        Workflow ersetzt es am Ende desselben Laufs durch einen echten Fit."""
        return cls(
            rotation_matrix=np.eye(3).tolist(),
            n_samples=0,
            rms_error_deg=0.0,
            pole_error_alt_deg=0.0,
            pole_error_az_deg=0.0,
            ra_offset_hours=0.0,
            site_latitude_deg=float(location.lat.deg),
            site_longitude_deg=float(location.lon.deg),
            fitted_at_utc=datetime.now(timezone.utc).isoformat(),
        )

    def _r(self) -> np.ndarray:
        return np.array(self.rotation_matrix)

    def scope_to_real(
        self, scope_ra_hours: float, scope_dec_deg: float, location: EarthLocation, time: Time
    ) -> tuple[float, float]:
        """Teleskop-RA/DEC -> geschätzte reale RA/DEC (für Anzeige/Verifikation)."""
        alt_s, az_s = radec_to_altaz(scope_ra_hours, scope_dec_deg, location, time)
        v_real = self._r() @ altaz_to_unit_vector(alt_s, az_s)
        alt_r, az_r = unit_vector_to_altaz(v_real)
        return altaz_to_radec(alt_r, az_r, location, time)

    def real_to_scope(self, ra_hours: float, dec_deg: float, location: EarthLocation, time: Time) -> tuple[float, float]:
        """Reale RA/DEC -> Teleskop-RA/DEC, die man der Montierung als GoTo-Ziel
        geben muss, damit sie tatsächlich auf (ra_hours, dec_deg) zeigt
        (inverse Anwendung des Kalibriermodells, Phase 5)."""
        alt_r, az_r = radec_to_altaz(ra_hours, dec_deg, location, time)
        v_scope = self._r().T @ altaz_to_unit_vector(alt_r, az_r)  # R ist orthonormal: R^T = R^-1
        alt_s, az_s = unit_vector_to_altaz(v_scope)
        return altaz_to_radec(alt_s, az_s, location, time)

    def to_dict(self) -> dict:
        return {
            "rotation_matrix": self.rotation_matrix,
            "n_samples": self.n_samples,
            "rms_error_deg": self.rms_error_deg,
            "pole_error_alt_deg": self.pole_error_alt_deg,
            "pole_error_az_deg": self.pole_error_az_deg,
            "ra_offset_hours": self.ra_offset_hours,
            "site_latitude_deg": self.site_latitude_deg,
            "site_longitude_deg": self.site_longitude_deg,
            "fitted_at_utc": self.fitted_at_utc,
            "sample_capture_ids": self.sample_capture_ids,
            "sample_residuals_arcsec": self.sample_residuals_arcsec,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "CalibrationModel":
        return cls(**data)


def _fit_rotation(vectors_from: np.ndarray, vectors_to: np.ndarray) -> np.ndarray:
    """Kabsch/Wahba-Algorithmus: findet die Rotationsmatrix R (orthonormal,
    det=+1), die sum_i |vectors_to_i - R @ vectors_from_i|^2 minimiert.
    Standardverfahren (SVD-basiert), siehe z. B. Kabsch-Algorithmus."""
    h = vectors_from.T @ vectors_to  # 3x3
    u, _s, vt = np.linalg.svd(h)
    d = np.sign(np.linalg.det(vt.T @ u.T)) or 1.0  # Spiegelung vermeiden (det soll +1 sein)
    correction = np.diag([1.0, 1.0, d])
    return vt.T @ correction @ u.T


def _wrap_signed_deg(x: float) -> float:
    return ((x + 180.0) % 360.0) - 180.0


def _rotation_between_vectors(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Minimale Rotationsmatrix, die den Einheitsvektor a auf b abbildet
    (Rodrigues-Formel). Für die Polachsenfehler-Zerlegung von R gebraucht."""
    a = a / np.linalg.norm(a)
    b = b / np.linalg.norm(b)
    v = np.cross(a, b)
    c = float(np.dot(a, b))
    s = np.linalg.norm(v)
    if s < 1e-12:
        return np.eye(3) if c > 0 else _rotation_180_about_any_perpendicular(a)
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + vx + vx @ vx * ((1 - c) / (s**2))


def _rotation_180_about_any_perpendicular(a: np.ndarray) -> np.ndarray:
    perp = np.cross(a, [1.0, 0.0, 0.0])
    if np.linalg.norm(perp) < 1e-6:
        perp = np.cross(a, [0.0, 1.0, 0.0])
    perp = perp / np.linalg.norm(perp)
    return 2 * np.outer(perp, perp) - np.eye(3)


def _rotation_angle_about_axis_deg(r: np.ndarray, axis: np.ndarray) -> float:
    """Vorzeichenbehafteter Winkel (Grad), um den `r` um `axis` dreht -
    nur sinnvoll, wenn `r` (näherungsweise) eine reine Rotation um genau
    diese Achse ist (siehe Aufrufstelle: Rest-Rotation nach Abzug der
    Polachsenfehlstellung)."""
    axis = axis / np.linalg.norm(axis)
    perp = np.cross(axis, [1.0, 0.0, 0.0])
    if np.linalg.norm(perp) < 1e-6:
        perp = np.cross(axis, [0.0, 1.0, 0.0])
    perp = perp / np.linalg.norm(perp)
    rotated = r @ perp
    rotated_perp = rotated - np.dot(rotated, axis) * axis
    norm = np.linalg.norm(rotated_perp)
    if norm < 1e-9:
        return 0.0
    rotated_perp = rotated_perp / norm
    cos_a = float(np.clip(np.dot(perp, rotated_perp), -1.0, 1.0))
    sin_a = float(np.dot(axis, np.cross(perp, rotated_perp)))
    return math.degrees(math.atan2(sin_a, cos_a))


def fit_calibration(samples: list[CalibrationSample], location: EarthLocation) -> CalibrationModel:
    """Schätzt das RoboScope-Kalibriermodell aus einer Serie von
    Kalibrierpunkten (siehe CalibrationSample). Braucht mindestens 3 Punkte
    (3 Freiheitsgrade der Rotation), empfohlen sind 6+, gut über den
    zugänglichen Himmel verteilt, für Redundanz/Robustheit."""
    if len(samples) < 3:
        raise ValueError(f"Mindestens 3 Kalibrierpunkte nötig, {len(samples)} übergeben.")

    v_scope = []
    v_real = []
    for sample in samples:
        time = Time(sample.timestamp_utc)
        alt_r, az_r = radec_to_altaz(sample.real_ra_hours, sample.real_dec_deg, location, time)
        alt_s, az_s = radec_to_altaz(sample.scope_ra_hours, sample.scope_dec_deg, location, time)
        v_real.append(altaz_to_unit_vector(alt_r, az_r))
        v_scope.append(altaz_to_unit_vector(alt_s, az_s))
    v_scope_arr = np.array(v_scope)
    v_real_arr = np.array(v_real)

    r = _fit_rotation(v_scope_arr, v_real_arr)  # v_real ≈ R @ v_scope

    residual_deg = []
    for vs, vr in zip(v_scope_arr, v_real_arr):
        predicted = r @ vs
        cos_ang = float(np.clip(np.dot(predicted, vr), -1.0, 1.0))
        residual_deg.append(math.degrees(math.acos(cos_ang)))
    rms_error_deg = float(np.sqrt(np.mean(np.array(residual_deg) ** 2)))

    lat = location.lat.deg
    pole_alt = abs(lat)
    pole_az = 0.0 if lat >= 0 else 180.0
    v_true_pole = altaz_to_unit_vector(pole_alt, pole_az)
    # Der Polpunkt (DEC=90 bzw. DEC=-90) hat für JEDE RA/Zeit dieselbe
    # Alt/Az-Position (Alt=|Breite|, Az=Nord/Süd) - das gilt für die
    # "Pretend"-Transformation der Montierungs-Rohwerte genauso wie für
    # echte RA/DEC. v_scope_pole == v_true_pole, unabhängig von Messwerten.
    v_real_pole = r @ v_true_pole
    real_pole_alt, real_pole_az = unit_vector_to_altaz(v_real_pole)
    pole_error_alt_deg = real_pole_alt - pole_alt
    pole_error_az_deg = _wrap_signed_deg(real_pole_az - pole_az)

    # RA-Nullpunkt-Offset: Rest-Rotation um die (jetzt bekannte) wahre
    # Achse, nachdem die reine Achsfehlstellung aus R herausgerechnet wurde.
    r_tilt = _rotation_between_vectors(v_true_pole, v_real_pole)
    r_remainder = r_tilt.T @ r
    ra_offset_deg = _rotation_angle_about_axis_deg(r_remainder, v_true_pole)

    # sample_capture_ids und sample_residuals_arcsec müssen exakt parallel
    # bleiben (gleicher Filter, gleiche Reihenfolge) - sonst würde die
    # Zuordnung "welcher Punkt hat welche Abweichung" in der Anzeige
    # verrutschen.
    ids_with_residuals = [(s.capture_id, res) for s, res in zip(samples, residual_deg) if s.capture_id]

    return CalibrationModel(
        rotation_matrix=r.tolist(),
        n_samples=len(samples),
        rms_error_deg=rms_error_deg,
        pole_error_alt_deg=pole_error_alt_deg,
        pole_error_az_deg=pole_error_az_deg,
        ra_offset_hours=ra_offset_deg / 15.0,
        site_latitude_deg=float(lat),
        site_longitude_deg=float(location.lon.deg),
        fitted_at_utc=datetime.now(timezone.utc).isoformat(),
        sample_capture_ids=[cid for cid, _ in ids_with_residuals],
        sample_residuals_arcsec=[res * 3600.0 for _, res in ids_with_residuals],
    )
