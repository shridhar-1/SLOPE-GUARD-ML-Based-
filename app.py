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

from flask import Flask, jsonify, request, Response

# =============================== EDIT THIS BLOCK =============================
# Nothing else in this file needs changing. Fill in one or both sources,
# save, then run:  python app.py
FILL_USER    = ""                       # ThingsBoard login (cloud source)
FILL_PASS    = ""                       # ThingsBoard password
FILL_GATEWAY = ""                       # e.g. "http://10.246.98.218" (LAN source)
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

# On Vercel the LAN source is nonsense: a 10.x/192.168.x address is private and
# the function runs on someone else's servers. Vercel sets VERCEL=1, so drop it
# instead of waiting for a timeout on every request.
ON_VERCEL = bool(os.environ.get("VERCEL"))
if ON_VERCEL:
    GATEWAY_URL = ""

# telemetry keys the cloud is asked for. soilA/soilB/distA only exist after the
# 11 Dec firmware change - absence is handled as "not published", never as zero.
KEYS = ["fos", "vel", "disp", "eta", "state", "rssi", "snr", "count",
        "soilA", "soilB", "distA"]
RAW_ALIAS = {"soilA": "_soilA", "soilB": "_soilB", "distA": "_distA"}

# ---- rain / trigger layer (forecast + antecedent); see weather.py
try:
    import weather as weather_mod
except Exception:                        # pragma: no cover - keeps app usable
    weather_mod = None
# The slope node (node 1) also serves /json on the LAN. It is not a decision
# source here - the state still comes from the gateway/cloud - but its two soil
# probes and its raw ToF distance are what the rain threshold and the "raw ToF"
# line need. Best effort: if it is unreachable the page simply has fewer fields.
SLOPE_URL = os.environ.get("SLOPE_URL", "").rstrip("/")
RAIN_LAT = float(os.environ.get("RAIN_LAT", "14.0100"))   # Bhatkal
RAIN_LON = float(os.environ.get("RAIN_LON", "74.4900"))

# --- alert mail ---------------------------------------------------------
# Gmail needs an APP PASSWORD (16 chars, no spaces), not the account password:
#   myaccount.google.com -> Security -> 2-Step Verification -> App passwords.
# MAIL_TO is a comma-separated list, so one POST can reach several officials.
MAIL_HOST = os.environ.get("MAIL_HOST", "smtp.gmail.com")
MAIL_PORT = int(os.environ.get("MAIL_PORT", "587"))
MAIL_USER = os.environ.get("MAIL_USER", "")
MAIL_PASS = os.environ.get("MAIL_PASS", "")
MAIL_TO = [x.strip() for x in os.environ.get("MAIL_TO", "").split(",") if x.strip()]
SITE_NAME = os.environ.get("SITE_NAME", "Bhatkal slope 1")
IST = 5 * 3600 + 1800

# ---------------------------------------------------------------- the page
# templates/index.html is the source you edit. It is ALSO embedded below, so a
# deploy that uploads only app.py still works - Flask's render_template() would
# raise TemplateNotFound (a 500) when the folder is missing, which is exactly
# what a flat drag-and-drop upload produces.
_TPL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "index.html")
_EMBEDDED_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SLOPE GUARD · live slope stability</title>
<style>
:root{
  --bg:#070d1a;--bg2:#0b1426;--card:rgba(17,26,46,.86);--edge:rgba(148,163,184,.16);
  --ink:#e8eefa;--dim:#8ea0bb;--faint:#5d6f8c;
  --cyan:#22d3ee;--lime:#a3e635;--amber:#fbbf24;--orange:#fb923c;--rose:#fb7185;
  --ok:#34d399;--warn:#fbbf24;--crit:#fb7185;
  --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  --sans:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Inter,system-ui,sans-serif;
}
*{box-sizing:border-box}
html,body{margin:0;padding:0}
body{
  background:
    radial-gradient(1100px 600px at 12% -8%,rgba(34,211,238,.13),transparent 60%),
    radial-gradient(900px 520px at 92% 0%,rgba(163,230,53,.09),transparent 55%),
    linear-gradient(180deg,var(--bg2),var(--bg) 45%);
  color:var(--ink);font-family:var(--sans);-webkit-font-smoothing:antialiased;
  min-height:100vh;padding:18px 16px 40px;
}
.wrap{max-width:1180px;margin:0 auto}

/* ---------- top bar ---------- */
.top{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-bottom:18px}
.brand{display:flex;align-items:center;gap:11px}
.brand svg{width:34px;height:34px;flex:none}
.brand b{font-size:19px;letter-spacing:.14em;font-weight:800;
  background:linear-gradient(92deg,#e8eefa,#7ee7f7 55%,#a3e635);
  -webkit-background-clip:text;background-clip:text;color:transparent}
.brand i{display:block;font-style:normal;font-size:10.5px;letter-spacing:.22em;color:var(--faint);margin-top:2px}
.spacer{flex:1}
.chip{display:inline-flex;align-items:center;gap:7px;padding:6px 11px;border-radius:999px;
  background:rgba(255,255,255,.05);border:1px solid var(--edge);font-size:11.5px;
  letter-spacing:.09em;color:var(--dim);text-transform:uppercase}
.chip b{color:var(--ink);font-weight:600;letter-spacing:.04em;text-transform:none}
.dot{width:8px;height:8px;border-radius:50%;background:var(--ok);box-shadow:0 0 0 4px rgba(52,211,153,.16)}
.dot.stale{background:var(--warn);box-shadow:0 0 0 4px rgba(251,191,36,.16);animation:none}
.dot.off{background:var(--rose);box-shadow:0 0 0 4px rgba(251,113,133,.16)}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.35}}
.live .dot{animation:pulse 2.4s ease-in-out infinite}

/* ---------- cards ---------- */
.card{background:var(--card);border:1px solid var(--edge);border-radius:18px;
  padding:18px 20px;backdrop-filter:blur(6px)}
.lbl{font-size:10.5px;letter-spacing:.16em;color:var(--faint);text-transform:uppercase;font-weight:600}
.num{font-variant-numeric:tabular-nums;font-feature-settings:"tnum"}
.hint{font-size:12px;color:var(--dim);line-height:1.5}

/* ---------- hero ---------- */
.hero{display:grid;grid-template-columns:330px 1fr;gap:24px;align-items:center;margin-bottom:14px}
@media(max-width:820px){.hero{grid-template-columns:1fr}}
.stateTile{border-radius:16px;padding:22px 20px;border:1px solid var(--edge);
  background:rgba(255,255,255,.03);text-align:center}
.stateTile .stWord{font-size:42px;font-weight:800;letter-spacing:-.02em;line-height:1.05}
.stateTile .stPlain{font-size:13.5px;font-weight:650;margin-top:10px;line-height:1.45}
.stateTile .stColor{font-size:11px;letter-spacing:.16em;color:var(--faint);margin-top:12px}
.ringCol{display:flex;flex-direction:column;align-items:center;gap:2px}
.ring{position:relative;width:210px;height:210px;margin:0 auto}
.ring svg{transform:rotate(-90deg)}
.ring .val{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center}
.ring .val b{font-size:52px;font-weight:700;letter-spacing:-.02em;line-height:1}
.ring .val span{font-size:10.5px;letter-spacing:.2em;color:var(--faint);margin-top:7px}
.state{font-size:34px;font-weight:750;letter-spacing:-.01em;margin:2px 0 6px}
.stateTile .stFos{margin-top:14px;font-size:11.5px;color:var(--faint);
  letter-spacing:.02em;border-top:1px solid var(--edge);padding-top:11px}
.stateTile .stFos b{font-size:14px;font-weight:700;letter-spacing:0;color:var(--dim)}
.stateSub{font-size:14.5px;color:var(--dim);line-height:1.6;max-width:52ch}
.pills{display:flex;gap:8px;flex-wrap:wrap;margin-top:13px}
.ladder{display:flex;flex-direction:column;gap:9px;border-left:1px solid var(--edge);padding-left:16px}
.step{display:flex;align-items:center;gap:9px;font-size:12px;letter-spacing:.09em;color:var(--faint)}
.step i{width:9px;height:9px;border-radius:50%;background:rgba(148,163,184,.3);flex:none}
.step.on{color:var(--ink);font-weight:650}
.step.on i{background:currentColor;box-shadow:0 0 0 4px rgba(255,255,255,.07)}
.card.col{display:flex;flex-direction:column}
.card.col table{flex:none}
.prov{font-size:11.5px;line-height:1.65;color:var(--faint);border-top:1px dashed rgba(148,163,184,.16);
  margin-top:auto;padding-top:11px}
