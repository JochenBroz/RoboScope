"""Transitplan für ein Jahr: python scripts/transitplan.py 2027 [--neu]

Schreibt data/plan/transite_JAHR.html und .csv. Der Plan verrät über Höhen und
Zeiten den Standort und bleibt deshalb wie config/telescopes.yaml nur lokal.
--neu lädt die Bahnelemente von ExoClock frisch (ohne Standortangabe).
"""

from __future__ import annotations

import csv
import html
import json
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.app.astro.transits import SCOPES, STARS, find_events, planets_from_exoclock  # noqa: E402
from backend.app.config import DATA_DIR, get_config  # noqa: E402
from backend.app.limits import OPEN_PLACE, Limits  # noqa: E402

URL = "https://www.exoclock.space/database/planets_json"
PLAN_DIR = DATA_DIR / "plan"
ZONE = ZoneInfo("Europe/Berlin")
DAYS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")
MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember")
SIDES = {"west": "Westseite", "ost": "Ostseite", "meridian": "umschlagen um", "pol": "unter dem Pol um"}


def elements(refresh: bool) -> dict:
    path = PLAN_DIR / "exoclock.json"
    if refresh or not path.exists():
        req = urllib.request.Request(URL, headers={"User-Agent": "transitplan"})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = json.loads(r.read())
        path.write_text(json.dumps(data))
    return json.loads(path.read_text())


def night(e) -> datetime:
    """Datum des Abends, an dem die Nacht beginnt"""
    return e.mid.astimezone(ZONE) - timedelta(hours=12)


def row(e, labels) -> dict:
    loc = {k: getattr(e, k).astimezone(ZONE) for k in ("start", "ingress", "mid", "egress", "end")}
    side = SIDES[e.side] + (f" {e.crossing.astimezone(ZONE):%H:%M}" if e.crossing else "")
    n = night(e)
    return {
        "Nacht": f"{DAYS[n.weekday()]} {n:%d.%m.}", "Ziel": e.target.name, "Art": e.target.kind, "mag": f"{e.target.mag:.1f}",
        "Tiefe": f"{e.target.depth_mmag:.0f}", "Aufnahme ab": f"{loc['start']:%H:%M}", "Eintritt": f"{loc['ingress']:%H:%M}",
        "Mitte": f"{loc['mid']:%H:%M}", "Austritt": f"{loc['egress']:%H:%M}", "Ende": f"{loc['end']:%H:%M}",
        "Unsicher": f"{e.uncertainty_min:.0f}", "Hoehe": " / ".join(f"{a:.0f}" for a in e.altitude), "Seite": side,
        "Platz": ", ".join(labels[p] for p in e.places), "Mond": f"{e.moon_percent:.0f} %" + (f", {e.moon_distance:.0f}° weg" if e.moon_up else ", unten"),
        **{f"S/N {s.label}": f"{e.snr[s.label]:.1f}" if e.snr else "" for s in SCOPES},
        "Datum": f"{n:%Y-%m-%d}",
    }  # fmt: skip


def grade(e) -> int:
    """3 = sehr gut, 2 = gut, 1 = möglich: Signal, Montierung, Mond, Höhe"""
    s = e.snr["150/750"] if e.snr else 9
    if e.side == "pol":
        return 1
    ok = e.side != "meridian" and min(e.altitude) >= 30 and not (e.moon_up and (e.moon_distance < 30 or e.moon_percent > 90))
    return 3 if s >= 6 and ok else 2 if s >= 5 else 1


