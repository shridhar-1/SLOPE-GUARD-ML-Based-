#!/usr/bin/env python3
"""
SLOPE-SENSE :: webapp/weather.py
================================
Rain is the *trigger*; movement is the *evidence*. This module supplies the
trigger from two interchangeable places:

    live        Open-Meteo  (free, no API key, hourly precipitation forecast)
    simulated   a number set from the web page slider, for an indoor demo

Both return the same dict, so nothing downstream knows or cares which one it
got - that is the whole point of the adapter. The `simulated` flag travels
with the data all the way to the page, so a scripted number can never be
mistaken for a measurement.

Why antecedent *and* forecast: soil moisture integrates the past (72 h of rain
is still in the slope), while the forecast is the only part that gives
warning time. A threshold on the sum is the standard rainfall-threshold form
used in landslide early warning (Caine 1980), and it is deliberately the
conservative global form - a real site must calibrate c and a.
"""
import json
import math
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

# Bhatkal, Uttara Kannada - the demonstrator's site. Change for another slope.
LAT = 14.0100
LON = 74.4900

# Caine (1980) global intensity-duration threshold: I = c * D^-a  [mm/h, hours]
CAINE_C = 14.82
CAINE_A = 0.39

CACHE_S = 600.0          # do not hammer the API; 10 min is plenty for rain

_lock = threading.Lock()
_cache = {"data": None, "at": 0.0, "sim": None}


def caine_intensity_mm_h(duration_h=24.0):
    """Threshold intensity for a given duration, in mm/h."""
    return CAINE_C * (duration_h ** (-CAINE_A))


def threshold_mm(duration_h=24.0):
    """Total rain over `duration_h` that reaches the Caine threshold."""
    return caine_intensity_mm_h(duration_h) * duration_h


def _iso_epoch(ts, offset_s):
    return datetime.fromisoformat(ts).replace(
        tzinfo=timezone(timedelta(seconds=offset_s))).timestamp()


def _fetch_open_meteo(lat, lon, timeout=8):
    q = urllib.parse.urlencode({
        "latitude": lat, "longitude": lon,
        "hourly": "precipitation",
        "past_days": 1, "forecast_days": 2,
        "timezone": "auto",
    })
    req = urllib.request.Request("https://api.open-meteo.com/v1/forecast?" + q,
                                 headers={"User-Agent": "slope-sense/1.0"})
    raw = json.load(urllib.request.urlopen(req, timeout=timeout))
    times = raw["hourly"]["time"]
    prec = raw["hourly"]["precipitation"]
    off = raw.get("utc_offset_seconds", 0)

    now = time.time()
    past = nxt = next6 = peak = 0.0
    series = []                       # the next 24 hourly values, in order
    for ts, p in zip(times, prec):
        p = float(p or 0.0)
        t = _iso_epoch(ts, off)
        dt = t - now
        if -24 * 3600 <= dt < 0:
            past += p
        elif 0 <= dt < 24 * 3600:
            nxt += p
            series.append({"t": ts[-5:], "mm": round(p, 1)})   # "HH:MM"
        if 0 <= dt < 6 * 3600:
            next6 += p
        if 0 <= dt < 24 * 3600 and p > peak:
            peak = p
    return {
        "series": series[:24],
        "past24": round(past, 1),
        "next24": round(nxt, 1),
        "next6": round(next6, 1),
        "peak_hourly": round(peak, 1),
        "source": "open-meteo",
        "simulated": False,
        "lat": raw.get("latitude", lat),
        "lon": raw.get("longitude", lon),
        "site": "Bhatkal, Uttara Kannada",
    }