.prov b{color:var(--dim);font-weight:600}
.pill{font-size:11.5px;letter-spacing:.05em;padding:5px 10px;border-radius:999px;
  background:rgba(255,255,255,.05);border:1px solid var(--edge);color:var(--dim)}
.pill b{color:var(--ink);font-weight:600}

/* ---------- primary readings ---------- */
.primary{display:grid;grid-template-columns:1.05fr 1fr;gap:12px;margin-bottom:12px}
@media(max-width:820px){.primary{grid-template-columns:1fr}}
.big .v{font-size:42px;font-weight:700;letter-spacing:-.02em;line-height:1.05;margin-top:8px}
.big .v small{font-size:15px;color:var(--dim);font-weight:500;letter-spacing:0}
.big .m{font-size:12px;color:var(--faint);margin-top:6px;line-height:1.5}
.row2{display:flex;gap:26px;margin-top:8px;flex-wrap:wrap}
.row2 > div{min-width:110px}
.row2 .m{margin-top:5px;font-size:11.5px;color:var(--faint)}

/* ---------- kpis ---------- */
.kpis{display:grid;grid-template-columns:repeat(2,1fr);gap:12px;margin-bottom:14px}
@media(min-width:1000px){.kpis{grid-template-columns:repeat(3,1fr)}}
@media(max-width:900px){.kpis{grid-template-columns:repeat(2,1fr)}}
.kpi{background:var(--card);border:1px solid var(--edge);border-radius:16px;padding:14px 16px}
.kpi .v{font-size:26px;font-weight:650;margin-top:7px;letter-spacing:-.01em}
.kpi .v small{font-size:12.5px;color:var(--dim);font-weight:500;letter-spacing:0}
.kpi .m{font-size:11.5px;color:var(--faint);margin-top:4px}

/* ---------- grid rows ---------- */
.row{display:grid;grid-template-columns:1.25fr 1fr;gap:12px;margin-bottom:12px}
.row.even{grid-template-columns:1fr 1fr}
@media(max-width:900px){.row,.row.even{grid-template-columns:1fr}}
canvas{width:100%;height:150px;display:block;border-radius:12px;margin-top:6px}
.chartHead{display:flex;justify-content:space-between;align-items:baseline;gap:10px}