PAGE = """<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Transitplan %(year)s</title><style>
:root{--bg:#fff;--fg:#1c1c1e;--mut:#62626a;--line:#dcdce0;--hi:#e9f3ec;--acc:#17633a;--warn:#9a3b00}
@media(prefers-color-scheme:dark){:root{--bg:#121214;--fg:#e8e8ea;--mut:#a0a0a8;--line:#303036;--hi:#17291e;--acc:#7fd0a0;--warn:#ffa366}}
.nacht{--bg:#000;--fg:#d03028;--mut:#8f231d;--line:#3a0d0a;--hi:#1e0604;--acc:#e8473d;--warn:#e8473d}
body{background:var(--bg);color:var(--fg);font:15px/1.45 system-ui,sans-serif;margin:0 auto;max-width:1250px;padding:20px}
h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:28px 0 6px}p{max-width:75ch}.mut{color:var(--mut)}
.f{display:flex;flex-wrap:wrap;gap:8px 18px;padding:12px 0;border-block:1px solid var(--line);margin:14px 0;align-items:center}
select,button{font:inherit;background:var(--bg);color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:4px 8px}
.w{overflow-x:auto}table{border-collapse:collapse;width:100%%;font-variant-numeric:tabular-nums}
th{text-align:left;color:var(--mut);font-weight:500;font-size:13px}th,td{padding:6px 10px 6px 0;border-bottom:1px solid var(--line);white-space:nowrap}
tr.g3 td{background:var(--hi)}td.g{color:var(--acc);letter-spacing:1px}.warn{color:var(--warn)}</style>
<h1>Transitplan %(year)s</h1><p class="mut">Stand %(stand)s. Alle Zeiten sind Ortszeit (MEZ/MESZ). „Nacht“ ist das Datum des Abends, spätere Uhrzeiten nach Mitternacht gehören zum nächsten Tag.</p>
<p>Aufgeführt ist, was samt 45 Minuten davor und danach bei Dunkelheit über der Horizontlinie eines Platzes und mindestens 25° hoch steht. ●●● heißt: deutliches Signal, ohne Umschlagen, mindestens 30° hoch, Mond stört wenig.</p>
<p>S/N ist Tiefe geteilt durch die erwartete Unsicherheit, geschätzt mit 3 mmag für langsame Fehler. Ab etwa 5 ist ein Transit klar zu sehen.</p>
<p class="warn">„Umschlagen“: K4b hält am Meridian an, danach neu anfahren und zentrieren. „Unter dem Pol“: K4b schwenkt dort ohne Warnung um 180°, solche Ziele erst mit K5.</p>
<div class="f"><label>Bewertung <select id="g"><option value="1">alle</option><option value="2">ab ●●</option><option value="3" selected>nur ●●●</option></select></label>
<label>Platz <select id="p"><option value="">alle</option>%(places)s</select></label>
<label>Ende <select id="e"><option value="99">egal</option><option value="24">bis Mitternacht</option><option value="25">bis 1 Uhr</option><option value="26">bis 2 Uhr</option></select></label>
<label>Art <select id="k"><option value="">beide</option><option value="planet">Planeten</option><option value="stern">Übungssterne</option></select></label>
<label><input type="checkbox" id="a"> nur künftige</label><button id="n">Nachtansicht</button><span id="c" class="mut"></span></div>
%(body)s<p class="mut">Bahnelemente: ExoClock; Übungssterne: GCVS und Kreiner 2004, deren Minima können 20 bis 30 Minuten abweichen. W UMa und AB And ändern sich ständig, dort ist jede Nacht geeignet, sie stehen nicht einzeln im Plan.</p>
<script>const $=i=>document.getElementById(i),today=new Date(Date.now()-432e5).toLocaleDateString('sv');function f(){let n=0;document.querySelectorAll('section').forEach(s=>{let m=0;
s.querySelectorAll('tbody tr').forEach(r=>{const d=r.dataset,ok=+d.g>=+$('g').value&&(!$('p').value||d.p.split(' ').includes($('p').value))&&+d.e<=+$('e').value&&(!$('k').value||d.k==$('k').value)&&(!$('a').checked||d.d>=today);r.hidden=!ok;m+=ok});s.hidden=!m;n+=m});$('c').textContent=n+' Termine'}
['g','p','e','k','a'].forEach(i=>$(i).onchange=f);$('n').onclick=()=>document.documentElement.classList.toggle('nacht');f()</script></html>"""


def page(year: int, events, labels) -> str:
    esc, body = html.escape, ""
    cols = ["Nacht", "Ziel", "mag", "Tiefe", "Aufnahme ab", "Eintritt", "Mitte", "Austritt", "Ende", "Hoehe", "Seite", "Mond", *[f"S/N {s.label}" for s in SCOPES], "Platz"]
    heads = {"Tiefe": "Tiefe (mmag)", "Hoehe": "Höhe (°)"}
    for m in range(1, 13):
        rows = ""
        for e in events:
            if night(e).month != m or night(e).year != year:
                continue
            r, g, end = row(e, labels), grade(e), e.end.astimezone(ZONE)
            hour = end.hour + end.minute / 60 + (24 if end.hour < 12 else 0)
            cells = "".join(f"<td{' class=warn' if c == 'Seite' and e.crossing else ''}>{esc(r[c])}</td>" for c in cols)
            rows += f'<tr class="g{g}" data-g="{g}" data-p="{" ".join(e.places)}" data-e="{hour:.2f}" data-k="{e.target.kind}" data-d="{r["Datum"]}"><td class="g">{"●" * g}</td>{cells}</tr>'
        if rows:
            body += f"<section><h2>{MONTHS[m - 1]}</h2><div class=w><table><thead><tr><th></th>{''.join(f'<th>{heads.get(c, c)}</th>' for c in cols)}</tr></thead><tbody>{rows}</tbody></table></div></section>"
    opts = "".join(f'<option value="{k}">{esc(v)}</option>' for k, v in labels.items())
    return PAGE % {"year": year, "stand": f"{datetime.now(ZONE):%d.%m.%Y}", "places": opts, "body": body}


def main() -> None:
    year = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else datetime.now().year
    PLAN_DIR.mkdir(parents=True, exist_ok=True)
    cfg = get_config()
    places = {}
    for key in cfg.limits.places or {}:
        places[key] = Limits(cfg.limits, cfg.site)
        places[key].select_place(key, save=False)
    if not places:
        sys.exit("Keine Beobachtungsplätze in config/telescopes.yaml eingerichtet")
    labels = {k: v for k, v in places[next(iter(places))].places().items() if k != OPEN_PLACE}
    t0 = time.time()
    # W UMa und AB And haben jede Nacht mehrere Minima, das füllt nur die Liste
    targets = planets_from_exoclock(elements("--neu" in sys.argv)) + [s for s in STARS if s.period_d > 1]
    first = datetime(year, 1, 1, 11, tzinfo=timezone.utc)
    events = find_events(targets, places, cfg.site, first, first.replace(year=year + 1))
    events = [e for e in events if not e.snr or e.snr["150/750"] >= 4]
    (PLAN_DIR / f"transite_{year}.html").write_text(page(year, events, labels))
    with open(PLAN_DIR / f"transite_{year}.csv", "w", newline="") as f:
        out = None
        for e in events:
            r = {"Bewertung": grade(e), **row(e, labels)}
            out = out or csv.DictWriter(f, r.keys())
            if f.tell() == 0:
                out.writeheader()
            out.writerow(r)
    print(f"{len(targets)} Ziele, {len(events)} Termine in {time.time() - t0:.0f} s: {PLAN_DIR / f'transite_{year}.html'}")


if __name__ == "__main__":
    main()