def _simulated(sim_mm):
    return {
        "past24": 0.0,                 # an indoor rig has no rain history
        "next24": round(float(sim_mm), 1),
        # a scripted value has no hourly shape: spread it evenly so the bar
        # chart still shows what a 24 h accumulation looks like
        "series": [{"t": "+%02d h" % k, "mm": round(float(sim_mm) / 24.0, 1)}
                   for k in range(1, 25)],
        "next6": round(float(sim_mm) * 0.4, 1),
        "peak_hourly": round(float(sim_mm) / 12.0, 1),
        "source": "slider",
        "simulated": True,
        "lat": LAT, "lon": LON,
        "site": "Bhatkal, Uttara Kannada",
    }


def set_sim(mm):
    """Slider value from the page. None = go back to live/automatic."""
    with _lock:
        _cache["sim"] = None if mm in (None, "") else float(mm)
        _cache["at"] = 0.0            # force a rebuild on the next read
    return _cache["sim"]


def current(lat=None, lon=None, force=False):
    """Return the rain block, live or simulated, with the threshold attached."""
    lat = LAT if lat is None else lat
    lon = LON if lon is None else lon
    with _lock:
        sim = _cache["sim"]
        fresh = (_cache["data"] is not None
                 and not force
                 and (time.time() - _cache["at"]) < CACHE_S)
        if fresh and (sim is None or _cache["data"]["simulated"]):
            return _with_thresholds(_cache["data"])
        if sim is not None:
            d = _simulated(sim)
            _cache.update(data=d, at=time.time())
            return _with_thresholds(d)
        try:
            d = _fetch_open_meteo(lat, lon)
        except Exception as e:           # network down: say so, do not invent rain
            d = _simulated(0.0)
            d.update(source="unavailable", simulated=True,
                     error="%s: %s" % (type(e).__name__, e))
        _cache.update(data=d, at=time.time())
        return _with_thresholds(d)


def _with_thresholds(d):
    thr_h = caine_intensity_mm_h(24.0)
    out = dict(d)
    out["thr_mm_24h"] = round(threshold_mm(24.0), 1)
    out["thr_mm_h"] = round(thr_h, 2)
    out["total"] = round(d["past24"] + d["next24"], 1)
    out["age_s"] = round(time.time() - _cache["at"], 1) if _cache["at"] else None
    return out


def effective_threshold(rain, moisture_pct=None):
    """Rain total that reaches the alarm, lowered by how wet the slope already is.

    A saturated slope needs much less rain than a dry one, so the base-probe
    reading scales the threshold: 15 % moisture = dry reference (factor 1.0),
    45 % = saturated (factor 0.4). This is the soil-moisture x rainfall coupling
    that a rain sensor alone cannot provide.
    """
    thr = rain.get("thr_mm_24h") or threshold_mm(24.0)
    if moisture_pct is None:
        return thr
    try:
        m = max(0.0, min(60.0, float(moisture_pct)))
    except (TypeError, ValueError):
        return thr
    factor = 1.0 - 0.6 * max(0.0, (m - 15.0) / 30.0)
    return thr * max(0.4, min(1.0, factor))


def rain_state(rain, moisture_pct=None):
    """0 normal, 1 watch, 2 warning - a *rain-only* reading of the trigger.

    Thresholds are fractions of the (moisture-adjusted) 24 h Caine total,
    applied to antecedent + forecast. Conservative on purpose: rain can only
    raise the alarm, never lower it (that asymmetry lives in app.py).
    """
    thr = effective_threshold(rain, moisture_pct)
    total = rain.get("total", rain.get("past24", 0) + rain.get("next24", 0))
    if total >= thr:
        return 2
    if total >= 0.5 * thr:
        return 1
    return 0


if __name__ == "__main__":
    for mode in ("live", "sim 25", "sim 60", "sim 110"):
        if mode.startswith("sim"):
            set_sim(float(mode.split()[1]))
        else:
            set_sim(None)
        d = current(force=True)
        print("%-9s total=%5.1f mm   thr_dry=%5.1f   thr@45%%=%5.1f   state dry=%d  wet=%d" % (
            mode, d["total"], d["thr_mm_24h"],
            effective_threshold(d, 45.0), rain_state(d), rain_state(d, 45.0)))
