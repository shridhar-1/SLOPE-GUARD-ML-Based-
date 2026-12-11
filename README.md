# SLOPE GUARD — the public website

One Flask app, two interchangeable data sources, one page.

```
                 ┌──────────────── cloud ────────────────┐
ESP32 gateway ──► ThingsBoard (MQTT/HTTPS uplink) ──► REST ─┐
     │                                                       ├──► this app ──► browser
     └───────────────────── LAN /json ────────────────────────┘
```

| Source | Needs | Works |
|---|---|---|
`lan` | `GATEWAY_URL` pointing at the board | only on the same network |
`cloud` | ThingsBoard account credentials | **from anywhere on the internet** |

Set both and it prefers the LAN (lowest latency, no auth), falls back to the
cloud, and falls back *again* to the last good sample marked **STALE**.

## Where does this run?

**On your laptop.** Not on the ESP32. The board only pushes numbers to
ThingsBoard; this Python program sits on your PC, pulls them back and serves a
web page. The terminal window and the browser are the same machine.

```
[ESP32] --outbound--> [ThingsBoard] <--HTTPS-- [app.py on your laptop] --> [browser]
```

Which means: stop the app and the board keeps working. The LCD and the alarm
never depend on this.

### What the 20×4 LCD shows now

```
SLOPE GUARD  GATEWAY      <- product name
NORMAL                    <- state decided on the slope, never here
FoS 1.51 S17/39%          <- PRESENT strength margin + both soil probes
NOW ~0.0 mm/h DRY         <- PRESENT rain rate from the weather API
```

Two different audiences, two different screens:

| | asks for | gets |
|---|---|---|
| **LCD** (traveller, ~30 s glance) | what is happening **now** | state word, FoS from the measured soil, rain rate right now |
| **website** (panchayat / officer) | what is coming | next 24 h, past 24 h, alarm level, trend |

The receiver asks Open-Meteo for `current=precipitation` — **not** the hourly
forecast — every 5 minutes (`WiFiClientSecure` + `HTTPClient`, no API key).
Row 4 flips to `NOW ~4.2 mm/h RAIN` while it is actually raining. The `~` is
deliberate: this project has no rain sensor, so the number is marked as
modelled and never dressed up as a measurement. No Wi-Fi → `NOW  --  no wifi`;
no packet from node 1 → `STALE  n s` wins over everything.

### Where the rain number comes from (say this correctly in the viva)

| | source | licence / cost |
|---|---|---|
| **Present rain rate** on the LCD | Open-Meteo **current** endpoint, `current=precipitation` | open-source weather API, free, **no API key** — open-meteo.com |
| **24 h forecast** on the website | Open-Meteo **hourly** endpoint, `hourly=precipitation` | same API, forecaster data licensed **CC BY 4.0** |
| **Alarm level** (55 mm today) | our own arithmetic on Caine's 1980 rainfall-intensity threshold, scaled by the measured base probe | this project's code, not the API |

Open-Meteo is not a commercial service and no key is embedded anywhere, which is
why the receiver can call it directly. It is *modelled* data, not a sensor: the
LCD prints `~` in front of an API value.

### Overriding the present rain value (demo / rehearsal)

The value can be pinned without re-flashing and without any weather:

```
http://<node2-ip>/rain?v=4.2       pin 4.2 mm/h   -> LCD row 4: SIM 4.2 mm/h RAIN
http://<node2-ip>/rain?v=0         pin dry        -> LCD row 4: SIM 0.0 mm/h DRY
http://<node2-ip>/rain?v=auto      back to the API
```

`GET /rain` with no argument reports what is being shown.
A pinned value is badged **`SIM`** on the LCD and `"rainSrc":"manual"` in
`/json`; an API value is badged `~` and reports `"api"`. The two can never be
confused on the screen, in the JSON, or in the serial log. For a whole demo you
can also set `#define RAIN_MANUAL 4.2f` at the top of the sketch.

The forecast still matters — it is what lets the website lift the state on wet
soil (rain threshold 55 mm at 38 % base moisture) — but that decision belongs
to the officer's screen, not to a person walking past the box.

## Run it (Windows, 60 seconds)

1. Extract `SLOPE_SENSE_FINAL.zip`, open the `webapp` folder.
2. Open `app.py` in Notepad / VS Code and fill the block at the top:
   ```python
   FILL_USER    = "madivalshridhar1@gmail.com"
   FILL_PASS    = "your password"
   FILL_GATEWAY = ""            # or "http://10.246.98.218" if the board is on
   ```
   Save.
3. Double-click **`run.bat`**. A black window opens and prints
   `Running on http://127.0.0.1:5000`.
4. Open Chrome → `http://localhost:5000`.

**Leave the black window open** while you demo — closing it stops the site.
If it closes instantly, Python is not on PATH: reinstall from python.org and
tick *Add python.exe to PATH*.

Same thing by hand, if you prefer a terminal:

