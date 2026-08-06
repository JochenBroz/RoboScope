"""Anbindung an ASTAP für lokales Plate-Solving.

Ruft die ASTAP-Kommandozeilenversion (astap_cli) auf einem FITS-Bild auf und
liest das Ergebnis aus dem von ASTAP aktualisierten FITS-Header (WCS-
Standardschlüssel CRVAL1/2, CDELT1/2, CROTA1/2, PLTSOLVD) statt aus der
zusätzlich erzeugten .ini/.wcs-Datei - deren genaues Format ist nicht
offiziell dokumentiert, während die FITS-Header-Konvention stabil und
allgemein üblich ist (z. B. auch von N.I.N.A., KStars/Ekos etc. so genutzt).

CLI-Optionen laut `astap_cli -h` (astap-command-line, Quelle: Han Kleijn /
hnsky.org, Stand 2026.07):
  -f <file>       Eingabebild (fits/tiff/png/jpg)
  -r <deg>        Suchradius in Grad. WICHTIG (Quelle: CCDciel-Doku, siehe
                   ap-i.net): ohne -ra/-spd verankert ASTAP die Spiralsuche
                   an einer internen Default-Position - ein "kleiner" Radius
                   ist dann KEIN echter Ganzer-Himmel-Blindsolve, sondern
                   sucht nur in der Nähe dieser (für uns bedeutungslosen)
                   Default-Position. Ein echter Blindsolve über den ganzen
                   Himmel wird laut Doku erst mit Radius > 180° ausgelöst
                   (siehe PlatesolveConfig.search_radius_deg, Default 200).
  -fov <deg>      Bildfeld-Höhe in Grad - hilft enorm bei der Konvergenz,
                   da unsere FITS-Header keine FOCALLEN/XPIXSZ-Angaben
                   enthalten, aus denen ASTAP das sonst selbst berechnen
                   könnte. Wir berechnen es daher selbst aus dem aktiven
                   Teleskop/Kamera-Profil (siehe fov_from_profile()).
  -update         Schreibt die gefundene Lösung direkt in den FITS-Header
                   der Eingabedatei (bzw. erzeugt bei jpg/png/tiff eine
                   .fits-Kopie).
  -log            Schreibt zusätzlich ein Solver-Logfile (fürs Debuggen bei
                   Fehlschlägen).

Exitcodes: 0 = gelöst, 1 = keine Lösung, 2 = zu wenige Sterne erkannt,
16 = Fehler beim Lesen des Bildes, 32/33 = Sterndatenbank fehlt/fehlerhaft.

Wir lassen ASTAP immer zuerst auf einer temporären Kopie des FITS-Bilds
arbeiten (nicht direkt auf der Original-Aufnahme in data/captures/), damit
bei einem Fehlschlag (falscher Suchradius, zu wenige Sterne, ASTAP-Absturz
o.ä.) garantiert nichts am Original kaputtgeht. Bei Erfolg wird die gelöste
Kopie (inkl. dem von ASTAP per -update eingetragenen WCS-Header) anschließend
über die Original-Aufnahme kopiert (siehe `persist_wcs`, Default an) - die
Pixel-Daten bleiben dabei unverändert, es kommen nur die WCS-Schlüssel
(CTYPE1/2, CRVAL1/2, CRPIX1/2, CD-Matrix bzw. CDELT+CROTA, PLTSOLVD) hinzu.
So lässt sich die Aufnahme später in jeder WCS-fähigen Software (DS9,
PixInsight, Aladin, ...) direkt mit korrekter Himmelsposition öffnen, ohne
erneut lösen zu müssen.

RA/DEC-Hinweise (-ra/-spd) übergeben wir bewusst NICHT: die tatsächliche
Himmelsposition ist ja gerade das, was das RoboScope-Kalibrierverfahren erst
noch bestimmen soll (siehe docs/roboscope_algorithm.md) - wir haben also
anfangs keine verlässliche Schätzung dafür.
"""

from __future__ import annotations

import logging
import math
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from astropy.io import fits

logger = logging.getLogger(__name__)

_EXIT_MESSAGES = {
    1: "keine Lösung gefunden",
    2: "zu wenige Sterne erkannt",
    16: "Fehler beim Lesen der Bilddatei",
    32: "keine Sterndatenbank gefunden (ASTAP-Installation prüfen)",
    33: "Fehler beim Lesen der Sterndatenbank",
}


@dataclass
class SolveResult:
    success: bool
    ra_hours: float | None = None
    dec_deg: float | None = None
    rotation_deg: float | None = None
    pixel_scale_arcsec: float | None = None
    message: str = ""


