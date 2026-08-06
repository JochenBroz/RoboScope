# Frontend

Einfaches Single-Page-Web-Interface (`index.html`, kein Build-Schritt,
kein Framework) im blendfreien Schwarz/Rot-Schema (Nachtsicht-tauglich –
Vorschaubilder werden per CSS-Filter rot eingefärbt statt hell/grau
angezeigt).

Wird von `backend/app/main.py` direkt als Static File unter `/` mit
ausgeliefert – einfach `uvicorn backend.app.main:app --reload` starten und
`http://localhost:8000/` öffnen. Dieselbe FastAPI-Instanz bedient später
auch den Raspberry Pi im WLAN, ohne separaten Webserver.

Aktueller Funktionsumfang (Phase 1 – Kamera):

- Verbinden/Trennen
- Gain und Belichtungszeit setzen
- Aufnahme auslösen
- Liste bisheriger Aufnahmen, Vorschau, FITS-Download

Montierungs-/Kalibrier-/GoTo-Bedienung folgt, sobald die entsprechenden
API-Endpunkte stehen (siehe ../BACKLOG.md).
