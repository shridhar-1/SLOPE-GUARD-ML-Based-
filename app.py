#!/usr/bin/env python3
"""
SLOPE-SENSE :: webapp/app.py
============================
The public website. One small Flask app, two interchangeable data sources.

    cloud : ThingsBoard REST  (works from anywhere on the internet)
    lan   : the ESP32 gateway's /json  (works with no internet, no account)

Set GATEWAY_URL and it prefers the LAN (lowest latency, no auth). Set the
ThingsBoard credentials and it uses the cloud. If the preferred source fails
it falls back to the other, and if both fail it serves the last good sample
marked stale - so the page never goes blank mid-demo.

Run (Windows: just double-click run.bat):
    pip install flask
    python app.py          # after filling in the EDIT THIS BLOCK section

Then open http://localhost:5000
"""
import json
import os
import threading
import time
import urllib.error
import urllib.request

from flask import Flask, jsonify, render_template, Response

# =============================== EDIT THIS BLOCK =============================
# Nothing else in this file needs changing. Fill in one or both sources,
# save, then run:  python app.py
FILL_USER    = "madivalshridhar1@gmail.com"                       # ThingsBoard login (cloud source)
FILL_PASS    = "17Mar2006"                       # ThingsBoard password
FILL_GATEWAY = "http://10.246.98.218"                       # e.g. "http://10.246.98.218" (LAN source)
FILL_HOST    = "https://eu.thingsboard.cloud"   # must keep the "eu."
# ============================================================================

# Environment variables (if set) win over the block above - that is what you
# use when deploying to Render/Railway, where you never edit the code.
TB_HOST = os.environ.get("TB_HOST", FILL_HOST).rstrip("/")
TB_USER = os.environ.get("TB_USER", FILL_USER)
TB_PASS = os.environ.get("TB_PASS", FILL_PASS)
TB_DEVICE = os.environ.get("TB_DEVICE", "SLOPE-SENSE-GW")
GATEWAY_URL = os.environ.get("GATEWAY_URL", FILL_GATEWAY).rstrip("/")
PORT = int(os.environ.get("PORT", "5000"))

KEYS = ["fos", "vel", "disp", "eta", "state", "rssi", "snr", "count"]

app = Flask(__name__)
_cache = {"data": None, "at": 0.0, "source": None}
_lock = threading.Lock()

# ---------------------------------------------------------------- ThingsBoard
class TB:
    """Minimal ThingsBoard REST client: login -> device id -> latest values."""

    token = None
    token_at = 0.0
    device_id = None

    @classmethod
    def _call(cls, method, path, body=None, auth=False, timeout=8):
        url = TB_HOST + path
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json")
        if auth and cls.token:
            req.add_header("X-Authorization", "Bearer " + cls.token)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode()
        return json.loads(raw) if raw.strip() else {}

    @classmethod
    def login(cls, force=False):
        if not TB_USER or not TB_PASS:
            raise RuntimeError("TB_USER / TB_PASS not set")
        if cls.token and not force and time.time() - cls.token_at < 3000:
            return cls.token
        d = cls._call("POST", "/api/auth/login",
                      {"username": TB_USER, "password": TB_PASS})
        cls.token = d["token"]
        cls.token_at = time.time()
        return cls.token

    @classmethod
    def get_device_id(cls):
        if cls.device_id:
            return cls.device_id
        cls.login()
        d = cls._call("GET", "/api/tenant/devices?deviceName=" + TB_DEVICE, auth=True)
        cls.device_id = d["id"]["id"]
        return cls.device_id

    @classmethod
    def latest(cls):
        cls.login()
        dev = cls.get_device_id()
        q = "?keys=" + ",".join(KEYS)
        d = cls._call("GET", "/api/plugins/telemetry/DEVICE/%s/values/timeseries%s"
                      % (dev, q), auth=True)
        out, newest = {}, 0
        for k in KEYS:
            arr = d.get(k) or []
            if not arr:
                continue
            v = arr[0]
            try:
                f = float(v["value"])
                out[k] = int(f) if k in ("state", "count", "rssi") else f
            except (TypeError, ValueError):
                continue
            newest = max(newest, int(v.get("ts", 0)))
        if not out:
            raise RuntimeError("no telemetry for device %s" % TB_DEVICE)
        out["_ts"] = newest
        return out