def fov_from_profile(profile) -> float | None:
    """Schätzt die Bildfeld-Höhe in Grad aus Brennweite + Sensorhöhe des
    aktiven Teleskop/Kamera-Profils (config/telescopes.yaml). Liefert None,
    wenn dafür nötige Angaben (Pixelgröße, Auflösung) fehlen - ASTAP
    versucht dann ohne -fov zu lösen (langsamer/unsicherer)."""
    cam = profile.camera
    if not cam.pixel_size_um or not cam.resolution:
        return None
    height_px = cam.resolution[1]
    sensor_height_mm = height_px * cam.pixel_size_um / 1000.0
    focal_length_mm = profile.telescope.focal_length_mm
    if not focal_length_mm:
        return None
    return math.degrees(2 * math.atan((sensor_height_mm / 2) / focal_length_mm))


def solve(
    fits_path: str,
    executable: str = "astap",
    # ACHTUNG: ohne -ra/-spd-Hinweis (siehe Moduldoc) ist ein Radius <= 180°
    # KEIN echter Ganzer-Himmel-Blindsolve, sondern sucht nur um eine
    # ASTAP-interne Default-Position - die hat nichts mit unserer echten
    # Zielrichtung zu tun. Für first-light/unkalibrierte Aufnahmen daher
    # > 180° verwenden (siehe PlatesolveConfig.search_radius_deg, Default 200).
    search_radius_deg: float = 200.0,
    fov_deg: float | None = None,
    timeout_s: float = 400.0,
    persist_wcs: bool = True,
) -> SolveResult:
    """Löst ein FITS-Bild lokal mit ASTAP.

    Bei Erfolg wird (wenn `persist_wcs`, Default True) der von ASTAP
    aktualisierte WCS-Header in die Original-Datei unter `fits_path`
    übernommen - siehe Moduldoc. Bei einem Fehlschlag bleibt die
    Original-Datei in jedem Fall unverändert.
    """
    src = Path(fits_path)
    if not src.exists():
        return SolveResult(success=False, message=f"Datei nicht gefunden: {fits_path}")

    with tempfile.TemporaryDirectory(prefix="roboscope_solve_") as tmpdir:
        work_path = Path(tmpdir) / src.name
        shutil.copy2(src, work_path)

        cmd = [executable, "-f", str(work_path), "-r", str(search_radius_deg), "-update", "-log"]
        if fov_deg is not None:
            cmd += ["-fov", str(fov_deg)]

        logger.info("ASTAP-Aufruf: %s", " ".join(cmd))
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
        except FileNotFoundError:
            return SolveResult(
                success=False,
                message=(
                    f"ASTAP-Programm nicht gefunden ('{executable}'). Pfad in "
                    "config/telescopes.yaml (platesolve.executable) prüfen."
                ),
            )
        except subprocess.TimeoutExpired:
            return SolveResult(success=False, message=f"ASTAP-Timeout nach {timeout_s:.0f}s")

        if proc.returncode != 0:
            reason = _EXIT_MESSAGES.get(proc.returncode, f"Exitcode {proc.returncode}")
            logger.warning(
                "ASTAP-Solve fehlgeschlagen (%s):\nstdout: %s\nstderr: %s", reason, proc.stdout, proc.stderr
            )
            return SolveResult(success=False, message=f"Plate-Solving fehlgeschlagen: {reason}")

        try:
            header = fits.getheader(work_path)
            if str(header.get("PLTSOLVD", "")).strip().upper() not in ("T", "TRUE", "1"):
                return SolveResult(success=False, message="ASTAP meldet Erfolg, aber PLTSOLVD fehlt im Header")
            ra_deg = float(header["CRVAL1"])
            dec_deg = float(header["CRVAL2"])
            rotation_deg = float(header.get("CROTA2", header.get("CROTA1", 0.0)))
            pixel_scale_deg = abs(float(header.get("CDELT2", header.get("CDELT1", 0.0))))
        except (KeyError, ValueError) as exc:
            return SolveResult(success=False, message=f"Lösung im Header nicht auswertbar: {exc}")

        if persist_wcs:
            # Header erfolgreich gelesen -> die gelöste Kopie (Pixel-Daten
            # identisch zum Original, nur der Header hat jetzt zusätzlich
            # die WCS-Schlüssel) über die Original-Aufnahme kopieren.
            shutil.copy2(work_path, src)

        return SolveResult(
            success=True,
            ra_hours=(ra_deg / 15.0) % 24.0,
            dec_deg=dec_deg,
            rotation_deg=rotation_deg,
            pixel_scale_arcsec=pixel_scale_deg * 3600.0,
            message="gelöst",
        )
