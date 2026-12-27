#!/usr/bin/env python3
"""RoboScope von der Kommandozeile. Aufruf im Ordner RoboScope:

    uv run python .claude/skills/roboscope/scripts/rs.py BEFEHL …

  zustand                       Server, Montierung, Kamera, Platz, Sonne
  verbinden | trennen           Montierung und Kamera
  uhr --stellen                 Datum, Uhrzeit, Standort an die Handbox senden (nur in Grundstellung)
  uhr --an-der-handbox-geprueft Nutzer hat sie abgelesen, weil sie nicht messbar sind
  platz [KENNUNG]               Beobachtungsplatz zeigen oder wählen
  plan [--um HH:MM]             lohnende Ziele, die am Platz frei stehen (ohne Bewegung)
  pruefen ZIEL [--um HH:MM]     ein Ziel prüfen (ohne Bewegung)
  anfahren ZIEL                 GoTo, wartet auf das Ende
  zentrieren ZIEL               Bild, Lösung, Sync, GoTo bis zur Toleranz (dauert Minuten)
  bild [--s SEK] [--gain G] [--n ANZAHL]     Aufnahme mit Messwerten und Vorschau
  transite [--tage 14] [--alle]  sichtbare Transite aus dem Jahresplan (ohne Bewegung)
  reihe ZIEL [--s 30] [--gain 0] [--bis HH:MM | --n ANZAHL] [--halten]   Aufnahmereihe mit Lichtkurve
  reihe --dunkel|--flat --n ANZAHL [--s SEK] [--gain G]
  reihe-zustand | reihe-ende
  stop | parken
  tagbetrieb --deckel-ist-drauf | tagbetrieb --aus

ZIEL ist ein Name ("M 13", "Vega") oder "RA_STUNDEN,DEC_GRAD" in J2000. Ziele aus der
eigenen Liste gehen ohne Internet. Rückgabe 1 bei Fehlern, die Meldung nennt den Grund.
"""
import argparse, json, os, sys, tempfile, urllib.error, urllib.request
from datetime import datetime, timedelta
from pathlib import Path

