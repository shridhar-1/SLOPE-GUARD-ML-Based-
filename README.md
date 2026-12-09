# SLOPE-SENSE — the public website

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

## Run it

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
