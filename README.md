# Supercharger Travel Path

A Flask + Leaflet browser app that calculates an approximate loop through Tesla Supercharger stations from `superchargers.json`.

## Run

```powershell
python -m pip install -r requirements.txt
python app.py
```

Open `http://127.0.0.1:5000` in a browser.

## Inputs

- Coverage percent: minimum percent of filtered stations to visit. Default: `98`.
- Max miles between stops: target maximum route leg length. Default: `160`.
- Start and end location: a known city/station name or `latitude, longitude`. Default: `Albuquerque, NM`.
- Search area: defaults to contiguous USA plus Canada.

The route is approximate by design: it skips the most isolated stations allowed by the coverage setting, routes geographic cells as a loop, then orders stations locally for fast results.