WURZEL = Path(__file__).resolve().parents[4]
URL = os.environ.get("ROBOSCOPE_URL", "http://127.0.0.1:8000")
# Name: RA h, Dec Grad (J2000), Größe in Bogenminuten, Beschreibung. Bildfeld rund 61' x 41'.
OBJEKTE = {
    "M 1": (5.5755, 22.017, 6, "Krebsnebel"), "M 2": (21.5575, -0.823, 13, "Kugelhaufen"),
    "M 3": (13.7032, 28.377, 18, "Kugelhaufen"), "M 5": (15.3093, 2.081, 20, "Kugelhaufen"),
    "M 8": (18.0603, -24.387, 60, "Lagunennebel"), "M 11": (18.8518, -6.27, 14, "Wildentenhaufen"),
    "M 13": (16.6949, 36.461, 20, "Kugelhaufen im Herkules"), "M 15": (21.4995, 12.167, 18, "Kugelhaufen"),
    "M 16": (18.3133, -13.807, 30, "Adlernebel"), "M 17": (18.3464, -16.177, 20, "Omeganebel"),
    "M 27": (19.9934, 22.721, 8, "Hantelnebel"), "M 31": (0.7123, 41.269, 190, "Andromedagalaxie, größer als das Bildfeld"),
    "M 33": (1.5641, 30.66, 70, "Dreiecksgalaxie"), "M 34": (2.702, 42.76, 35, "Sternhaufen"),
    "M 35": (6.148, 24.34, 28, "Sternhaufen"), "M 36": (5.605, 34.14, 12, "Sternhaufen"),
    "M 37": (5.872, 32.55, 24, "Sternhaufen"), "M 38": (5.478, 35.85, 21, "Sternhaufen"),
    "M 42": (5.5881, -5.391, 65, "Orionnebel"), "M 44": (8.673, 19.67, 95, "Krippe"),
    "M 45": (3.7912, 24.105, 110, "Plejaden, größer als das Bildfeld"), "M 51": (13.4979, 47.195, 11, "Strudelgalaxie"),
    "M 52": (23.413, 61.59, 13, "Sternhaufen"), "M 57": (18.8931, 33.029, 2, "Ringnebel, klein"),
    "M 63": (13.2637, 42.029, 12, "Galaxie"), "M 64": (12.9455, 21.683, 10, "Galaxie"),
    "M 65": (11.3155, 13.092, 40, "Galaxien im Löwen, mit M 66 und NGC 3628"), "M 67": (8.855, 11.81, 30, "Sternhaufen"),
    "M 76": (1.7055, 51.575, 3, "Kleiner Hantelnebel"), "M 81": (9.9259, 69.065, 40, "Galaxie, mit M 82 im Feld"),
    "M 92": (17.2854, 43.136, 14, "Kugelhaufen"), "M 97": (11.2466, 55.019, 3, "Eulennebel"),
    "M 101": (14.0535, 54.349, 29, "Galaxie"), "M 103": (1.556, 60.65, 6, "Sternhaufen"),
    "NGC 457": (1.3265, 58.287, 13, "Eulenhaufen"), "NGC 869": (2.35, 57.13, 60, "Doppelhaufen h und chi Persei"),
    "NGC 2244": (6.532, 4.94, 80, "Rosettennebel"), "NGC 6992": (20.94, 31.72, 60, "Schleiernebel, Ostteil"),
    "NGC 7000": (20.98, 44.33, 120, "Nordamerikanebel, Ausschnitt"), "NGC 7331": (22.6178, 34.416, 10, "Galaxie"),
    "NGC 7789": (23.957, 56.71, 25, "Sternhaufen"),
}
STERNE = {
    "Vega": (18.61565, 38.7837), "Deneb": (20.69053, 45.2803), "Altair": (19.84639, 8.8683), "Arktur": (14.26102, 19.1824),
    "Arcturus": (14.26102, 19.1824), "Capella": (5.27816, 45.998), "Aldebaran": (4.59868, 16.5093), "Alpheratz": (0.13979, 29.0904),
    "Mirfak": (3.40538, 49.8612), "Castor": (7.57666, 31.8883), "Procyon": (7.65503, 5.225), "Regulus": (10.13953, 11.9672),
    "Beteigeuze": (5.91953, 7.4071), "Rigel": (5.2423, -8.2016), "Sirius": (6.75248, -16.7161), "Spica": (13.41988, -11.1613),
    "Albireo": (19.51202, 27.9597), "Rasalhague": (17.58224, 12.56), "Denebola": (11.81766, 14.5721), "Mizar": (13.39876, 54.9254),
}


class Fehler(Exception):
    pass


def api(weg, daten=None, post=False, dauer=30):
    kopf = {"Content-Type": "application/json"} if daten is not None else {}
    inhalt = json.dumps(daten).encode() if daten is not None else (b"" if post else None)
    try:
        with urllib.request.urlopen(urllib.request.Request(URL + "/api" + weg, data=inhalt, headers=kopf), timeout=dauer) as r:
            roh = r.read()
            return json.loads(roh) if "json" in r.headers.get("content-type", "") else roh
    except urllib.error.HTTPError as e:
        text = e.read().decode(errors="replace")
        try:
            text = json.loads(text)["detail"]
        except Exception:
            pass
        raise Fehler(text) from None
    except urllib.error.URLError as e:
        raise Fehler(f"RoboScope-Server unter {URL} nicht erreichbar ({e.reason})") from None
    except TimeoutError:
        if weg == "/limits/check":
            raise Fehler("Der Suchdienst für Objektnamen antwortet nicht. Es wurde nichts bewegt. Ziel als RA_STUNDEN,DEC_GRAD angeben") from None
        raise Fehler(f"Keine Antwort nach {dauer} s. Der Ablauf im Server kann noch laufen: zustand ansehen, im Zweifel stop") from None


def schluessel(name):
    return name.lower().replace(" ", "").replace("messier", "m")


BEKANNT = {schluessel(k): v[:2] for k, v in {**OBJEKTE, **STERNE}.items()}


