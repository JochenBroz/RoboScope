"""Aufnahmereihe für Lichtkurven.

Zwei Fäden: Einer nimmt auf und speichert, der andere wertet aus. Fehler in der
Auswertung (Wolken, nicht gelöstes Feld) beenden die Aufnahme nicht, die Bilder
bleiben für eine spätere Auswertung.

Die Reihe endet von selbst, bevor das Ziel hinter die Horizontlinie wandert oder
die Montierung den Meridian erreicht. Vor dem Durchgang unter dem Pol hält sie
zusätzlich die Montierung an: Firmware K4b schwenkt dort sonst ungefragt um 180°.

„Stern festhalten“ gleicht das Wandern zwischen zwei Aufnahmen mit kleinen GoTo
aus. Hilft eine Korrektur zweimal nicht, schaltet es sich ab.
"""

from __future__ import annotations

import csv
import json
import logging
import math
import platform
import queue
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import numpy as np
from astropy.io import fits
from astropy.time import Time
from astropy.wcs import WCS

from backend.app import photometry as ph
from backend.app.astro.coordinates import j2000_to_date
from backend.app.astro.transits import Target, light_time_days, nearest_mid
from backend.app.config import DATA_DIR, SiteConfig, get_config
from backend.app.drivers.mount_exos2 import HandboxStatus
from backend.app.limits import Limits, get_limits, sidereal_hours

logger = logging.getLogger(__name__)

SERIES_DIR = DATA_DIR / "series"
KINDS = ("stern", "dunkel", "flat")
_CROSSING_MARGIN = timedelta(minutes=3)
_FREE_SPACE_RESERVE = 5e9
_SOLVE_TRIES = 3


class SeriesError(RuntimeError):
    """Reihe nicht möglich, Text für den Nutzer"""


@dataclass
class Plan:
    kind: str
    exposure_s: float
    gain: int
    name: str = ""
    ra_hours: float | None = None  # J2000
    dec_deg: float | None = None
    target: Target | None = None
    count: int | None = None
    until: datetime | None = None
    hold: bool = False
    hold_arcsec: float = 8.0


@dataclass
class Frame:
    """Eine ausgewertete Aufnahme"""

    file: str
    jd_utc: float  # Mitte der Belichtung
    bjd_tdb: float
    dx: float = math.nan
    dy: float = math.nan
    hfr: float = math.nan
    sky: float = math.nan
    peak: float = math.nan  # hellstes Pixel des Ziels
    flux: list[float] = field(default_factory=list)  # Ziel, dann Vergleichssterne
    note: str = ""


def planned_end(ra_hours: float, dec_deg: float, start: datetime, limits: Limits, site: SiteConfig) -> tuple[datetime, str]:
    """(Zeit, Grund), bis zu der ein Ziel (J2000) ohne Unterbrechung aufgenommen werden kann"""
    ra, dec = j2000_to_date(ra_hours, dec_deg, Time(start))
    ends = []
    free = limits.free_minutes(ra, dec, start)
    if free is not None:
        ends.append((start + timedelta(minutes=free), "Horizont"))
    ha = (sidereal_hours(start, site.longitude_deg) - ra) % 24.0
    for goal, why in ((24.0, "Meridian"), (12.0, "unter dem Pol")):
        hours = (goal - ha) % 24.0 / 1.0027379
        ends.append((start + timedelta(hours=hours) - _CROSSING_MARGIN, why))
    return min(ends)