```bat
cd path\to\webapp
python -m pip install flask
python app.py
```

## Run it (macOS / Linux)

```bash
pip install -r requirements.txt

# cloud (the one that works from any network)
TB_USER=your@mail TB_PASS=secret python3 app.py

# or board only, no account
GATEWAY_URL=http://10.246.98.218 python3 app.py
```

→ <http://localhost:5000>

## Configuration

| Variable | Default | Meaning |
|---|---|---|
`TB_HOST` | `https://eu.thingsboard.cloud` | **must match your server's URL** |
`TB_USER` / `TB_PASS` | — | your ThingsBoard login (tenant admin) |
`TB_DEVICE` | `SLOPE-SENSE-GW` | device name in ThingsBoard |
`GATEWAY_URL` | — | e.g. `http://10.246.98.218` |
`PORT` | `5000` | HTTP port |

## Endpoints

| Path | Purpose |
|---|---|
`/` | the dashboard |
`/api/latest` | normalised JSON: `fos vel disp eta state rssi snr count`, plus `_source`, `_stale`, `_age_s` |
`/health` | `{ok, source, cache_age_s, config{...}}` — answers "is it the board or the app?" in one call |

## Deploy it for real (10 minutes, free tier)

**Render / Railway / Fly.io** — any of them, same shape:

1. Push this folder to a GitHub repo.
2. New **Web Service** → build `pip install -r requirements.txt` →
   start `python app.py`. Render sets `$PORT` automatically — `app.py` reads it.
3. Add the environment variables from the table above.
4. Done: `https://slope-sense.onrender.com`.

Free tiers sleep after inactivity; the first request after sleep takes ~30 s.
For a viva, open the URL *before* you start presenting so it's warm.

## Deploy to Vercel (free, and the URL works from any phone)

Vercel detects Flask from `requirements.txt` — **no `vercel.json` routing hacks,
no `api/index.py`**. It just needs `app.py` at the root of the deployed folder
and a top-level `app` variable, which this project already has. `vercel.json`
only sets the region to `fra1` (Frankfurt, next to your EU ThingsBoard) and a
30 s function timeout.

**Dashboard route (easiest):**

1. Put the `webapp` folder in its own GitHub repo (or push the whole project
   and set **Root Directory = `webapp`** when importing).
2. <https://vercel.com/new> → import the repo.
3. Before clicking Deploy, open **Environment Variables** and add:

   | Name | Value |
   |---|---|
   `TB_USER` | your ThingsBoard email |
   `TB_PASS` | your ThingsBoard password |
   `TB_HOST` | `https://eu.thingsboard.cloud` |

   Do **not** set `GATEWAY_URL` — see the note below.
4. Deploy. You get `https://slope-sense.vercel.app`.

**CLI route:**

```bash
npm i -g vercel
cd webapp
vercel                 # preview URL
vercel env add TB_USER production
vercel env add TB_PASS production
vercel --prod          # live URL
```

### Three things to know before you demo it

**1. LAN mode cannot work on Vercel.** `10.246.98.218` is a private address on
your hotspot; Vercel's servers have no route to it. When deployed, only the
cloud source is real. That is why the env block above sets credentials only.

**2. There is no persistent cache on serverless.** Each cold start begins with
an empty cache, so the app fetches straight from ThingsBoard. If ThingsBoard
were down at that exact moment there'd be nothing to show — so the page now
remembers the last sample **in the browser** (`localStorage`) and labels it
**STALE** with the age. It never presents old numbers as live.

**3. Free Hobby tier is for non-commercial use** and sleeps when idle; the
first request after a quiet period takes a few seconds. Open your URL once
before you start presenting.

### Verified before shipping