def ziel(text):
    if "," in text:
        try:
            ra, de = map(float, text.split(","))
        except ValueError:
            raise Fehler(f"'{text}' ist weder ein Name noch RA_STUNDEN,DEC_GRAD") from None
        return {"ra_hours": ra, "dec_deg": de}
    if schluessel(text) in BEKANNT:
        ra, de = BEKANNT[schluessel(text)]
        return {"ra_hours": ra, "dec_deg": de}
    return {"name": text}


def fahrziel(text):
    """Wie ziel(), aber Namen vorher auflösen: Sonst könnte eine Fahrt nach langer Suche verspätet beginnen."""
    z = ziel(text)
    if "name" not in z:
        return z
    r = api("/limits/check", z, dauer=45)
    return {"ra_hours": r["ra_hours"], "dec_deg": r["dec_deg"]}


def zeitpunkt(um):
    """HH:MM Ortszeit, das nächste Mal, dass es so spät ist"""
    if not um:
        return None
    try:
        h, m = map(int, um.split(":"))
        jetzt = datetime.now().astimezone()
        t = jetzt.replace(hour=h, minute=m, second=0, microsecond=0)
    except ValueError:
        raise Fehler(f"Uhrzeit '{um}' nicht im Format HH:MM") from None
    if t < jetzt - timedelta(minutes=1):
        t = (t.replace(tzinfo=None) + timedelta(days=1)).astimezone()
    return t


def meridian_text(r):
    m = r["meridian_minutes"]
    return "" if m is None else f"Meridian in {int(m // 60)} h {int(m % 60):02d} min"


def dauer_text(minuten):
    return "" if minuten is None else "über 12 h sichtbar" if minuten >= 720 else f"noch {int(minuten // 60)} h {int(minuten % 60):02d} min sichtbar"


def zustand():
    m, k, g = api("/mount/status"), api("/camera/status"), api("/limits")
    lage = "getrennt" if not m["connected"] else "verbunden, aber ohne Positionsmeldung (Handbox aus?)" if m["ra_hours"] is None else \
        f"verbunden, RA {m['ra_hours']:.4f} h, DEC {m['dec_deg']:.3f}° (Datum von heute)"
    print("Montierung:", lage)
    if m["connected"]:
        print("Ausrichtung:", "durch die Handbox (K4b)" if m["handbox_sync"] else "KEINE K4b-Firmware erkannt")
        if m["clock_text"]:
            print(m["clock_text"] + (". Fahren GESPERRT" if m["clock_state"] in ("wrong", "unknown") else ""))
    print("Kamera:", f"verbunden, Gain {k['gain']}, {k['exposure_s']} s" if k["connected"] else "getrennt")
    print("Platz:", g["places"].get(g["place"], "nicht gewählt") if g["places"] else "keine Plätze eingerichtet",
          "| wählbar:", ", ".join(g["places"]))
    sonne = f"{g['sun_altitude_deg']:.0f}° hoch"
    if g["sun_up"]:
        bis = g["daytime_released_until"]
        sonne += ", Fahren " + (f"mit Deckel frei bis {datetime.fromisoformat(bis).astimezone():%H:%M}" if bis else "GESPERRT")
    elif g["sun_altitude_deg"] > -12:
        sonne += ", noch nicht dunkel"
    print("Sonne:", sonne)


def pruefen(text, um):
    t = zeitpunkt(um)
    r = api("/limits/check", {**ziel(text), **({"at": t.isoformat()} if t else {})})
    print(f"{text}{f' um {t:%H:%M}' if t else ''}: {r['altitude_deg']:.1f}° hoch, Azimut {r['azimuth_deg']:.0f}°.",
          "Frei, " + ", ".join(filter(None, (dauer_text(r["free_minutes"]), meridian_text(r)))) if r["allowed"] else "GESPERRT: " + r["reason"])