class Series:
    def __init__(
        self,
        folder: Path = SERIES_DIR,
        solve: Callable[[str], object] | None = None,
        limits: Callable[[], Limits] = get_limits,
        site: Callable[[], SiteConfig] = lambda: get_config().site,
        settle_s: float = 4.0,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ):
        self.folder, self._solve, self._limits, self._site = folder, solve or _solve_with_astap, limits, site
        self._settle_s, self._now = settle_s, now
        self._lock = threading.Lock()  # Zustand
        self._start_lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self.active = False
        self._clear()

    def _clear(self) -> None:
        self.id: str | None = None
        self.plan: Plan | None = None
        self.started: datetime | None = None
        self.end: datetime | None = None
        self.end_reason = ""
        self.message = ""  # Aufnahme
        self.analysis = ""  # Auswertung
        self.captured = 0
        self.frames: list[Frame] = []
        self.hold_state = ""
        self.corrections = 0
        self.level = math.nan
        self._queue: queue.Queue = queue.Queue()
        self._pending: tuple[float, float, float] | None = None  # (dRA, dDec in Grad, Größe in ″)
        self._ref: dict | None = None
        self._last_shift = ph.Shift()
        self._reason = ""

    # -- Start und Ende -------------------------------------------------------------
    def start(self, plan: Plan, cam, mount) -> None:
        if not self._start_lock.acquire(blocking=False):
            raise SeriesError("Es wird gerade eine Reihe gestartet")
        try:
            if self.active or any(t.is_alive() for t in self._threads):
                raise SeriesError("Es läuft noch eine Reihe")
            self._check(plan, cam, mount)
            end, why = plan.until, "Endzeit"
            now = self._now()
            if plan.kind == "stern":
                limit, limit_why = planned_end(plan.ra_hours, plan.dec_deg, now, self._limits(), self._site())
                if end is None or limit < end:
                    end, why = limit, limit_why
                if end <= now + timedelta(seconds=plan.exposure_s):
                    raise SeriesError(f"Keine Zeit für eine Aufnahme ({why})")
            frames = plan.count or max(1, int((end - now).total_seconds() / plan.exposure_s))
            self.folder.mkdir(parents=True, exist_ok=True)
            free = shutil.disk_usage(self.folder).free
            if free < frames * 13e6 + _FREE_SPACE_RESERVE:
                raise SeriesError(f"Zu wenig Speicherplatz: {frames * 13e6 / 1e9:.0f} GB nötig, {free / 1e9:.0f} GB frei")
            with self._lock:
                self._clear()
                label = "".join(c if c.isalnum() else "-" for c in (plan.name or plan.kind))
                self.id = f"{now:%Y%m%dT%H%M%S}_{label}"
                self.plan, self.started, self.end, self.end_reason = plan, now, end, why
                self.message = "Aufnahme läuft"
                self.hold_state = "wartet auf das erste gelöste Bild" if plan.hold else "aus"
                self.active = True
            self.path().mkdir(parents=True)
            self._write_info()
            self._stop.clear()
            self._threads = [
                threading.Thread(target=self._capture_loop, args=(cam, mount), name="reihe-aufnahme", daemon=True),
                threading.Thread(target=self._analysis_loop, name="reihe-auswertung", daemon=True),
            ]
            for t in self._threads:
                t.start()
        finally:
            self._start_lock.release()

    def _check(self, plan: Plan, cam, mount) -> None:
        if plan.kind not in KINDS:
            raise SeriesError(f"Unbekannte Art: {plan.kind}")
        if not cam.is_connected:
            raise SeriesError("Kamera nicht verbunden")
        if plan.kind != "stern":
            if not plan.count:
                raise SeriesError("Für Dunkelbilder und Flats die Anzahl angeben")
            return
        if plan.ra_hours is None or plan.dec_deg is None:
            raise SeriesError("Ziel fehlt")
        if mount.is_connected and mount.handbox_sync:
            status = mount.query_status()
            if status is None or status.state != HandboxStatus.TRACKING:
                raise SeriesError("Die Montierung führt nicht nach. Erst das Ziel anfahren")
        elif plan.hold:
            raise SeriesError("Stern festhalten geht nur mit verbundener Handbox (Firmware K4b)")

    def stop(self, reason: str = "vom Nutzer beendet") -> None:
        """Beendet nach der laufenden Aufnahme, wartet nicht"""
        with self._lock:
            if self.active and not self._reason:
                self._reason = reason
                self.message = "wird beendet, letzte Aufnahme läuft noch"
        self._stop.set()

    def join(self, timeout: float | None = None) -> None:
        for t in self._threads:
            t.join(timeout)

    def path(self) -> Path:
        return self.folder / self.id

    # -- Aufnehmen ------------------------------------------------------------------
    def _capture_loop(self, cam, mount) -> None:
        plan, before = self.plan, (cam.gain, cam.exposure_s)
        stops, errors, reason = getattr(mount, "stop_count", 0), 0, ""
        awake = _keep_awake()
        try:
            cam.set_gain(plan.gain)
            cam.set_exposure(plan.exposure_s)
            while not self._stop.is_set():
                if plan.count and self.captured >= plan.count:
                    reason = "Anzahl erreicht"
                    break
                if self.end and self._now() + timedelta(seconds=plan.exposure_s) > self.end:
                    reason = self.end_reason
                    break
                if getattr(mount, "stop_count", 0) != stops:
                    reason = "Montierung wurde angehalten oder geparkt"
                    break
                self._correct(mount)
                number = self.captured + 1
                file = self.path() / f"{plan.kind}_{number:04d}.fits"
                try:
                    begun = self._now()
                    data = cam.capture()
                    _write_fits(file, data, begun, plan)
                    errors_before, errors = errors, 0
                except Exception as exc:
                    errors += 1
                    logger.exception("Aufnahme %d fehlgeschlagen", number)
                    with self._lock:
                        self.message = f"Aufnahme fehlgeschlagen ({errors}. Mal): {exc}"
                    if errors >= 3:
                        reason = f"Kamera antwortet nicht: {exc}"
                        break
                    self._stop.wait(1.0)
                    continue
                if errors_before:
                    with self._lock:
                        self.message = self.message if self._reason else "Aufnahme läuft"
                with self._lock:
                    self.captured = number
                    self.level = float(np.median(data[::8, ::8])) / ph.FULL_SCALE
                if plan.kind == "stern":
                    self._queue.put((number, file, begun))
        except Exception as exc:
            logger.exception("Aufnahmereihe abgebrochen")
            reason = f"Fehler: {exc}"
        finally:
            with self._lock:
                self._reason = self._reason or reason or "beendet"
                reason = self._reason
            if reason == "unter dem Pol" and mount.is_connected:
                try:
                    mount.stop()
                except Exception as exc:
                    logger.exception("Anhalten vor dem Durchgang unter dem Pol fehlgeschlagen")
                    reason += f". ANHALTEN FEHLGESCHLAGEN ({exc}): Taste 0 an der Handbox drücken"
            try:
                cam.set_gain(before[0])
                cam.set_exposure(before[1])
            except Exception:
                logger.warning("Kameraeinstellungen nicht zurückgesetzt", exc_info=True)
            if awake is not None:
                awake.terminate()
            self._queue.put(None)
            with self._lock:
                self.active = False
                self.message = f"Reihe beendet: {reason}"
            self._write_info()

    # -- Stern festhalten -------------------------------------------------------------
    def _correct(self, mount) -> None:
        with self._lock:
            pending, self._pending = self._pending, None
        if pending is None:
            return
        dra, ddec, size = pending
        try:
            *_, ra_new, _dec = mount.move_relative(dra, ddec)
        except Exception as exc:
            with self._lock:
                self.hold_state = f"abgeschaltet: {exc}"
            return
        if ra_new is None:
            return  # Position gerade unbekannt, das nächste Bild versucht es wieder
        with self._lock:
            self.corrections += 1
            self._ref["corrected_after"], self._ref["last_error"] = self.captured, size
        self._stop.wait(self._settle_s)

    def _plan_correction(self, number: int, dx: float, dy: float) -> None:
        """Aus der Verschiebung des Ziels (Pixel) die Korrektur in RA/Dec bestimmen"""
        plan, ref = self.plan, self._ref
        if not plan.hold or self.hold_state.startswith("abgeschaltet") or number <= ref["corrected_after"]:
            return
        east, north = ref["to_sky"] @ (dx, dy)  # Bogensekunden
        size = math.hypot(east, north)
        if ref["last_error"] is not None:  # erstes Bild nach einer Korrektur
            ref["failed"] = ref["failed"] + 1 if size > max(0.5 * ref["last_error"], plan.hold_arcsec) else 0
            ref["last_error"] = None
            if ref["failed"] >= 2:
                with self._lock:
                    self.hold_state = "abgeschaltet: Korrekturen helfen nicht (Spiel, Klemme, Kabel?)"
                return
        if size < plan.hold_arcsec:
            return
        if size > 180.0:
            with self._lock:
                self.hold_state = f"abgeschaltet: Stern ist {size:.0f}″ weggelaufen, neu zentrieren"
            return
        with self._lock:
            self._pending = (east / 3600.0 / math.cos(math.radians(plan.dec_deg)), north / 3600.0, size)

    # -- Auswerten --------------------------------------------------------------------
    def _analysis_loop(self) -> None:
        tries = 0
        waiting: list = []
        while (item := self._queue.get()) is not None:
            number, file, begun = item
            try:
                if self._ref is None:
                    waiting.append(item)
                    if tries >= _SOLVE_TRIES or (tries and len(waiting) % 5):
                        continue
                    tries += 1
                    if not self._set_reference(file):
                        continue
                    with self._lock:
                        self.hold_state = "aktiv" if self.plan.hold else "aus"
                    for old in waiting:
                        self._analyse(*old)
                    waiting = []
                else:
                    self._analyse(number, file, begun)
                self._write_tables()
            except Exception as exc:
                logger.exception("Auswertung von %s fehlgeschlagen", file.name)
                with self._lock:
                    self.analysis = f"Auswertung von {file.name} fehlgeschlagen: {exc}"
        self._write_info()

    def _set_reference(self, file: Path) -> bool:
        plan = self.plan
        with self._lock:
            self.analysis = "Feld wird gelöst (bis zu 7 Minuten)"
        result = self._solve(str(file))

        def failed(text: str) -> bool:
            with self._lock:
                self.analysis = f"{text}. Bilder werden gespeichert, noch ohne Lichtkurve"
            return False

        if not result.success:
            return failed(f"Feld nicht gelöst: {result.message}")
        with fits.open(file) as hdu:
            img, wcs = ph.remove_hot_pixels(hdu[0].data), WCS(hdu[0].header)
        x, y = (float(v) for v in wcs.all_world2pix(plan.ra_hours * 15.0, plan.dec_deg, 0))
        stars = ph.find_stars(img)
        near = [s for s in stars if math.hypot(s.x - x, s.y - y) < 12.0]
        if not (0 <= x < img.shape[1] and 0 <= y < img.shape[0]):
            return failed("Das Ziel liegt nicht im Bild")
        if not near:
            return failed("Am Ort des Ziels ist kein Stern zu sehen")
        star = min(near, key=lambda s: math.hypot(s.x - x, s.y - y))
        radius = ph.aperture_radius(stars)
        comps = ph.choose_comparisons(stars, (star.x, star.y), star.flux, img.shape, radius)
        if not comps:
            return failed("Keine geeigneten Vergleichssterne im Bild")
        scale = math.cos(math.radians(plan.dec_deg)) * 3600.0
        base = np.array(wcs.all_pix2world(star.x, star.y, 0), float)
        columns = []
        for step in ((50.0, 0.0), (0.0, 50.0)):
            d = np.array(wcs.all_pix2world(star.x + step[0], star.y + step[1], 0), float) - base
            d[0] = (d[0] + 180.0) % 360.0 - 180.0
            columns.append((d[0] * scale / 50.0, d[1] * 3600.0 / 50.0))
        self._ref = {
            "file": file.name, "radius": radius, "to_sky": np.array(columns).T, "last_error": None, "failed": 0, "corrected_after": 0,
            "stars": np.array([(s.x, s.y) for s in stars]), "points": np.array([(star.x, star.y), *[(s.x, s.y) for s in comps]]),
        }  # fmt: skip
        with self._lock:
            self.analysis = f"{len(comps)} Vergleichssterne gefunden"
        return True

    def _analyse(self, number: int, file: Path, begun: datetime) -> None:
        plan, ref = self.plan, self._ref
        jd = Time(begun + timedelta(seconds=plan.exposure_s / 2)).jd
        tdb = Time(jd, format="jd", scale="utc").tdb.jd
        frame = Frame(file.name, jd, tdb + float(light_time_days(plan.ra_hours * 15.0, plan.dec_deg, np.array([tdb]))[0]))
        img = ph.remove_hot_pixels(fits.getdata(file))
        stars = ph.find_stars(img)
        shift = ph.find_shift(ref["stars"], np.array([(s.x, s.y) for s in stars]), self._last_shift) if len(stars) >= 4 else None
        frame.flux = [math.nan] * len(ref["points"])
        if shift is None:
            frame.note = "Sterne nicht wiedergefunden"
        else:
            self._last_shift = shift
            points = shift.apply(ref["points"])
            measured = [ph.aperture_flux(img, *p, ref["radius"]) for p in points]
            frame.flux = [m[0] for m in measured]
            frame.sky, frame.peak = measured[0][1], measured[0][2]
            frame.dx, frame.dy = (float(v) for v in points[0] - ref["points"][0])
            frame.hfr = float(np.median([s.hfr for s in stars[:40]]))
            if frame.peak > ph.SATURATED:
                frame.note = "Ziel gesättigt"
            self._plan_correction(number, frame.dx, frame.dy)
        with self._lock:
            self.frames.append(frame)

    # -- Ergebnis ---------------------------------------------------------------------
    def curve(self) -> dict:
        with self._lock:
            frames, plan = list(self.frames), self.plan
        return build_curve(frames, plan.target if plan else None, plan.exposure_s if plan else 0.0)

    def status(self) -> dict:
        with self._lock:
            p, last = self.plan, self.frames[-1] if self.frames else None
            return {
                "active": self.active, "id": self.id, "message": self.message, "analysis": self.analysis, "captured": self.captured, "analysed": len(self.frames),
                "kind": p.kind if p else None, "name": p.name if p else "", "exposure_s": p.exposure_s if p else None, "gain": p.gain if p else None,
                "count": p.count if p else None, "started": self.started, "end": self.end, "end_reason": self.end_reason,
                "background_percent": None if math.isnan(self.level) else round(100 * self.level, 1),
                "hold": self.hold_state, "corrections": self.corrections, "folder": str(self.path()) if self.id else None,
                "last": last and {
                    "file": last.file, "dx": _num(last.dx), "dy": _num(last.dy), "hfr": _num(last.hfr),
                    "target_peak_percent": _num(100 * last.peak / ph.FULL_SCALE), "note": last.note,
                },
            }  # fmt: skip

    def _write_info(self) -> None:
        p = self.plan
        info = {
            "id": self.id, "art": p.kind, "ziel": p.name, "ra_h_j2000": p.ra_hours, "dec_grad_j2000": p.dec_deg, "belichtung_s": p.exposure_s,
            "gain": p.gain, "beginn_utc": self.started.isoformat(), "aufnahmen": self.captured, "ende": self._reason, "korrekturen": self.corrections,
        }  # fmt: skip
        (self.path() / "info.json").write_text(json.dumps(info, ensure_ascii=False, indent=1))

    def _write_tables(self) -> None:
        with self._lock:
            frames = list(self.frames)
        if not frames:
            return
        data = self.curve()
        with _replace(self.path() / "messung.csv") as f:
            out = csv.writer(f)
            k = len(frames[0].flux) - 1
            out.writerow(["datei", "jd_utc", "bjd_tdb", "dx_px", "dy_px", "hfr_px", "himmel", "spitze", "ziel", *[f"v{i + 1}" for i in range(k)], "hinweis"])
            for r in frames:
                out.writerow([r.file, f"{r.jd_utc:.6f}", f"{r.bjd_tdb:.6f}", *[f"{v:.2f}" for v in (r.dx, r.dy, r.hfr, r.sky, r.peak, *r.flux)], r.note])
        with _replace(self.path() / "lichtkurve.csv") as f:
            out = csv.writer(f)
            out.writerow(["bjd_tdb", "helligkeit", "durchsicht"])
            for r, v, c in zip(frames, data["relative"], data["transparency"]):
                if v is not None:
                    out.writerow([f"{r.bjd_tdb:.6f}", f"{v:.5f}", f"{c:.3f}"])