/* ---------- rain ---------- */
.rainGrid{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:10px}
.rainGrid div{border:1px solid var(--edge);border-radius:12px;padding:10px 12px;background:rgba(255,255,255,.02)}
.rainGrid .v{font-size:19px;font-weight:650;margin-top:4px}
#rainChart{height:110px}
input[type=range]{-webkit-appearance:none;appearance:none;width:100%;height:6px;border-radius:99px;
  background:linear-gradient(90deg,#22d3ee 0%,#a3e635 55%,#fbbf24 100%);outline:none;margin:14px 0 6px}
input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:20px;height:20px;border-radius:50%;
  background:#0b1426;border:3px solid #7ee7f7;cursor:pointer;box-shadow:0 2px 10px rgba(34,211,238,.4)}
input[type=range]::-moz-range-thumb{width:16px;height:16px;border-radius:50%;background:#0b1426;
  border:3px solid #7ee7f7;cursor:pointer}
.btn{cursor:pointer;border:1px solid var(--edge);background:rgba(255,255,255,.05);color:var(--dim);
  border-radius:999px;padding:6px 12px;font:inherit;font-size:11.5px;letter-spacing:.05em}
.btn:hover{color:var(--ink);border-color:rgba(34,211,238,.5)}

/* ---------- data table ---------- */
table{width:100%;border-collapse:collapse;margin-top:8px}
td{padding:7px 2px;border-bottom:1px dashed rgba(148,163,184,.14);font-size:13.5px;vertical-align:top}
td:first-child{color:var(--dim)}
td:last-child{text-align:right;font-variant-numeric:tabular-nums;font-weight:600}
td:last-child small{color:var(--faint);font-weight:400}
.mono{font-family:var(--mono);font-size:12.5px}

/* ---------- calculations ---------- */
.eq{font-family:var(--mono);font-size:12.3px;line-height:1.75;color:#c7d5ea;
  border-left:2px solid rgba(34,211,238,.35);padding:2px 0 2px 11px;margin:9px 0}
.eq .k{color:var(--cyan)}
.eq .n{color:#fde68a}
.eq .ok{color:var(--lime)}
.eq .dim{color:var(--faint)}
.eq .bad{color:var(--rose)}
.eqName{font-size:10.5px;letter-spacing:.14em;color:var(--faint);text-transform:uppercase;margin-top:12px}

/* ---------- not connected ---------- */
#offline{display:none;margin-bottom:12px;border-radius:16px;padding:16px 18px;
  border:1px solid rgba(251,113,133,.55);background:rgba(251,113,133,.11)}
#offline .t{font-size:15px;font-weight:800;letter-spacing:.12em;color:var(--crit)}
#offline .d{font-size:13px;color:#e6c6cc;margin-top:6px;line-height:1.55}
#offline .n{font-size:11.5px;color:var(--faint);margin-top:7px}

/* ---------- plain words ---------- */
.plain{margin-top:14px;padding-top:12px;border-top:1px dashed var(--edge)}
.plain .act{font-size:17px;font-weight:700;letter-spacing:-.01em}
.plain .why{font-size:13px;color:var(--dim);margin-top:5px;line-height:1.5;max-width:60ch}
.legend{display:flex;gap:16px;flex-wrap:wrap;margin-top:11px}
.legend span{font-size:11.5px;color:var(--dim);display:flex;align-items:center;gap:6px}
.legend i{width:9px;height:9px;border-radius:50%;display:inline-block}
.fosWhy{font-size:11.5px;color:var(--faint);margin-top:9px;line-height:1.45;max-width:210px;
  text-align:center;margin-left:auto;margin-right:auto}


  margin-top:16px;font-size:12px;color:var(--faint)}
</style>
</head>
<body>
<div class="wrap">

  <div class="top">
    <div class="brand">
      <svg viewBox="0 0 48 48" aria-hidden="true">
        <defs><linearGradient id="g1" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stop-color="#7ee7f7"/><stop offset="1" stop-color="#a3e635"/></linearGradient></defs>
        <path d="M4 38 L20 12 L30 28 L36 20 L44 38 Z" fill="none" stroke="url(#g1)" stroke-width="2.6"
              stroke-linejoin="round"/>
        <circle cx="20" cy="12" r="3" fill="#a3e635"/>
        <path d="M31 9 a7 7 0 0 1 7 7" fill="none" stroke="#7ee7f7" stroke-width="2" opacity=".8"/>
        <path d="M31 4 a12 12 0 0 1 12 12" fill="none" stroke="#7ee7f7" stroke-width="2" opacity=".45"/>
      </svg>
      <div><b>SLOPE GUARD</b><i>LANDSLIDE EARLY WARNING</i></div>
    </div>
    <div class="spacer"></div>
    <span class="chip">device <b>{{ device }}</b></span>
    <span class="chip" id="srcc"><span class="dot"></span><b id="src">—</b></span>
    <span class="chip live" id="livechip"><span class="dot" id="dot"></span><b id="ltxt">LIVE</b></span>
  </div>

  <div id="offline">
    <div class="t">DEVICE NOT CONNECTED</div>
    <div class="d" id="offlineTxt">—</div>
  </div>

  <!-- HERO: the answer first, in words a passer-by can read -->
  <div class="card hero">
    <div class="stateTile" id="stateTile" style="position:relative">
      <div class="stWord" id="stateName">—</div>
      <div class="stPlain" id="plainAction">waiting for the first record…</div>
      <div class="stFos">FoS <b class="num" id="fos">—</b> <span id="fosWhy">—</span></div>
      <div style="margin-top:14px;display:flex;gap:10px;align-items:center;flex-wrap:wrap">
        <button class="btn" id="mailBtn" type="button">email this alert to officials</button>
        <span class="hint" id="mailStat" style="margin:0">present reading + next 24 h forecast</span>
      </div>
    </div>
    <div>
      <div class="stateSub" id="stateMsg">waiting for the first record…</div>
      <div class="why" id="plainWhy" style="margin-top:10px"></div>
      <div class="pills" style="margin-top:14px">
        <span class="pill">distance <b id="pdist">—</b></span>
        <span class="pill">soil crest / base <b id="psoil">—</b></span>
        <span class="pill">rain 24 h <b id="prain">—</b></span>
        <span class="pill">rain threshold <b id="pthr">—</b></span>
      </div>
      <div class="legend">
        <span><i style="background:#34d399"></i>NORMAL — nothing to do</span>
        <span><i style="background:#fbbf24"></i>WARNING — keep people off the slope</span>
        <span><i style="background:#fb7185"></i>IMMINENT — move people away</span>
      </div>
    </div>
  </div>

  <!-- PRIMARY READINGS: what the two sensors are reading right now -->
  <div class="primary">
    <div class="card big">
      <div class="lbl">Distance sensor &middot; raw time of flight</div>
      <div class="v num" id="distBig">—</div>
      <div class="m" id="distSub">waiting for a record…</div>
    </div>
    <div class="card big">
      <div class="lbl">Soil moisture</div>
      <div class="row2">
        <div><div class="v num" id="soilCrest">—</div><div class="m">crest probe · D34</div></div>
        <div><div class="v num" id="soilBase">—</div><div class="m">base probe · D35</div></div>
      </div>
      <div class="m" id="soilSub">—</div>
    </div>
  </div>

  <!-- SECONDARY -->
  <div class="kpis">
    <div class="kpi"><div class="lbl">Displacement since baseline</div><div class="v num" id="disp">—</div>
      <div class="m">baseline &minus; distance</div></div>
    <div class="kpi"><div class="lbl">Crest &minus; base spread</div><div class="v num" id="spread">—</div>
      <div class="m">the gradient the model uses</div></div>
    <div class="kpi"><div class="lbl">Radio link</div><div class="v num" id="rssi">—</div>
      <div class="m" id="rssim">LoRa 433 MHz</div></div>
  </div>

  <!-- TREND + RAIN -->
  <div class="row">
    <div class="card">
      <div class="chartHead">
        <div class="lbl">Displacement trend</div>
        <div class="hint" id="chartInfo">—</div>
      </div>
      <canvas id="spark" width="700" height="200"></canvas>
    </div>

    <div class="card">
      <div class="chartHead">
        <div class="lbl">Rain forecast · the trigger<br><span style="font-size:10px;letter-spacing:.1em;color:var(--faint)">SOURCE: OPEN-METEO API</span></div>
        <span class="pill" id="rainBadge">—</span>
      </div>
      <div class="rainGrid">
        <div><div class="lbl">Next 24 h</div><div class="v num" id="rain24">—</div></div>
        <div><div class="lbl">Past 24 h</div><div class="v num" id="rainPast">—</div></div>
        <div><div class="lbl">Alarm at</div><div class="v num" id="rainThr">—</div></div>
      </div>
      <canvas id="rainChart" height="110" style="width:100%;display:block;margin-top:12px"></canvas>
      <div class="hint" id="rainTrig" style="margin-top:6px">—</div>
      <input id="rainSlider" type="range" min="0" max="150" step="1" value="0" aria-label="present rainfall sent to the LCD">
      <div class="hint" id="lcdStat" style="margin:2px 0 0">slider → LCD row 4 (through ThingsBoard, 10 s)</div>
      <div class="chartHead">
        <div class="hint" id="rainNote">—</div>
        <button class="btn" id="rainLive">use live API</button>
      </div>
    </div>
  </div>

  <!-- RAW DATA + CALCULATIONS -->
  <div class="row even">
    <div class="card col">
      <div class="chartHead">
        <div class="lbl">Raw sensor data</div>
        <div class="hint">as received, no rounding up</div>
      </div>
      <table>
        <tr><td>ToF channel A <small>(crack)</small></td><td id="r-distA">—</td></tr>
        <tr><td>ToF channel B <small>(second sensor)</small></td><td id="r-distB">—</td></tr>
        <tr><td>Baseline A <small>(start-up reference)</small></td><td id="r-base">—</td></tr>
        <tr><td>Soil moisture — crest</td><td id="r-soilA">—</td></tr>
        <tr><td>Soil moisture — base</td><td id="r-soilB">—</td></tr>
        <tr><td>Crest − base spread</td><td id="r-spread">—</td></tr>
        <tr><td>IMU tilt <small>(MPU-6050)</small></td><td id="r-tilt">—</td></tr>
        <tr><td>RSSI / SNR</td><td id="r-radio">—</td></tr>
        <tr><td>Sensor faults <small>A / B / IMU</small></td><td id="r-fault">—</td></tr>
        <tr><td>Node uptime</td><td id="r-up">—</td></tr>
        <tr><td>Packets received</td><td id="r-cnt">—</td></tr>
        <tr><td>State from firmware</td><td id="r-state">—</td></tr>
        <tr><td>Source · record age</td><td id="r-src">—</td></tr>
      </table>
      <div class="prov">
        <b>Where these come from.</b> Distances are the sensor's own ranging in mm — never smoothed
        before display. Moisture is ADC mapped against <span class="mono">DRY 3200 / WET 1250</span>.
        Displacement is computed on the ESP32 every 5 s and sent as a number; the web
        layer stores and draws them, it does not recalculate the state.
      </div>
    </div>

    <div class="card">
      <div class="chartHead">
        <div class="lbl">How every number is calculated</div>
        <div class="hint">worked, with the actual readings</div>
      </div>
      <div id="calcs">
        <div class="hint">waiting for a record…</div>
      </div>
    </div>
  </div>

</div>

<script>
var CLR=['#34d399','#fbbf24','#fb7185'];
var NAM=['NORMAL','WARNING','IMMINENT'];
var MSG=[
 'Nothing on the slope has crossed a threshold: distance and both probes are inside the safe band.',
 'A threshold has been crossed — the displacement, the moisture or the rain forecast. Prepare, and check the slope on site.',
 'Failure indicated — evacuate and do not approach the slope.'
];
/* the firmware computes four levels internally; the page shows three.
   0 NORMAL -> NORMAL   1 WATCH and 2 WARNING -> WARNING   3 IMMINENT -> IMMINENT */
function map3(s){ s = s|0; return s <= 0 ? 0 : (s >= 3 ? 2 : 1); }
var FWV=['NORMAL','WATCH','WARNING','IMMINENT'];
/* what a person standing at the roadside needs to read, in three lines */
var PLAIN=[
 ['Nothing needs to be done.',
  'The ground is holding the slope. No one has to move, and no one has to be called.'],
 ['Tell the panchayat, keep people off the slope.',
  'One threshold has been crossed: the crack has opened, the soil has got wetter, or heavy rain is forecast.'],
 ['Move people away from the slope now.',
  'The slope is close to failure. Leave the area below it and call the panchayat.']
];
var hist=[],MAXH=70,lastOk=0,lastSample=null;
var rainSeries=[],rainThr=null,rainSum=null;
function $(i){return document.getElementById(i)}
function fx(v,d){return (v==null||isNaN(v))?'—':Number(v).toFixed(d)}
function dash(){return '—'}

/* ---------------- chart ---------------- */
/* ---- next 24 h trigger strip ------------------------------------------
 * Bars = rainfall per hour, the line = the alarm level for the CURRENT soil
 * moisture. The question a reader actually has is "when would it trip?", so
 * the caption names the hour at which the running total reaches the line. */
function drawRain(){
 var c=$('rainChart'); if(!c)return;
 var dpr=Math.min(2,window.devicePixelRatio||1), W=c.clientWidth||600, H=110;
 c.width=Math.round(W*dpr); c.height=Math.round(H*dpr);
 var x=c.getContext('2d'); x.setTransform(dpr,0,0,dpr,0,0);
 x.clearRect(0,0,W,H);
 var s=rainSeries||[], n=s.length;
 if(!n){ x.fillStyle='rgba(142,160,187,.8)'; x.font='12px ui-monospace,monospace';
         x.fillText('no forecast yet',8,H/2); return; }
 var thr=(rainThr==null?103:rainThr);
 var cum=[], run=0;
 for(var i=0;i<n;i++){ run+=Number(s[i].mm||0); cum.push(run); }
 var top=Math.max(thr, cum[n-1])*1.12 || 1;
 var padB=16, padT=8, bw=W/n;
 var yOf=function(v){ return H-padB-((v/top)*(H-padB-padT)); };
 /* hourly bars (scaled to the same axis as the cumulative line would hide
    them, so bars show mm/h on their own small scale at the bottom third) */
 var maxBar=Math.max.apply(null,s.map(function(o){return Number(o.mm||0)}))||1;
 for(i=0;i<n;i++){
   var h=(Number(s[i].mm||0)/maxBar)*(H*0.22);
   x.fillStyle='rgba(34,211,238,.45)';
   x.fillRect(i*bw+1, H-padB-h, Math.max(1,bw-2), h);
 }
 /* cumulative curve */
 x.beginPath();
 for(i=0;i<n;i++){ var X=i*bw+bw/2, Y=(H-padB)-((cum[i]/top)*(H-padB-padT));
                   i?x.lineTo(X,Y):x.moveTo(X,Y); }
 x.strokeStyle='#22d3ee'; x.lineWidth=2.2; x.lineJoin='round'; x.stroke();
 /* alarm level */
 var yl=(H-padB)-((thr/top)*(H-padB-padT));
 x.setLineDash([5,4]); x.strokeStyle='rgba(251,191,36,.9)'; x.lineWidth=1.5;
 x.beginPath(); x.moveTo(0,yl); x.lineTo(W,yl); x.stroke(); x.setLineDash([]);
 x.fillStyle='rgba(251,191,36,.95)'; x.font='11px ui-monospace,monospace';
 x.fillText('alarm '+Math.round(thr)+' mm', 4, yl-5);
 /* hour ticks every 6 h */
 x.fillStyle='rgba(142,160,187,.75)'; x.font='10px ui-monospace,monospace';
 for(i=0;i<n;i+=6) x.fillText(s[i].t, i*bw+2, H-4);
}
function sizeCanvas(){
 var c=$('spark'),w=c.clientWidth||700,dpr=Math.min(2,window.devicePixelRatio||1);
 c.width=Math.round(w*dpr);c.height=Math.round(200*dpr*0.75);
}
function draw(){
 var c=$('spark'),x=c.getContext('2d'),W=c.width,H=c.height;
 x.clearRect(0,0,W,H);
 if(!hist.length)return;
 var mn=Math.min.apply(null,hist),mx=Math.max.apply(null,hist);
 if(mx-mn<0.5){var m0=(mx+mn)/2;mn=m0-0.5;mx=m0+0.5}
 var pad=(mx-mn)*0.35+0.25;mn-=pad;mx+=pad;
 var n=hist.length,px=function(i){return n<2?W-6:3+i*(W-6)/(n-1)},
     py=function(v){return H-10-((v-mn)/(mx-mn))*(H-20)};
 /* grid + value labels */
 x.strokeStyle='rgba(148,163,184,.14)';x.lineWidth=1;
 x.fillStyle='rgba(142,160,187,.85)';x.font=Math.round(H*0.055)+'px ui-monospace,monospace';
 for(var g=0;g<4;g++){
   var y=16+g*(H-34)/3;x.beginPath();x.moveTo(0,y);x.lineTo(W,y);x.stroke();
   var val=mx-(mx-mn)*g/3;
   x.fillText(val.toFixed(1)+' mm',6,(g===0?y+15:y-6))}
 var grd=x.createLinearGradient(0,0,0,H);
 grd.addColorStop(0,'rgba(34,211,238,.35)');grd.addColorStop(1,'rgba(34,211,238,0)');
 x.beginPath();x.moveTo(px(0),H);
 for(var i=0;i<n;i++)x.lineTo(px(i),py(hist[i]));
 x.lineTo(px(n-1),H);x.closePath();x.fillStyle=grd;x.fill();
 x.beginPath();
 for(i=0;i<n;i++){var X=px(i),Y=py(hist[i]);i?x.lineTo(X,Y):x.moveTo(X,Y)}
 x.strokeStyle='#22d3ee';x.lineWidth=2.6;x.lineJoin='round';x.stroke();
 x.beginPath();x.arc(px(n-1),py(hist[n-1]),5,0,7);x.fillStyle='#a3e635';x.fill();
}

/* ---------------- calculations panel ---------------- */
function calcHTML(d){
 var c=d._calc||{},out='',k=function(s){return '<span class="k">'+s+'</span>'};
 if(c.disp){
  out+='<div class="eqName">displacement</div><div class="eq">'
     + 'baseline − distance &nbsp;=&nbsp; <span class="n">'+fx(c.disp.baseline,1)+'</span> − <span class="n">'+fx(c.disp.dist,1)+'</span>'
     + ' &nbsp;=&nbsp; <span class="ok">'+fx(c.disp.value,2)+' mm</span></div>';
 }
 if(c.fos){
  var f=c.fos; agree=(f.agree===true)?'<span class="ok">✓ matches firmware '+fx(f.firmware,2)+'</span>'
        :(f.agree===false?'<span class="bad">≠ firmware '+fx(f.firmware,2)+'</span>':'<span class="dim">firmware value not published</span>');
  out+='<div class="eqName">strength margin (FoS) · infinite slope</div><div class="eq">'
     + 'FoS = [ c′ + ('+k('γ')+' − m·'+k('γw')+')·D·cos²β·tanφ′ ] / [ '+k('γ')+'·D·cosβ·sinβ ]<br>'
     + '&nbsp;&nbsp;m&nbsp;=&nbsp;θ/θsat&nbsp;=&nbsp;'+fx(f.theta,1)+'/42&nbsp;=&nbsp;<span class="n">'+fx(f.m,3)+'</span><br>'
     + '&nbsp;&nbsp;num&nbsp;=&nbsp;4000 + (18000 − '+fx(f.m,3)+'·9810)·1.2·cos²28°·tan30° = <span class="n">'+fx(f.num,1)+'</span><br>'
     + '&nbsp;&nbsp;den&nbsp;=&nbsp;18000·1.2·cos28°·sin28° = <span class="n">'+fx(f.den,1)+'</span><br>'
     + '&nbsp;&nbsp;FoS&nbsp;=&nbsp;'+fx(f.num,1)+' / '+fx(f.den,1)+' = <span class="ok">'+fx(f.fos,3)+'</span> &nbsp; '+agree+'</div>';
 }
 if(c.theta){
  out+='<div class="eqName">crest − base soil</div><div class="eq">'
     + 'crest <span class="n">'+fx(c.theta.crest,2)+' %</span> · base <span class="n">'+fx(c.theta.base,2)+' %</span>'
     + ' → mean θ = <span class="n">'+fx(c.theta.mean,2)+' %</span>, spread = <span class="ok">'+fx(c.theta.spread,2)+' %</span>'
     + '<br><span class="dim">the spread is model input #2; it is why two probes are used</span></div>';
 }
 if(c.rain){
  var r=c.rain;
  out+='<div class="eqName">rain threshold · moisture-scaled</div><div class="eq">'
     + 'thr = 103 mm × (1 − 0.6·(base − 15)/30)<br>'
     + '&nbsp;&nbsp;&nbsp;&nbsp;= 103 × (1 − 0.6·('+(r.moisture==null?'—':fx(r.moisture,1))+' − 15)/30)'
     + ' = <span class="ok">'+fx(r.thr_eff,1)+' mm</span><br>'
     + '&nbsp;&nbsp;next 24 h = <span class="n">'+fx(r.next24,1)+' mm</span>'
     + (r.simulated?' <span class="dim">(simulated)</span>':' <span class="dim">(live forecast)</span>')+'</div>';
 }
 if(d.stateRaw!=null){
  var rainRaw=(d._stateRain!=null?d._stateRain:0);
  var raw=Math.max(d.stateRaw,rainRaw);
  var shown=map3(raw);
  out+='<div class="eqName">state · three levels on this page</div><div class="eq">'
     + 'firmware <span class="n">'+FWV[d.stateRaw]+'</span> ('+d.stateRaw+')'
     + (rainRaw!==d.stateRaw?(' vs rain <span class="n">'+FWV[rainRaw]+'</span> ('+rainRaw+')'):'')
     + ' &nbsp;→&nbsp; taken = <span class="n">'+FWV[raw]+'</span>'
     + ' &nbsp;→&nbsp; shown = <span class="ok">'+NAM[shown]+'</span>'
     + '<br><span class="dim">map: 0 NORMAL → NORMAL · 1 WATCH and 2 WARNING → WARNING · 3 IMMINENT → IMMINENT</span>'
     + '<br><span class="dim">rain may raise the state, never lower it</span></div>';

  if(c.theta){
   out+='<div class="eqName">why the two probes</div><div class="eq">'
      + 'F_THETA_SPREAD = |crest − base| = <span class="ok">'+fx(c.theta.spread,2)+' %</span>'
      + '<br><span class="dim">the same mean moisture with a flat or a steep gradient is a different slope</span></div>';
  }
 }
 return out||'<div class="hint">no calculation inputs in this record — connect the slope node or publish distance and soil to the cloud.</div>';
}

/* ---------------- render ---------------- */
function render(d){
 var fwState=(d.stateRaw!=null?d.stateRaw:(d.state==null?0:d.state|0));
 var st=map3(d.state==null?0:d.state);
 var col=CLR[st]||CLR[0];
 $('stateName').textContent=NAM[st]||'—';
 $('stateName').style.color=col;
 $('stateMsg').textContent=d._stale?'This is the last valid record. The live feed is not reachable.'
   :(MSG[st]||'—');

 $('stateTile').style.borderColor=col;
 $('stateTile').style.background='rgba(255,255,255,.03)';
 $('plainAction').textContent=PLAIN[st][0];
 $('plainAction').style.color=col;
 $('plainWhy').textContent=PLAIN[st][1];
 $('fos').textContent=fx(d.fos,2);
 $('fos').style.color=col;
 $('fosWhy').textContent=(d.fos==null)?'strength margin'
   :(d.fos>=1 ? Math.round((d.fos-1)*100)+' % spare strength'
              : 'margin gone — ' + Math.round((1-d.fos)*100) + ' % short');

 /* ---- the two readings that matter: distance and soil ---- */
 var dispV=((d._calc&&d._calc.disp)?d._calc.disp.value:d.disp);
 $('distBig').innerHTML=(d._distA==null?'— <small>not in cloud telemetry</small>'
   :fx(d._distA,1)+' <small>mm</small>');
 var base=(d._calc&&d._calc.disp)?d._calc.disp.baseline:null;
 $('distSub').textContent=(d._distA==null)
   ? 'raw range from the VL53L0X on the crack — the gateway must publish distA in its telemetry'
   : 'baseline '+fx(base,1)+' mm  ·  '+(dispV==null?'—':((dispV>=0?'+':'')+fx(dispV,2)))+' mm since baseline';

 $('soilCrest').innerHTML=(d._soilA==null?'— <small>not in telemetry</small>':fx(d._soilA,2)+' <small>%</small>');
 $('soilBase').innerHTML=(d._soilB==null?'— <small>not in telemetry</small>':fx(d._soilB,2)+' <small>%</small>');
 $('soilSub').textContent=((d._soilA==null||d._soilB==null))
   ? 'the probes sit on node 1 — the record published must carry soilA / soilB (11 Dec firmware or later)'
   : 'spread '+fx(Math.abs(d._soilA-d._soilB),2)+' %  ·  mean '+fx((d._soilA+d._soilB)/2,2)+' %';

 $('disp').innerHTML=fx(dispV,2)+' <small>mm</small>';
 $('spread').innerHTML=((d._soilA==null||d._soilB==null)?'—'
   :fx(Math.abs(d._soilA-d._soilB),2)+' <small>%</small>');
 $('rssi').innerHTML=(d.rssi==null?'—':fx(d.rssi,0)+' <small>dBm</small>');
 $('rssim').textContent='LoRa 433 MHz'+(d.snr!=null?' · SNR '+fx(d.snr,1)+' dB':'');

 $('pdist').textContent=(d._distA==null?'—':fx(d._distA,1)+' mm');
 $('psoil').textContent=((d._soilA==null||d._soilB==null)?'—'
   :fx(d._soilA,1)+' / '+fx(d._soilB,1)+' %');

 /* raw table */
 $('r-distA').innerHTML=d._distA==null?'— <small>not in cloud telemetry</small>':fx(d._distA,1)+' <small>mm</small>';
 $('r-distB').innerHTML=d._distB==null?'— <small>not in cloud telemetry</small>':fx(d._distB,1)+' <small>mm</small>';
 $('r-base').innerHTML=(d._calc&&d._calc.disp)?fx(d._calc.disp.baseline,1)+' <small>mm</small>':'—';
 $('r-soilA').innerHTML=d._soilA==null?'— <small>not in telemetry</small>':fx(d._soilA,2)+' <small>%</small>';
 $('r-soilB').innerHTML=d._soilB==null?'— <small>not in telemetry</small>':fx(d._soilB,2)+' <small>%</small>';
 $('r-spread').innerHTML=(d._calc&&d._calc.theta)?fx(d._calc.theta.spread,2)+' <small>%</small>':'—';
 $('r-tilt').innerHTML=d._tilt==null?'— <small>not fitted (ENABLE_IMU 0)</small>':fx(d._tilt,2)+' <small>deg</small>';
 $('r-fault').innerHTML=(d._faultA==null&&d._faultB==null)?'— <small>not published</small>'
   :((d._faultA|0)+' / '+(d._faultB|0)+' / '+(d._faultIMU|0));
 $('r-up').innerHTML=(d._uptime==null)?'—':(function(u){
   u=Math.round(u);var hh=Math.floor(u/3600),mm=Math.floor(u%3600/60),ss=u%60;
   return (hh?hh+' h ':'')+(hh||mm?mm+' m ':'')+ss+' s'}(d._uptime));
 $('r-radio').innerHTML=((d.rssi==null?'—':fx(d.rssi,0)+' dBm')+' / '+(d.snr==null?'—':fx(d.snr,1)+' dB'));
 $('r-cnt').innerHTML=(d.count==null?'— <small>not published by LAN node</small>':d.count);
 $('r-state').innerHTML=FWV[fwState]+' <small>(firmware '+fwState+', model '+((d._model==null)?'—':d._model)+')</small>';
 $('r-src').innerHTML=(d._source||'—')+' · <small>'+(d._ip||d._slopeIp||'—')+'</small>';

 /* rain card */
 if(d._rain){
  var r=d._rain;
  $('rain24').textContent=fx(r.next24,1)+' mm';
  $('rainPast').textContent=fx(r.past24,1)+' mm';
  var thrEff=(r.thr_eff_mm!=null)?r.thr_eff_mm:r.thr_mm_24h;
  $('rainThr').textContent=fx(thrEff,0)+' mm';
  $('rainThr').title='Caine 24 h threshold '+fx(r.thr_mm_24h,0)+' mm, moisture-scaled to '+fx(thrEff,0)+' mm';
  var b=$('rainBadge');
  b.textContent=r.simulated?'SIMULATED':'LIVE API';
  b.style.color=r.simulated?'#fbbf24':'#34d399';
  b.style.borderColor=r.simulated?'rgba(251,191,36,.45)':'rgba(52,211,153,.45)';
  if(r.simulated&&document.activeElement!==$('rainSlider')){$('rainSlider').value=Math.round(r.next24)}
  $('rainNote').textContent=r.simulated
    ?''
    :'Open-Meteo open-source API · hourly forecast for '+r.site
     +' · CC BY 4.0 · cached 10 min.';
  $('prain').textContent=fx(r.past24+r.next24,1)+' mm';
  $('pthr').textContent=fx(thrEff,0)+' mm';
  /* next-24h trigger strip */
  rainSeries=(r.series&&r.series.length)?r.series:[];
  rainThr=thrEff;
  drawRain();
  var cum=0,i=0,hit=-1;
  for(i=0;i<rainSeries.length;i++){ cum+=Number(rainSeries[i].mm||0);
    if(hit<0&&cum>=thrEff)hit=i; }
  $('rainTrig').textContent=(hit>=0)
    ? 'Cumulative rain reaches the '+fx(thrEff,0)+' mm alarm level at ~'
      +rainSeries[hit].t+' ('+fx(cum,1)+' mm by then).'
    : 'Not enough rain in the next 24 h: '+fx(r.next24,1)+' mm of the '
      +fx(thrEff,0)+' mm needed'+(r.peak_hourly?' · heaviest hour '
      +fx(r.peak_hourly,1)+' mm':'')+'.';
 }

 /* source + live pill */
 if(d._source==='cloud'){$('src').textContent='ThingsBoard cloud';}
 else if(d._source==='lan'){$('src').textContent='Edge gateway (LAN)';}
 else{$('src').textContent='offline';}
 /* ---- connected / not connected ---- */
 var ageS=(d._age_s==null?0:d._age_s);
 var empty=(d.fos==null&&d.count==null);
 if(d._stale&&empty){
  /* no record has ever been received - not "last known", just absent */
  $('dot').className='dot off';
  $('ltxt').textContent='NOT CONNECTED';
  $('offline').style.display='block';
  $('offlineTxt').innerHTML='No reading has been received yet. The device has not published to the cloud, '
    +'so nothing below is a measurement.';
  $('stateName').textContent='NO DATA';
  $('stateName').style.color='#94a3b8';
  $('stateTile').style.borderColor='rgba(148,163,184,.35)';
  $('plainAction').textContent='Nothing is being shown — which is the honest state.';
  $('plainWhy').textContent='No reading has arrived, so the page has nothing to say about the ground.';
  $('plainAction').style.color='#94a3b8';
  $('stateMsg').textContent='Waiting for the first record.';
 } else if(d._stale){
  $('dot').className='dot off';
  $('ltxt').textContent='NOT CONNECTED';
  $('offline').style.display='block';
  $('offlineTxt').innerHTML='Last reading <b>'
    + (ageS<120 ? Math.round(ageS)+' seconds' : Math.round(ageS/60)+' minutes')
    + ' ago</b>' + (d._ts ? (' &middot; ' + new Date(d._ts).toLocaleTimeString()) : '')
    + ' — the values below are the last ones received.';
  $('stateMsg').textContent='Last known reading. The node is not connected right now.';
  $('plainAction').textContent='LAST KNOWN: '+PLAIN[st][0];
 }else{
  $('dot').className='dot';
  $('ltxt').textContent='LIVE';
  $('offline').style.display='none';
 }

 $('calcs').innerHTML=calcHTML(d);

 if(d.disp!=null&&!isNaN(d.disp)){hist.push(Number(d.disp));if(hist.length>MAXH)hist.shift();draw()}
 if(hist.length){
  $('chartInfo').textContent=hist.length+' samples · '+fx(Math.min.apply(null,hist),1)+' – '
    +fx(Math.max.apply(null,hist),1)+' mm';
 }
 if(!d._stale&&d.fos!=null){lastOk=Date.now();
  try{localStorage.setItem('ss_last',JSON.stringify({t:Date.now(),d:d}))}catch(e){}}
}

/* ---------------- polling ---------------- */
function tick(){
 fetch('/api/latest?t='+Date.now(),{cache:'no-store'})
  .then(function(r){return r.json()})
  .then(function(d){if(d&&d.fos!=null)lastSample=d;render(d)})
  .catch(function(){
   var c=null;try{c=JSON.parse(localStorage.getItem('ss_last')||'null')}catch(e){}
   if(c&&c.d){
    var o={};for(var k in c.d)o[k]=c.d[k];
    o._stale=true;o._age_s=(Date.now()-c.t)/1000;render(o);
   }else if(Date.now()-lastOk>8000){
    $('dot').className='dot off';$('ltxt').textContent='NOT CONNECTED';
    $('offline').style.display='block';
    $('offlineTxt').innerHTML='This page cannot reach the server at all, and no earlier '
      +'reading is stored in this browser. Nothing is being shown — which is the honest state.';
    $('plainAction').textContent='NO DATA';
    $('plainAction').style.color='#fb7185';
   }
  });
}

/* ---------------- demo control ---------------- */
(function(){
 var sl=$('rainSlider'),tmr=null,ltr=null;
 function send(v){fetch('/api/scenario?sim='+encodeURIComponent(v)).then(function(){tick()}).catch(function(){})}
 /* the same slider value also has to reach the physical LCD on the gateway.
    node 2 has no web server, so it goes web -> ThingsBoard shared attribute
    "rainNow" -> node 2 polls it every 10 s and prints it on row 4 as SIM. */
 function postJSON(u,b){return fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},
                                       body:JSON.stringify(b)}).then(function(r){return r.json()})}
 function pushLcd(v){
  $('lcdStat').textContent='sending '+v+' mm/h to the LCD…';
  postJSON('/api/rain-override',{mm:(v==='live'?null:v)}).then(function(r){
    if(r.ok){
      $('lcdStat').textContent = r.sent==='auto'
        ? 'LCD row 4 released — it goes back to the Open-Meteo value (~) within 10 s'
        : 'LCD row 4 ← '+r.sent+' mm/h (SIM badge). Look at the board, not at this page.';
      $('lcdStat').style.color='#34d399';
    } else {
      $('lcdStat').textContent='LCD not updated — '+r.error;
      $('lcdStat').style.color='#fbbf24';
    }
  }).catch(function(e){
    $('lcdStat').textContent='LCD not updated — '+e;
    $('lcdStat').style.color='#fbbf24';
  });
 }
 sl.addEventListener('input',function(){
  $('rainBadge').textContent='SIMULATED';$('rainBadge').style.color='#fbbf24';
  clearTimeout(tmr);tmr=setTimeout(function(){send(sl.value)},180);
  clearTimeout(ltr);ltr=setTimeout(function(){pushLcd(sl.value)},450);   /* after the drag */
 });
 $('rainLive').addEventListener('click',function(){
  send('live');
  clearTimeout(ltr);pushLcd('live');
  $('lcdStat').textContent='releasing the LCD back to the API value…';
 });

 /* ---- mail the officials ---- */
 $('mailBtn').addEventListener('click',function(){
  var b=$('mailBtn');b.disabled=true;
  $('mailStat').textContent='sending…';$('mailStat').style.color='';
  postJSON('/api/alert',{kind:'both'}).then(function(r){
    b.disabled=false;
    if(r.ok){
      $('mailStat').textContent='sent to '+(r.to||[]).join(', ')+' — '+(r.subject||'');
      $('mailStat').style.color='#34d399';
    } else {
      $('mailStat').textContent='not sent — '+r.error;
      $('mailStat').style.color='#fbbf24';
    }
  }).catch(function(e){
    b.disabled=false;
    $('mailStat').textContent='not sent — '+e;$('mailStat').style.color='#fbbf24';
  });
 });
})();