def plan(um):
    t, zeilen, gesperrt = zeitpunkt(um), [], []
    g = api("/limits")
    if g["places"] and not g["place"]:
        raise Fehler("Erst den Beobachtungsplatz wählen: platz KENNUNG")
    for name, (ra, de, groesse, art) in OBJEKTE.items():
        r = api("/limits/check", {"ra_hours": ra, "dec_deg": de, **({"at": t.isoformat()} if t else {})})
        if r["allowed"]:
            zeilen.append((r["altitude_deg"], name, r, groesse, art))
        elif "Sonne" in r["reason"] and not gesperrt:
            gesperrt.append(r["reason"])
    print(f"Platz: {g['places'].get(g['place'], '-')}, Zeit: {(t or datetime.now()):%d.%m. %H:%M}")
    if gesperrt:
        print("Hinweis:", gesperrt[0], "(für den Abend mit --um HH:MM planen)")
    for h, name, r, groesse, art in sorted(zeilen, reverse=True):
        seite = "West" if r["azimuth_deg"] > 180 else "Ost"
        print(f"{name:9s} {h:3.0f}° hoch, {seite:4s} {dauer_text(r['free_minutes']):25s} {groesse:3d}'  {art}{', ' * bool(meridian_text(r))}{meridian_text(r)}")
    print(len(zeilen), "Ziele frei")