def build_curve(frames: list[Frame], target: Target | None, exposure_s: float) -> dict:
    """Lichtkurve für die Anzeige, Zeiten in UTC"""
    if not frames:
        return {"times": [], "relative": [], "transparency": [], "binned": [], "events": [], "comparisons": 0, "scatter_mmag": None, "scatter_2min_mmag": None}
    jd = np.array([f.jd_utc for f in frames])
    flux = np.array([f.flux for f in frames], float)
    saturated = np.array([f.note == "Ziel gesättigt" for f in frames])
    c = ph.light_curve(np.where(saturated, np.nan, flux[:, 0]), flux[:, 1:])
    events = []
    if target is not None:
        mid = nearest_mid(target, _utc(float(np.median(jd))))
        if target.kind == "planet":
            half = timedelta(hours=target.duration_h / 2)
            events = [{"label": "Eintritt", "time": mid - half}, {"label": "Mitte", "time": mid}, {"label": "Austritt", "time": mid + half}]
        else:
            events = [{"label": "Minimum", "time": mid}]
    if len(events) == 3:  # 100 % ist die Helligkeit außerhalb des erwarteten Transits
        first, last = (Time(e["time"]).jd for e in (events[0], events[2]))
        outside = c.relative[((jd < first) | (jd > last)) & np.isfinite(c.relative)]
        if len(outside) >= 10:
            c.relative = c.relative / np.median(outside)
    minutes = max(2.0, 2.0 * exposure_s / 60.0)
    t, v, n = ph.binned(jd, c.relative, minutes)
    full = n >= 0.6 * n.max() if len(n) else np.array([], bool)
    return {
        "times": [_utc(x) for x in jd], "relative": [_num(x, 5) for x in c.relative], "transparency": [_num(x, 3) for x in c.transparency],
        "binned": [{"time": _utc(a), "relative": round(float(b), 5)} for a, b in zip(t[full], v[full])], "bin_minutes": minutes,
        "events": events, "comparisons": int(c.used.sum()), "scatter_mmag": _num(ph.scatter_mmag(c.relative)), "scatter_2min_mmag": _num(ph.scatter_mmag(v[full])),
    }  # fmt: skip


