"""Tests für backend/app/platesolve/astap.py mit einem Fake-`astap_cli`
(ein kleines Python-Skript, das sich wie astap_cli verhält: liest -f/-r/-fov,
schreibt bei "Erfolg" die WCS-Lösung in den FITS-Header und liefert den
passenden Exitcode). Kein echtes ASTAP/keine Sterndatenbank nötig.
"""

from __future__ import annotations

import stat
import sys
from pathlib import Path
from textwrap import dedent

import numpy as np
import pytest
from astropy.io import fits

from backend.app.config import CameraSpec, Profile, TelescopeSpec
from backend.app.platesolve import astap


def _write_fake_astap(path: Path, *, exit_code: int = 0, write_solution: bool = True) -> None:
    """Erzeugt ein ausführbares Fake-astap_cli-Skript unter `path`."""
    script = dedent(
        f"""\
        #!/usr/bin/env python3
        import sys
        from astropy.io import fits

        args = sys.argv[1:]
        path = args[args.index("-f") + 1]

        if {write_solution!r}:
            with fits.open(path, mode="update") as hdul:
                hdul[0].header["PLTSOLVD"] = "T"
                hdul[0].header["CRVAL1"] = 83.633083
                hdul[0].header["CRVAL2"] = -5.391111
                hdul[0].header["CDELT1"] = -0.0005
                hdul[0].header["CDELT2"] = 0.0005
                hdul[0].header["CROTA2"] = 1.5
                hdul.flush()

        sys.exit({exit_code!r})
        """
    )
    path.write_text(script)
    path.chmod(path.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)


@pytest.fixture
def sample_fits(tmp_path) -> Path:
    path = tmp_path / "capture.fits"
    header = fits.Header()
    header["GAIN"] = 250
    header["EXPTIME"] = 2.0
    data = np.zeros((32, 32), dtype=np.uint16)
    fits.PrimaryHDU(data=data, header=header).writeto(path)
    return path


def test_solve_success(tmp_path, sample_fits):
    fake = tmp_path / "fake_astap_cli.py"
    _write_fake_astap(fake, exit_code=0, write_solution=True)

    result = astap.solve(str(sample_fits), executable=str(fake), search_radius_deg=60.0)

    assert result.success is True
    assert result.ra_hours == pytest.approx(83.633083 / 15.0)
    assert result.dec_deg == pytest.approx(-5.391111)
    assert result.rotation_deg == pytest.approx(1.5)
    assert result.pixel_scale_arcsec == pytest.approx(0.0005 * 3600.0)

    # Bei Erfolg soll der WCS-Header ins Original übernommen werden, damit
    # die Aufnahme später auch in anderer Software mit bekannter
    # Himmelsposition geöffnet werden kann (siehe astap.py-Moduldoc).
    original_header = fits.getheader(sample_fits)
    assert str(original_header["PLTSOLVD"]).strip().upper() == "T"
    assert original_header["CRVAL1"] == pytest.approx(83.633083)
    # Pixel-Daten müssen dabei unverändert bleiben (Header-Update, kein Neuschrieb der Daten).
    assert original_header["GAIN"] == 250


def test_solve_persist_wcs_can_be_disabled(tmp_path, sample_fits):
    fake = tmp_path / "fake_astap_cli.py"
    _write_fake_astap(fake, exit_code=0, write_solution=True)

    result = astap.solve(str(sample_fits), executable=str(fake), persist_wcs=False)

    assert result.success is True
    original_header = fits.getheader(sample_fits)
    assert "PLTSOLVD" not in original_header


def test_solve_no_solution_found_leaves_original_untouched(tmp_path, sample_fits):
    fake = tmp_path / "fake_astap_cli.py"
    _write_fake_astap(fake, exit_code=1, write_solution=False)

    result = astap.solve(str(sample_fits), executable=str(fake))

    assert result.success is False
    assert "keine Lösung" in result.message
    original_header = fits.getheader(sample_fits)
    assert "PLTSOLVD" not in original_header


def test_solve_executable_not_found(sample_fits):
    result = astap.solve(str(sample_fits), executable="/nicht/vorhanden/astap_cli_xyz")

    assert result.success is False
    assert "nicht gefunden" in result.message


def test_solve_missing_input_file(tmp_path):
    result = astap.solve(str(tmp_path / "does-not-exist.fits"), executable="astap")

    assert result.success is False
    assert "nicht gefunden" in result.message


def test_fov_from_profile_computes_from_telescope_and_camera():
    profile = Profile(
        label="Test",
        telescope=TelescopeSpec(aperture_mm=70, focal_length_mm=420),
        camera=CameraSpec(model="ASI178MM", pixel_size_um=2.4, resolution=[3096, 2080]),
    )
    fov = astap.fov_from_profile(profile)
    assert fov == pytest.approx(0.6799, abs=0.01)


def test_fov_from_profile_none_if_camera_specs_missing():
    profile = Profile(
        label="Test",
        telescope=TelescopeSpec(aperture_mm=70, focal_length_mm=420),
        camera=CameraSpec(model="Unbekannt"),
    )
    assert astap.fov_from_profile(profile) is None