def messwerte(kennung, datei):
    """Helligkeit und Sterndurchmesser aus dem Rohbild"""
    import numpy as np
    from astropy.io import fits

    a = fits.getdata(datei).astype(np.float32)
    h, w = a.shape
    grund = float(np.median(a))
    streu = 1.4826 * float(np.median(np.abs(a - grund))) + 1.0
    satt = 100.0 * float((a >= 65000).mean())
    b = a[: h // 4 * 4, : w // 4 * 4].reshape(h // 4, 4, w // 4, 4).mean((1, 3))      # 4x4: gegen heiße Pixel
    bs = 1.4826 * float(np.median(np.abs(b - np.median(b)))) + 0.5
    mitte = b[1:-1, 1:-1]
    nachbar = np.max([b[1 + dy : b.shape[0] - 1 + dy, 1 + dx : b.shape[1] - 1 + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx], axis=0)
    ys, xs = np.where((mitte >= nachbar) & (mitte > np.median(b) + 8 * bs))
    folge = np.argsort(-mitte[ys, xs])[:300]
    durchmesser = []
    r = 14
    gy, gx = np.mgrid[-r : r + 1, -r : r + 1]
    for i in folge:
        y, x = int(ys[i] + 1) * 4 + 2, int(xs[i] + 1) * 4 + 2
        if not (r < y < h - r - 1 and r < x < w - r - 1):
            continue
        s = a[y - r : y + r + 1, x - r : x + r + 1]
        if s.max() >= 65000:
            continue
        s = np.clip(s - np.median(s) - 2 * streu, 0, None)
        summe = s.sum()
        if summe <= 0:
            continue
        cy, cx = (s * gy).sum() / summe, (s * gx).sum() / summe
        d = np.hypot(gy - cy, gx - cx).ravel()
        o = np.argsort(d)
        durchmesser.append(2 * d[o][np.searchsorted(np.cumsum(s.ravel()[o]), summe / 2)])      # halbes Licht
        if len(durchmesser) >= 60:
            break
    text = f"Hintergrund {grund / 655.35:.0f} % der Vollaussteuerung, gesättigt {satt:.2f} %, Lichtpunkte {len(ys)}"
    if len(durchmesser) >= 3:
        text += f", mittlerer Sterndurchmesser {np.median(durchmesser):.1f} Pixel"
    return text


def bild(sekunden, gain, anzahl):
    werte = {k: v for k, v in (("exposure_s", sekunden), ("gain", gain)) if v is not None}
    k = api("/camera/settings", werte) if werte else api("/camera/status")
    for _ in range(anzahl):
        c = api("/camera/capture", post=True, dauer=k["exposure_s"] + 60)
        ordner = Path(tempfile.gettempdir()) / "roboscope"
        ordner.mkdir(exist_ok=True)
        roh, vorschau = ordner / "letztes.fits", ordner / f"{c['id']}.png"
        roh.write_bytes(api(f"/camera/captures/{c['id']}/fits"))
        klein(api(f"/camera/captures/{c['id']}/preview"), vorschau)
        print(f"Aufnahme {c['id']}: {c['exposure_s']} s, Gain {c['gain']}. {messwerte(c['id'], roh)}\n  Vorschau: {vorschau}", flush=True)
        roh.unlink()


def klein(png, datei):
    import io

    from PIL import Image

    b = Image.open(io.BytesIO(png))
    b.thumbnail((1600, 1600))
    b.save(datei)


def anfahren(text):
    r = api("/goto/target", fahrziel(text), dauer=330)
    print(f"{text} erreicht, Montierung führt nach." if r["handbox_sync"] else f"{text}: GoTo gesendet.")


def zentrieren(text):
    r = api("/goto/center", fahrziel(text), dauer=1800)
    for s in r["steps"]:
        print(f"Versuch {s['iteration']}: {s['residual_arcsec']:.0f}\" daneben, Sync {'übernommen' if s['sync_accepted'] else 'NICHT übernommen'}, Aufnahme {s['capture_id']}")
    print(("Zentriert. " if r["converged"] else "NICHT zentriert. ") + r["message"])
    return 0 if r["converged"] else 1


def transite(tage, alle):
    import csv

    heute = datetime.now() - timedelta(hours=12)
    dateien = [WURZEL / "data" / "plan" / f"transite_{j}.csv" for j in (heute.year, heute.year + 1)]
    if not any(d.exists() for d in dateien):
        raise Fehler(f"Kein Plan vorhanden. Anlegen: uv run python scripts/transitplan.py {heute.year}")
    for d in dateien:
        for r in csv.DictReader(d.open()) if d.exists() else ():
            tag = datetime.fromisoformat(r["Datum"])
            if heute.date() <= tag.date() <= (heute + timedelta(days=tage)).date() and (alle or r["Bewertung"] == "3"):
                print(f"{r['Nacht']} {r['Ziel']:<12} {r['mag']} mag, {r['Tiefe']} mmag, Aufnahme {r['Aufnahme ab']} bis {r['Ende']}, Mitte {r['Mitte']}, "
                      f"Höhe {r['Hoehe']}°, {r['Seite']}, {r['Platz']}, Mond {r['Mond']}")


def reihe(a, name):
    if a.dunkel or a.flat:
        if name or not a.n:
            raise Fehler("Dunkelbilder und Flats ohne Ziel, aber mit --n ANZAHL")
        daten = {"kind": "dunkel" if a.dunkel else "flat"}
    else:
        if not name:
            raise Fehler("Ziel fehlt")
        z = ziel(name)
        daten = {"kind": "stern", "name": name if "name" in z else "", "hold": a.halten, **{k: v for k, v in z.items() if k != "name"}}
        daten["name"] = daten["name"] or name
        if a.bis:
            daten["until"] = zeitpunkt(a.bis).isoformat()
    daten.update(exposure_s=a.s, gain=a.gain, **({"count": a.n} if a.n else {}))
    api("/series/start", daten, dauer=60)
    reihe_zustand()


def reihe_zustand():
    s = api("/series/status")
    if not s["id"]:
        return print("Seit dem Start des Servers lief keine Reihe.")
    print(f"{s['name'] or s['kind']}: {s['message']}. {s['captured']}{' von ' + str(s['count']) if s['count'] else ''} Aufnahmen, {s['exposure_s']} s, Gain {s['gain']}")
    if s["active"] and s["end"]:
        print(f"Ende spätestens {datetime.fromisoformat(s['end']).astimezone():%H:%M} ({s['end_reason']})")
    if s["background_percent"] is not None:
        print(f"Himmel {s['background_percent']} % der Vollaussteuerung")
    if s["analysis"]:
        print("Auswertung:", s["analysis"])
    if s["hold"] != "aus":
        print(f"Stern festhalten: {s['hold']}, {s['corrections']} Korrekturen")
    if s["last"]:
        l, c = s["last"], api("/series/curve")
        w = [f"Ziel hellstes Pixel {l['target_peak_percent']:.0f} %"] if l["target_peak_percent"] is not None else []
        w += [f"verschoben um {l['dx']:.0f}/{l['dy']:.0f} Pixel"] if l["dx"] is not None else []
        print(f"Letztes Bild: {', '.join(w + [l['note']] if l['note'] else w)}")
        t = f"Lichtkurve: {len(c['binned'])} Mittel über {c['bin_minutes']:.0f} min, {c['comparisons']} Vergleichssterne"
        if c["scatter_2min_mmag"] is not None:
            t += f", Streuung {c['scatter_2min_mmag']:.1f} mmag"
        print(t + "".join(f", {e['label']} {datetime.fromisoformat(e['time']).astimezone():%H:%M}" for e in c["events"]))
    print("Ordner:", s["folder"])


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="b", required=True)
    for n in ("zustand", "verbinden", "trennen", "stop", "parken", "reihe-zustand", "reihe-ende"):
        s.add_parser(n)
    s.add_parser("platz").add_argument("kennung", nargs="?")
    s.add_parser("plan").add_argument("--um")
    for n in ("pruefen", "anfahren", "zentrieren"):
        q = s.add_parser(n)
        q.add_argument("ziel", nargs="+")
        if n == "pruefen":
            q.add_argument("--um")
    q = s.add_parser("bild")
    q.add_argument("--s", type=float), q.add_argument("--gain", type=int), q.add_argument("--n", type=int, default=1)
    q = s.add_parser("transite")
    q.add_argument("--tage", type=int, default=14), q.add_argument("--alle", action="store_true")
    q = s.add_parser("reihe")
    q.add_argument("ziel", nargs="*"), q.add_argument("--s", type=float, default=30.0), q.add_argument("--gain", type=int, default=0)
    q.add_argument("--n", type=int), q.add_argument("--bis"), q.add_argument("--halten", action="store_true")
    q.add_argument("--dunkel", action="store_true"), q.add_argument("--flat", action="store_true")
    q = s.add_parser("uhr").add_mutually_exclusive_group(required=True)
    q.add_argument("--stellen", action="store_true"), q.add_argument("--an-der-handbox-geprueft", action="store_true")
    q = s.add_parser("tagbetrieb").add_mutually_exclusive_group(required=True)
    q.add_argument("--deckel-ist-drauf", action="store_true"), q.add_argument("--aus", action="store_true")
    a = p.parse_args()
    name = " ".join(getattr(a, "ziel", []))
    try:
        if a.b == "zustand":
            zustand()
        elif a.b == "verbinden":
            fehler = []
            for was, weg in (("Montierung", "/mount/connect"), ("Kamera", "/camera/connect")):
                try:
                    api(weg, post=True, dauer=40)
                except Fehler as e:
                    fehler.append(f"{was}: {e}")
            zustand()
            if fehler:
                raise Fehler("; ".join(fehler))
        elif a.b == "trennen":
            api("/camera/disconnect", post=True), api("/mount/disconnect", post=True), zustand()
        elif a.b == "uhr":
            api("/mount/clock/" + ("set" if a.stellen else "confirm"), post=True, dauer=90), zustand()
        elif a.b == "platz":
            if a.kennung:
                api("/limits/place", {"place": a.kennung})
            zustand()
        elif a.b == "plan":
            plan(a.um)
        elif a.b == "pruefen":
            pruefen(name, a.um)
        elif a.b == "anfahren":
            anfahren(name)
        elif a.b == "zentrieren":
            return zentrieren(name)
        elif a.b == "bild":
            bild(a.s, a.gain, a.n)
        elif a.b == "transite":
            transite(a.tage, a.alle)
        elif a.b == "reihe":
            reihe(a, name)
        elif a.b == "reihe-zustand":
            reihe_zustand()
        elif a.b == "reihe-ende":
            api("/series/stop", post=True), reihe_zustand()
        elif a.b == "stop":
            api("/mount/stop", post=True), print("Angehalten.")
        elif a.b == "parken":
            api("/mount/park", post=True), print("Parkfahrt gestartet. Mit zustand verfolgen: am Ende steht DEC nahe 90°.")
        elif a.b == "tagbetrieb":
            api("/limits/daytime", {"cap_is_on": a.deckel_ist_drauf}), zustand()
    except Fehler as e:
        print("FEHLER:", e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