Served through a real WSGI server (`gunicorn app:app`, the same contract
Vercel's function uses — no `app.run()`): `GET /` → 200, 10 535 bytes;
`GET /api/latest` → `{"_source":"lan","fos":1.46,"vel":11.2,"disp":2.3,...}`;
`GET /health` → `{"ok":true,"source":"lan"}`. Page JavaScript passes
`node --check`.

## Troubleshooting the live site

**`/` shows "Internal Server Error" but `/health` and `/api/latest` work.**
That is the missing `templates/` folder: Flask's `render_template()` raises
`TemplateNotFound` when the folder did not make it through a file-by-file
GitHub upload. `app.py` now embeds the page as a fallback string, so the file
works on its own — `templates/index.html` stays the editable source, and is
used automatically when it is present.

**How to check a deployment in three curls:**

```bash
curl -s https://YOUR-APP.vercel.app/health       # config seen by the function
curl -s https://YOUR-APP.vercel.app/api/latest   # is real data flowing
curl -s -o /dev/null -w '%{http_code}\n' https://YOUR-APP.vercel.app/   # the page
```

`/health` tells you *which* half is broken: `cloud:false` = credentials not set,
`ok:false, cache_age_s:null` = nothing fetched yet, 500 on `/` = page not served.

**Slow first load (3-5 s).** The app was trying the LAN source first and
waiting for a private address to time out. When Vercel runs the code it sets
`VERCEL=1`, and `app.py` now drops `GATEWAY_URL` automatically. You can also
just delete that env var.

## Unplugging the board (what the site does)

ThingsBoard keeps serving the **last stored value** after a device stops
reporting, so a naive dashboard shows a dead board as live forever. Two guards:

1. Every cloud sample is timestamped by the device (`ts` in the API response).
   If that timestamp is older than `FRESH_S` (45 s), the sample is marked
   `_stale` and the page shows the STALE panel with the age.
2. The browser keeps the last sample it rendered (`localStorage`) and falls back
   to it, labelled STALE, if the API itself is unreachable.

So: unplugging is safe, nothing is lost, and the page tells the truth about it.
ThingsBoard will show the device as **Inactive** about 30 s later — that is its
inactivity timer, not a fault.

## Why this design (and what it proves)

**The board is never exposed.** The site reads ThingsBoard, not the ESP32.
No port forwarding, no public IP, no inbound firewall rule — the device only
ever makes *outbound* connections, which is the only thing a mobile hotspot
can support (carrier-grade NAT).

**The alarm state is copied, never computed.** `state` comes from the ESP32
firmware through ThingsBoard; this app does not re-derive it. If the site is
down, the alarm still fires on the slope.

**Staleness is visible, not hidden.** When both sources fail, the page keeps
the last reading and labels it — with the age in seconds. A dashboard that
shows a frozen number as if it were live is worse than one that admits it.

**Credentials stay server-side.** `TB_USER`/`TB_PASS` live in the process
environment. The browser never receives a token, and the ThingsBoard API is
never called from the client.

## Talking points for the viva

- "Three surfaces, one decision: LCD on the box, HTTP on the LAN, this site on the internet — all reporting the state computed on the edge node."
- "The site has two sources; if the cloud is down it still works on the LAN, and if both are down it says so instead of lying."
- "No credentials, no device token and no IP address of the board appear in the HTML."

## What the page shows

The dashboard is deliberately split into **what the sensor said** and **what the
code did with it**. Every displayed number can be pointed at.

| Panel | Contents | Where it comes from |
|---|---|---|
| Hero | FoS ring with a plain-language sentence ("SAFE - nothing needs to be done") and a three-band legend, plus the ladder | `fos`, `state` |
| Old row | FoS ring, state word, three-step ladder (NORMAL → WARNING → IMMINENT), four headline pills | `fos`, `state` from the firmware; the page shows **three** levels: firmware 0 → NORMAL, 1 WATCH and 2 WARNING → WARNING, 3 IMMINENT → IMMINENT |
| Primary readings | the distance sensor in mm (raw time of flight) and both soil probes with their spread | `distA`, `soilA`, `soilB` — from the slope node over the LAN, or from cloud telemetry after the 11 Dec firmware |
| Second row | displacement since baseline, crest − base spread, radio link | `disp`, `rssi` / `snr` |
| Displacement trend | last 70 samples, drawn in the browser | `disp` on every poll — the page keeps the history, the node does the arithmetic |
| Rain forecast | next 24 h, past 24 h, alarm level; slider for the indoor demo | `/api/weather` → Open-Meteo + `weather.py` |
| **Raw sensor data** | ToF A and B in mm, baseline, crest / base moisture, spread, tilt, RSSI / SNR, faults, uptime, source and record age | as received, unsmoothed: LAN `/json` or cloud telemetry |
| **How every number is calculated** | displacement, the factor of safety with the readings substituted, the probe spread, the rain threshold, and the state mapping | `FOS_PARAMS` in `app.py`, identical to `node_single.ino` lines 595-599 |

The last panel is the one to point at during a viva. It shows, for example:

```
displacement   baseline − distance = 808.4 − 807.9 = 0.50 mm
FoS            m = 28.0/42 = 0.667
               num = 4000 + (18000 − 0.667·9810)·1.2·cos²28°·tan30° = 10189.8
               den = 18000·1.2·cos28°·sin28° = 8953.6
               FoS = 10189.8 / 8953.6 = 1.138   ✓ matches firmware 1.14
rain threshold 103 × (1 − 0.6·(38.6 − 15)/30) = 54.4 mm
state          max(firmware NORMAL, rain NORMAL) = NORMAL
```

`✓ matches firmware` is recomputed independently in Python from the two soil
readings. If the constants in `app.py` ever drift from the firmware, the line
turns red and says `≠ firmware` — a drift alarm for the constants, not decoration.

### `preview.html`

`python3 make_preview.py` rebuilds a **single self-contained copy** of the page
with one fixed sample record, so the design can be shown with no server and no
network. It carries a permanent *SAMPLE DATA* ribbon and reports the rain badge
as SIMULATED — a preview must never look like evidence.
