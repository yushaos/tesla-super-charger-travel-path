from __future__ import annotations

import os
import threading
import webbrowser
from pathlib import Path

from flask import Flask, jsonify, render_template, request

from route_engine import calculate_route, station_summary


BASE_DIR = Path(__file__).resolve().parent
DATA_PATH = BASE_DIR / "superchargers.json"

app = Flask(__name__)


def _open_browser_after_start(host: str, port: int) -> None:
    url = f"http://{host}:{port}"
    threading.Timer(1.0, lambda: webbrowser.open_new(url)).start()


def _float_from_payload(payload: dict, key: str, default: float) -> float:
    value = payload.get(key, default)
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{key} must be a number") from exc


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/summary")
def summary():
    return jsonify(station_summary(DATA_PATH))


@app.post("/api/route")
def route():
    payload = request.get_json(silent=True) or {}
    try:
        result = calculate_route(
            DATA_PATH,
            min_percent=_float_from_payload(payload, "minPercent", 98.0),
            max_leg_miles=_float_from_payload(payload, "maxLegMiles", 160.0),
            start_location=str(payload.get("startLocation") or "Albuquerque, NM"),
            area=str(payload.get("area") or "usa_canada_mainland"),
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify(result)


if __name__ == "__main__":
    host = "127.0.0.1"
    port = 5000
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        _open_browser_after_start(host, port)
    app.run(host=host, port=port, debug=True)