sizeCanvas();draw();
window.addEventListener('resize',function(){sizeCanvas();draw();drawRain()});
tick();setInterval(tick,3000);
</script>
</body>
</html>"""

if os.path.exists(_TPL):
    INDEX_HTML = open(_TPL, encoding="utf-8").read()
else:
    INDEX_HTML = _EMBEDDED_HTML

app = Flask(__name__)
_cache = {"data": None, "at": 0.0, "source": None}

# How old a *measurement* may be before the page stops calling it live.
# ThingsBoard keeps serving the last stored value after a device goes offline,
# so the fetch succeeds while the data is frozen. Without this the dashboard
# would show an unplugged board's final reading as LIVE.
FRESH_S = float(os.environ.get("FRESH_S", "45"))


def sample_age_s(d):
    """Age of the measurement in seconds, from the device timestamp (ms)."""
    ts = d.get("_ts")
    if ts is None:
        return None
    try:
        return time.time() - float(ts) / 1000.0
    except (TypeError, ValueError):
        return None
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
        for k, alias in RAW_ALIAS.items():
            if k in out:
                out[alias] = out[k]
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
        # crest/base probes: the base one couples rain to how wet the slope is
        "_soilA": d.get("soilA"), "_soilB": d.get("soilB"),
        "_distB": d.get("distB"), "_r2": d.get("r2"), "_tilt": d.get("tilt"),
        "_faultA": d.get("faultA"), "_faultB": d.get("faultB"),
        "_faultIMU": d.get("faultIMU"), "_uptime": d.get("uptime"),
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
                if name == "cloud":
                    age = sample_age_s(d)
                    if age is not None and age > FRESH_S:
                        d["_stale"] = True
                        d["_age_s"] = round(age, 1)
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

_slope_cache = {"data": None, "at": 0.0}


def slope_extras(timeout=2.0):
    """Soil A/B and raw distance straight from the slope node, over the LAN."""
    if not SLOPE_URL:
        return None
    now = time.time()
    cached = _slope_cache["data"]
    if cached and (now - _slope_cache["at"]) < 3.0:
        return cached
    try:
        req = urllib.request.Request(SLOPE_URL + "/json",
                                     headers={"Cache-Control": "no-store"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            j = json.loads(r.read().decode())
    except Exception:
        return cached           # stale extras beat no extras
    feats = j.get("features") or []
    d = {"_soilA": j.get("soilA"), "_soilB": j.get("soilB"),
         "_distA": j.get("distA"), "_slopeIp": j.get("ip"),
         "_slopeDisp": (feats[4] if len(feats) > 4 else None),
         "_slopeAt": round(time.time(), 1)}
    _slope_cache.update(data=d, at=time.time())
    return d


# ---- physics constants: MUST match node_single.ino lines 595-599 ----------
FOS_PARAMS = {"c": 4000.0, "phi_deg": 30.0, "beta_deg": 28.0, "D": 1.2,
              "gamma": 18000.0, "gamma_w": 9810.0, "theta_sat": 42.0}
for _k, _env in (("c", "FOS_C"), ("phi_deg", "FOS_PHI"), ("beta_deg", "FOS_BETA"), ("D", "FOS_D")):
    if os.environ.get(_env):
        FOS_PARAMS[_k] = float(os.environ[_env])


def fos_calc(theta, c=None, phi=None, beta=None):
    """Infinite-slope factor of safety, recomputed here so the page can show it."""
    import math
    c = FOS_PARAMS["c"] if c is None else c
    phi = FOS_PARAMS["phi_deg"] if phi is None else phi
    beta = FOS_PARAMS["beta_deg"] if beta is None else beta
    D, g, gw, sat = FOS_PARAMS["D"], FOS_PARAMS["gamma"], FOS_PARAMS["gamma_w"], FOS_PARAMS["theta_sat"]
    b, p = math.radians(beta), math.radians(phi)
    m = max(0.0, min(1.0, float(theta) / sat))
    num = c + (g - m * gw) * D * math.cos(b) ** 2 * math.tan(p)
    den = g * D * math.cos(b) * math.sin(b)
    return {"theta": round(float(theta), 2), "m": round(m, 3),
            "num": round(num, 1), "den": round(den, 1), "fos": round(num / den, 3)}


def attach_calc(d):
    """Everything the page needs to *show* the arithmetic, not just the answer."""
    calc = {}
    dist_a = d.get("_distA")
    disp = d.get("_slopeDisp")
    if not isinstance(disp, (int, float)):
        disp = d.get("disp")
    if isinstance(dist_a, (int, float)) and isinstance(disp, (int, float)):
        calc["disp"] = {"baseline": round(dist_a + disp, 1), "dist": round(dist_a, 1),
                        "value": round(disp, 2)}
    if isinstance(d.get("vel"), (int, float)):
        calc["vel"] = {"value": round(d["vel"], 2), "n": 12}
    sa, sb = d.get("_soilA"), d.get("_soilB")
    if isinstance(sa, (int, float)) and isinstance(sb, (int, float)):
        theta = (sa + sb) / 2.0
        f = fos_calc(theta)
        fw = d.get("fos")
        if isinstance(fw, (int, float)):
            f["firmware"] = round(float(fw), 3)
            f["agree"] = abs(float(fw) - f["fos"]) <= 0.03
        calc["fos"] = f
        calc["theta"] = {"crest": round(float(sa), 2), "base": round(float(sb), 2),
                         "mean": round(theta, 2), "spread": round(abs(sa - sb), 2)}
    r = d.get("_rain") or {}
    if r:
        calc["rain"] = {"thr_dry": r.get("thr_mm_24h"), "moisture": r.get("moisture_pct"),
                        "thr_eff": r.get("thr_eff_mm"), "next24": r.get("next24"),
                        "past24": r.get("past24"), "simulated": r.get("simulated")}
    if calc:
        d["_calc"] = calc
    return d


def attach_rain(d):
    """Add the trigger (rain) to a sample and the state it implies.

    Safety asymmetry: rain can RAISE the reported state and never lower it.
    `state` stays exactly what the firmware decided - it is copied, never
    recomputed - and `_stateRain` is the rain-adjusted view shown beside it.
    """
    if weather_mod is None:
        return d
    try:
        rain = weather_mod.current(RAIN_LAT, RAIN_LON)
    except Exception as e:
        d["_rainError"] = "%s: %s" % (type(e).__name__, e)
        return d
    # base-probe saturation lowers the rain needed (a wet slope fails sooner)
    moist = None
    for k in ("_soilB", "_soilBase", "soilB"):
        if isinstance(d.get(k), (int, float)):
            moist = float(d[k]); break
    rain["moisture_pct"] = moist
    try:
        rain["thr_eff_mm"] = round(weather_mod.effective_threshold(rain, moist), 1)
    except Exception:
        pass
    rs = weather_mod.rain_state(rain, moist)
    fw = d.get("state")
    try:
        fw = int(fw)
    except (TypeError, ValueError):
        fw = 0
    d["stateRaw"] = fw
    d["_stateRain"] = max(fw, rs)
    d["_rain"] = rain
    return d


# --------------------------------------------------------------- alert mail
def _now_ist():
    t = time.gmtime(time.time() + IST)
    return time.strftime("%Y-%m-%d %H:%M", t) + " IST"


def _when(lab):
    """'21:00' -> 'near 21:00';  '+23 h' (simulated series) -> 'in about 23 h'."""
    if not lab:
        return "at an unknown hour"
    lab = str(lab)
    return ("in about " + lab[1:]) if lab.startswith("+") else ("near " + lab)


def _rain_hit(series, thr):
    """First hour whose running total reaches thr - the same rule the page uses."""
    run, peak = 0.0, None
    for pt in series or []:
        run += float(pt.get("mm") or 0.0)
        if peak is None and run >= thr:
            peak = (pt.get("t"), round(run, 1))
    return peak, round(run, 1)


PLAIN_STATE = {
    0: "The ground is holding the slope. No action needed.",
    1: "Watch: one indicator is drifting. Keep an eye on the site.",
    2: "Warning: the slope is marginal. Keep people and vehicles off the crest.",
    3: "IMMINENT: treat the slope as unsafe. Move away and close the road.",
}


def build_alert(kind="both", note=""):
    """Compose the mail from the SAME numbers the page shows - never re-typed."""
    d, _ = fetch_latest()
    d = attach_rain(d)
    d = attach_calc(d)
    rain = d.get("_rain") or {}
    state = d.get("stateRaw", d.get("state")) or 0
    try:
        state = int(state)
    except (TypeError, ValueError):
        state = 0
    sname = ["NORMAL", "WATCH", "WARNING", "IMMINENT"][max(0, min(3, state))]
    if d.get("fos") is None:
        sname = "NO READING"          # never dress an empty device as NORMAL
    thr = rain.get("thr_eff_mm")
    series = rain.get("series") or []
    hit, total = _rain_hit(series, thr) if thr else (None, None)
    age = d.get("_age_s")
    live = (not d.get("_stale")) and not d.get("_errors") and d.get("fos") is not None
    fos = d.get("fos")
    disp = d.get("_calc", {}).get("disp", {})
    soil_a, soil_b = d.get("_soilA"), d.get("_soilB")

    def line(label, value, unit=""):
        return "  %-26s %s%s" % (label + " ", value, unit)

    L = []
    L.append("SLOPE GUARD - landslide early warning")
    L.append("Site: %s   Gateway: %s" % (SITE_NAME, TB_DEVICE))
    L.append("Sent: %s" % _now_ist())
    L.append("")
    if kind in ("present", "both"):
        L.append("PRESENT - measured on the slope")
        if not live:
            L.append("  No live reading. The device is NOT connected right now; every")
            L.append("  number below is the last one it published, not a current value.")
        L.append(line("State", "%s (%d)" % (sname, state) if sname != "NO READING"
                      else "NO READING - nothing has been received"))
        L.append(line("Factor of safety", "%.2f  (stable at or above 1.00)" % fos if isinstance(fos, (int, float)) else "no reading"))
        if disp:
            L.append(line("Displacement", "%.2f mm since baseline" % disp.get("value", 0)))
            L.append(line("Distance (raw ToF)", "%.1f mm   baseline %.1f mm"
                          % (disp.get("dist", 0), disp.get("baseline", 0))))
        if isinstance(soil_a, (int, float)) and isinstance(soil_b, (int, float)):
            L.append(line("Soil moisture", "crest %.1f %% / base %.1f %%" % (soil_a, soil_b)))
        rssi = d.get("rssi")
        L.append(line("Radio link", "LoRa 433 MHz, RSSI %s" %
                      (("%d dBm" % rssi) if isinstance(rssi, (int, float)) else "not reported")))
        L.append(line("Age of the reading", ("%d s" % round(age)) if age is not None else "unknown"))
        L.append("")
    if kind in ("forecast", "both"):
        L.append("NEXT 24 HOURS - forecast, NOT a measurement")
        L.append(line("Rain next 24 h", "%.1f mm" % (rain.get("next24") or 0)))
        L.append(line("Rain past 24 h", "%.1f mm" % (rain.get("past24") or 0)))
        if thr:
            if rain.get("moisture_pct") is not None:
                L.append(line("Alarm level", "%d mm  (for %.0f %% soil moisture)"
                              % (round(thr), rain["moisture_pct"])))
            else:
                L.append(line("Alarm level", "%d mm" % round(thr)))
        if hit:
            L.append(line("Reaches the level", "%s  (%.1f mm by then)"
                          % (_when(hit[0]), hit[1])))
        elif total is not None:
            L.append(line("Reaches the level", "not within 24 h  (%.1f mm forecast)" % total))
        if rain.get("peak_hourly"):
            L.append(line("Heaviest hour", "%.1f mm" % rain["peak_hourly"]))
        L.append(line("Source", "Open-Meteo hourly forecast (CC BY 4.0)"))
        L.append(line("State it implies", ["NORMAL", "WATCH", "WARNING", "IMMINENT"]
                      [weather_mod.rain_state(rain, rain.get("moisture_pct"))] if weather_mod else "-"))
        L.append("")
    L.append("WHAT THIS MEANS")
    L.append("  " + PLAIN_STATE.get(state, ""))
    if note:
        L.append("")
        L.append("NOTE FROM THE SENDER")
        L.append("  " + note)
    L.append("")
    L.append("About the numbers: displacement, soil moisture and the state are measured")
    L.append("on the slope and carried by LoRa 433 MHz to the gateway. Rainfall is a")
    L.append("forecast from the Open-Meteo API - this project has no rain gauge, so the")
    L.append("rain figures are modelled, not measured. The alarm level falls as the soil")
    L.append("gets wetter, because a wet slope fails on less rain.")
    text = "\n".join(L)

    subj_state = sname
    if hit:
        subj = "[SLOPE GUARD] %s - rain reaches the %d mm alarm level %s" % (
            subj_state, round(thr), _when(hit[0]))
    elif thr:
        subj = "[SLOPE GUARD] %s - %.0f mm forecast in 24 h, alarm at %d mm" % (
            subj_state, rain.get("next24") or 0, round(thr))
    else:
        subj = "[SLOPE GUARD] %s - slope status" % subj_state
    html = ("<div style=\"font:14px/1.5 ui-monospace,monospace;white-space:pre\">"
            + text.replace("&", "&amp;").replace("<", "&lt;") + "</div>")
    return subj, text, html


def smtp_send(subject, text, html=None):
    import smtplib
    import ssl
    from email.message import EmailMessage
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = MAIL_USER
    msg["To"] = ", ".join(MAIL_TO)
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    ctx = ssl.create_default_context()
    if MAIL_PORT == 465:                     # implicit TLS, if 587 is blocked
        with smtplib.SMTP_SSL(MAIL_HOST, MAIL_PORT, timeout=15, context=ctx) as s:
            s.login(MAIL_USER, MAIL_PASS)
            s.send_message(msg)
        return
    with smtplib.SMTP(MAIL_HOST, MAIL_PORT, timeout=15) as s:
        s.ehlo()
        s.starttls(context=ctx)
        s.ehlo()
        s.login(MAIL_USER, MAIL_PASS)
        s.send_message(msg)


# -------------------------------------------------------------------- routes
@app.route("/")
def index():
    # the only piece of template logic: the device name in the header
    return Response(INDEX_HTML.replace("{{ device }}", TB_DEVICE), mimetype="text/html")


@app.route("/api/latest")
def api_latest():
    d, fallback = fetch_latest()
    # Two different kinds of "not live", and both must reach the page:
    #   fallback - this answer came from our own cache because every source failed
    #   age      - the source answered, but the device timestamp is older than FRESH_S
    # ThingsBoard happily keeps serving a frozen record forever, so the age check is
    # the only thing that stops an unplugged board's last reading looking LIVE.
    age = sample_age_s(d)
    aged = age is not None and age > FRESH_S
    if age is not None and (aged or d.get("_age_s") is None):
        d["_age_s"] = round(age, 1)
    d["_stale"] = bool(fallback or aged or d.get("_stale"))
    ex = slope_extras()
    if ex:
        # the slope node owns the sensors: its raw values win over a receiver's copy
        for k, v in ex.items():
            if v is not None or d.get(k) is None:
                d[k] = v
    d = attach_rain(d)
    d = attach_calc(d)
    if d.get("_stale") and "_age_s" not in d:
        d["_age_s"] = round(time.time() - _cache["at"], 1) if _cache["at"] else 0
    d["_fresh_s"] = FRESH_S
    return jsonify(d)


@app.route("/api/weather")
def api_weather():
    if weather_mod is None:
        return jsonify({"error": "rain module not available"}), 503
    r = weather_mod.current(RAIN_LAT, RAIN_LON)
    return jsonify(r)


@app.route("/api/scenario", methods=["GET", "POST"])
def api_scenario():
    """Demo control: set the scripted rainfall (mm / next 24 h), or clear it.

    GET  /api/scenario?sim=40     -> set 40 mm
    GET  /api/scenario?sim=live   -> back to the live forecast
    POST /api/scenario  {"sim": 40}
    """
    if weather_mod is None:
        return jsonify({"error": "rain module not available"}), 503
    mm = None
    if request.is_json:
        mm = (request.get_json(silent=True) or {}).get("sim")
    if mm is None:
        mm = request.args.get("sim")
    if mm in (None, "", "live"):
        weather_mod.set_sim(None)
    else:
        try:
            mm = max(0.0, min(300.0, float(mm)))
        except (TypeError, ValueError):
            return jsonify({"error": "sim must be a number or 'live'"}), 400
        weather_mod.set_sim(mm)
    r = weather_mod.current(RAIN_LAT, RAIN_LON)
    r["rainState"] = weather_mod.rain_state(r)
    return jsonify(r)


@app.route("/api/alert", methods=["GET", "POST"])
def api_alert():
    """Mail the present state AND the next-24 h outlook to the officials list.

    GET  -> is it configured, and who would get it
    POST {"kind": "both"|"present"|"forecast", "note": "..."} -> send
    """
    configured = bool(MAIL_USER and MAIL_PASS and MAIL_TO)
    if request.method == "GET":
        return jsonify({"configured": configured, "to": MAIL_TO,
                        "host": MAIL_HOST, "port": MAIL_PORT,
                        "missing": [k for k, v in (("MAIL_USER", MAIL_USER),
                                                   ("MAIL_PASS", MAIL_PASS),
                                                   ("MAIL_TO", MAIL_TO)) if not v]})
    if not configured:
        return jsonify({"ok": False, "error":
                        "mail not configured on the server: set MAIL_USER, MAIL_PASS, "
                        "MAIL_TO (Gmail needs a 16-character app password)"}), 400
    b = request.get_json(silent=True) or {}
    kind = (b.get("kind") or request.args.get("kind") or "both").lower()
    if kind not in ("both", "present", "forecast"):
        return jsonify({"ok": False, "error": "kind must be both|present|forecast"}), 400
    note = str(b.get("note") or "")[:300]
    try:
        subj, text, html = build_alert(kind, note)
        smtp_send(subj, text, html)
    except Exception as e:
        return jsonify({"ok": False, "error": "%s: %s" % (type(e).__name__, e)}), 502
    return jsonify({"ok": True, "to": MAIL_TO, "subject": subj, "kind": kind})


@app.route("/api/rain-override", methods=["GET", "POST", "DELETE"])
def api_rain_override():
    """Set the value the LCD shows on row 4, without touching the board.

    The website -> ThingsBoard SHARED attribute "rainNow" -> node 2 reads it
    every 10 s with its device token -> LCD row 4 (`SIM` badge).
    "auto" (or DELETE) hands the row back to the Open-Meteo value (`~`).
    """
    mm, clear = None, request.method == "DELETE"
    if request.method == "POST":
        b = request.get_json(silent=True) or {}
        mm = b.get("mm", b.get("v"))
        clear = mm in (None, "", "auto")
    elif request.method == "GET":
        mm = request.args.get("mm")
        clear = mm in (None, "", "auto")
    if not clear:
        try:
            mm = max(0.0, min(99.9, float(mm)))
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "mm must be a number, or 'auto'"}), 400
    try:
        dev = TB.get_device_id()
        val = "auto" if clear else round(mm, 2)
        TB._call("POST", "/api/plugins/telemetry/DEVICE/%s/attributes/SHARED_SCOPE" % dev,
                 {"rainNow": val}, auth=True)
    except Exception as e:
        return jsonify({"ok": False, "sent": None,
                        "error": "cloud write failed: %s: %s" % (type(e).__name__, e)}), 502
    return jsonify({"ok": True, "sent": val, "lcd_within_s": 10,
                    "note": "node 2 reads the shared attribute every 10 s"})


@app.route("/health")
def health():
    ok = (_cache["data"] is not None
          and (time.time() - _cache["at"]) < 30
          and not _cache["data"].get("_stale"))
    return jsonify({
        "ok": bool(ok),
        "source": _cache["source"],
        "cache_age_s": round(time.time() - _cache["at"], 1) if _cache["at"] else None,
        "config": {"gateway": bool(GATEWAY_URL), "cloud": bool(TB_USER and TB_PASS),
                   "slope_node": bool(SLOPE_URL), "device": TB_DEVICE, "tb_host": TB_HOST},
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
