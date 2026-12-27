"""Transitplaner: Zeiten gegen astropy, Sichtbarkeit und Seite der Montierung"""

from datetime import datetime, timedelta, timezone

import pytest
from astropy import units as u
from astropy.coordinates import EarthLocation, SkyCoord
from astropy.time import Time

from backend.app.astro.transits import SCOPES, Target, find_events, mid_times, noise_mmag, planets_from_exoclock
from backend.app.config import LimitsConfig, SiteConfig
from backend.app.limits import Limits, altaz, sun_radec

SITE = SiteConfig(latitude_deg=50.0, longitude_deg=11.0)
Y0, Y1 = datetime(2027, 1, 1, tzinfo=timezone.utc), datetime(2028, 1, 1, tzinfo=timezone.utc)
HATP32 = Target("HAT-P-32b", 31.0428, 46.6879, 11.2, 29.4, 3.13, 2456819.856194, 2.150008096)


def places(tmp_path, wall=""):
    (tmp_path / "h.txt").write_text(wall or "0 5\n180 5\n359 5\n")
    lim = Limits(LimitsConfig(places={"a": {"label": "A", "horizon": "h.txt"}}), SITE, None, tmp_path)
    lim.select_place("a", save=False)
    return {"a": lim}


@pytest.mark.parametrize("ra,dec", [(31.04, 46.69), (300.2, 22.7), (100.0, 5.0)])
def test_mid_times_match_astropy(ra, dec):
    t = Target("x", ra, dec, 10, 20, 2, 2459000.1234, 3.3)
    loc = EarthLocation.from_geocentric(0, 0, 0, unit="m")
    times = mid_times(t, Y0, Y1)
    assert 109 <= len(times) <= 112
    for w in times[::20]:
        now = Time(w, location=loc)
        bjd = (now.tdb + now.light_travel_time(SkyCoord(ra * u.deg, dec * u.deg), ephemeris="builtin")).jd
        n = (bjd - t.t0) / t.period_d
        assert abs(n - round(n)) * t.period_d * 86400 < 2.0


def test_events_are_dark_and_high(tmp_path):
    ev = find_events([HATP32], places(tmp_path), SITE, Y0, Y1)
    assert ev
    for e in ev:
        assert e.egress - e.ingress == timedelta(hours=3.13)
        for w in (e.start, e.mid, e.end):
            assert altaz(*sun_radec(w), w, SITE)[0] <= -12.0
        assert min(e.altitude) >= 25.0
        assert (e.crossing is not None) == (e.side in ("meridian", "pol"))
        if e.crossing:
            assert e.start <= e.crossing <= e.end


def test_wall_hides_events(tmp_path):
    free = find_events([HATP32], places(tmp_path), SITE, Y0, Y1)
    west = find_events([HATP32], places(tmp_path, "0 5\n179 5\n180 89\n359 89\n"), SITE, Y0, Y1)
    assert len(west) < len(free)
    assert all(e.side == "ost" for e in west)


def test_under_the_pole_is_marked(tmp_path):
    polar = Target("p", 30.0, 80.0, 11, 20, 2.5, 2459000.0, 1.7)
    ev = find_events([polar], places(tmp_path), SITE, Y0, Y1)
    assert {"pol", "meridian", "west", "ost"} == {e.side for e in ev}
    for e in ev:
        if e.side == "pol":  # tiefster Punkt: Höhe = Breite - Poldistanz
            assert altaz(30.0 / 15, 80.0, e.crossing, SITE)[0] == pytest.approx(40.0, abs=0.3)


def test_exoclock_selection_skips_faint_shallow_and_broken():
    good = {
        "name": "A", "ephem_mid_time_format": "BJD_TDB", "ra_j2000": "02:04:10.2", "dec_j2000": "-00:30:00",
        "r_mag": 11.0, "v_mag": 11.2, "depth_r_mmag": 20.0, "duration_hours": 2.0, "ephem_mid_time": 2459000.0,
        "ephem_period": 2.0, "ephem_mid_time_e1": 1e-4, "ephem_period_e1": 1e-7,
    }  # fmt: skip
    data = {"a": good, "b": {**good, "r_mag": 14.0}, "c": {**good, "depth_r_mmag": 5.0}, "d": {**good, "dec_j2000": "?"}, "e": {}}
    (t,) = planets_from_exoclock(data)
    assert t.ra_deg == pytest.approx(31.0425) and t.dec_deg == pytest.approx(-0.5)


def test_noise_falls_with_aperture_and_rises_with_magnitude():
    small, big = SCOPES
    assert noise_mmag(11, big) < noise_mmag(11, small) < noise_mmag(13, small)