def _utc(jd: float) -> datetime:
    return datetime(2000, 1, 1, 12, tzinfo=timezone.utc) + timedelta(days=jd - 2451545.0)


def _num(x: float | None, digits: int = 2) -> float | None:
    return None if x is None or not math.isfinite(x) else round(float(x), digits)


class _replace:
    """Datei erst vollständig schreiben, dann austauschen"""

    def __init__(self, path: Path):
        self.path, self.tmp = path, path.with_suffix(".neu")

    def __enter__(self):
        self.file = open(self.tmp, "w", newline="")
        return self.file

    def __exit__(self, kind, *_):
        self.file.close()
        if kind is None:
            self.tmp.replace(self.path)


def _write_fits(path: Path, data: np.ndarray, begun: datetime, plan: Plan) -> None:
    h = fits.Header()
    h["DATE-OBS"] = (begun.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3], "Beginn der Belichtung, UTC")
    h["TIMESYS"] = "UTC"
    h["EXPTIME"] = (plan.exposure_s, "s")
    h["GAIN"] = plan.gain
    h["IMAGETYP"] = {"stern": "Light Frame", "dunkel": "Dark Frame", "flat": "Flat Frame"}[plan.kind]
    if plan.kind == "stern":
        h["OBJECT"] = plan.name.encode("ascii", "replace").decode()
        h["OBJCTRA"] = (plan.ra_hours * 15.0, "Ziel, Grad, J2000")
        h["OBJCTDEC"] = (plan.dec_deg, "Ziel, Grad, J2000")
    fits.PrimaryHDU(data=data, header=h).writeto(path, overwrite=True)


def _solve_with_astap(path: str):
    from backend.app.platesolve import astap

    cfg = get_config()
    return astap.solve(
        path, executable=cfg.platesolve.executable, search_radius_deg=cfg.platesolve.search_radius_deg,
        fov_deg=astap.fov_from_profile(cfg.active), timeout_s=cfg.platesolve.timeout_s,
    )  # fmt: skip


def _keep_awake() -> subprocess.Popen | None:
    """Der Mac soll während der Reihe nicht einschlafen (Deckel muss offen bleiben)"""
    if platform.system() != "Darwin":
        return None
    try:
        return subprocess.Popen(["caffeinate", "-i"])
    except OSError:
        return None


_series: Series | None = None
_create_lock = threading.Lock()


def get_series() -> Series:
    global _series
    with _create_lock:
        if _series is None:
            _series = Series()
        return _series