# ----------------------------------------------------------------------- LAN
def latest_lan():
    req = urllib.request.Request(GATEWAY_URL + "/json",
                                 headers={"Cache-Control": "no-store"})
    with urllib.request.urlopen(req, timeout=3) as r:
        d = json.loads(r.read().decode())
    f = d.get("features") or [0] * 7
    return {
        "fos": d.get("fos"), "vel": f[3] if len(f) > 3 else 0.0,
        "disp": f[4] if len(f) > 4 else 0.0, "eta": d.get("eta"),
        "state": d.get("state"), "rssi": d.get("rssi"),
        "snr": None, "count": None,
        "_ip": d.get("ip"), "_uptime": d.get("uptime"),
        "_distA": d.get("distA"), "_model": d.get("model"),
    }

# -------------------------------------------------------------------- select
def fetch_latest():
    """Try each configured source; remember the last good answer."""
    with _lock:
        errors = []
        order = []
        if GATEWAY_URL:
            order.append(("lan", latest_lan))
        if TB_USER and TB_PASS:
            order.append(("cloud", TB.latest))
        for name, fn in order:
            try:
                d = fn()
                d["_source"] = name
                _cache.update(data=d, at=time.time(), source=name)
                return d, False
            except Exception as e:
                errors.append("%s: %s" % (name, e))
                if name == "cloud":
                    try:                       # token may have expired
                        TB.login(force=True)
                        d = TB.latest()
                        d["_source"] = "cloud"
                        _cache.update(data=d, at=time.time(), source="cloud")
                        return d, False
                    except Exception as e2:
                        errors.append("cloud retry: %s" % e2)

        if _cache["data"]:
            d = dict(_cache["data"])
            d["_age_s"] = round(time.time() - _cache["at"], 1)
            d["_errors"] = errors
            return d, True
        if not order:
            return {"_errors": ["no source configured: set GATEWAY_URL or TB_USER/TB_PASS"],
                    "_source": "none"}, True
        return {"_errors": errors, "_source": "none"}, True

# -------------------------------------------------------------------- routes
@app.route("/")
def index():
    return render_template("index.html", device=TB_DEVICE)


@app.route("/api/latest")
def api_latest():
    d, stale = fetch_latest()
    d["_stale"] = stale
    if "_age_s" not in d and "_source" in d and d.get("_source") in ("cloud", "lan"):
        d["_age_s"] = round(time.time() - _cache["at"], 1) if _cache["at"] else 0
    return jsonify(d)


@app.route("/health")
def health():
    ok = _cache["data"] is not None and (time.time() - _cache["at"]) < 30
    return jsonify({
        "ok": bool(ok),
        "source": _cache["source"],
        "cache_age_s": round(time.time() - _cache["at"], 1) if _cache["at"] else None,
        "config": {"gateway": bool(GATEWAY_URL), "cloud": bool(TB_USER and TB_PASS),
                   "device": TB_DEVICE, "tb_host": TB_HOST},
    })


@app.route("/favicon.ico")
def favicon():
    return Response(status=204)


if __name__ == "__main__":
    print("SLOPE-SENSE web")
    print("  cloud  :", "enabled" if (TB_USER and TB_PASS) else "off (set TB_USER/TB_PASS)")
    print("  lan    :", GATEWAY_URL or "off (set GATEWAY_URL)")
    print("  device :", TB_DEVICE, "on", TB_HOST)
    app.run(host="0.0.0.0", port=PORT, debug=False)
