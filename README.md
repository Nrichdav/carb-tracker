# Carb Tracker

A private carb-tracking app for a person with Type 1 diabetes, with a simple dashboard for the people who look out for him.

- **Phone app** (installable web app): take a photo of a meal, get a carb *range*, correct it, save it. Also barcode scan, food search, one-tap favorites with a photo thumbnail, glucose and insulin entry, a mood check-in, a guided step-by-step "I feel low" flow with its own timer, a help screen with a call button, a Medical ID card and 988, and an optional **Simple mode** (bigger buttons, fewer choices on screen).
- **Home server**: runs the vision model on your own hardware, stores everything in one SQLite file, and serves the app and the dashboard. Nothing is sent to a third-party cloud.
- **Caretaker dashboard**: plain-language status, glucose-and-meals chart, meal feed with photos, alerts, a weekly summary that prints to PDF or CSV for the doctor, a way to send him a short note, a **Log for him** page a caretaker can use if he can't log something himself, **supply tracking** (sensors, pens, test strips) with due-date reminders, a **shift handoff log** between caretakers, and a **backup contact with escalation** if an urgent glucose alert goes unanswered.

Design mockups and the project write-up are in [`docs/`](docs/).

## How it works

```
Phone (PWA)  --HTTPS over home Wi-Fi / VPN-->  Home server (FastAPI + SQLite)
                                                   |-- Ollama + a local vision model   (what foods are on the plate?)
                                                   |-- local nutrition table           (how many carbs in that?)
                                                   `-- /dashboard  (caretakers)
```

The vision model only **names the foods and guesses the portions**. The carbs come from a local nutrition table (`server/app/nutrition.py`), and he can correct anything. Results are shown as a range with a confidence label. If the server is down or the model can't read the photo, the phone falls back to manual entry, and anything he logs while offline is queued and synced later.

## Quick start (development, no model needed)

```bash
cd server
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest                       # run the tests

export DATA_DIR=./data VISION_MODE=mock          # mock = a fixed sample meal instead of a real model
.venv/bin/python -m app.manage add-user --name Sam  --role user
.venv/bin/python -m app.manage add-user --name Alex --role caretaker
.venv/bin/python -m app.manage seed-demo         # optional: a week of fake data
.venv/bin/uvicorn app.main:app --port 8000
```

Open <http://localhost:8000/app/> (phone app, sign in as Sam) and <http://localhost:8000/dashboard/> (sign in as Alex).

## Real setup (Docker)

This uses the Ollama already installed on the host (it needs a vision-capable model; text-only models such as llama3.1 can't read photos). The container uses host networking so it can reach Ollama on `localhost` without exposing Ollama to your network.

```bash
ollama pull qwen2.5vl:7b                          # on the host, one time
docker compose up -d --build
docker compose exec app python -m app.manage add-user --name Sam  --role user
docker compose exec app python -m app.manage add-user --name Alex --role caretaker
```

Your user must be allowed to talk to Docker (`sudo usermod -aG docker $USER`, then log out and in; note this is effectively root access) and the service must be running (`sudo systemctl enable --now docker`). Or skip Docker and run it natively as in the quick start, with `VISION_MODE=ollama`.

- **Hardware:** with an NVIDIA GPU (8 GB VRAM is enough for a 7B vision model) answers take a few seconds. On CPU only, expect 20 to 60 seconds per photo, or use a smaller vision model such as `gemma3:4b` by changing `VISION_MODEL`.
- **One `user` account.** The app tracks one person. Everyone else is a `caretaker`. Each caretaker has their own login, and you can revoke one by resetting their password (`reset-password`) or deleting the row.
- **Backups:** everything is in the `/data` volume (`carbtracker.db` plus `photos/`). Back it up regularly, and encrypt the disk.

### Reaching it from the phone

Do **not** forward a port from your router to the internet. Use a private network instead:

1. Install [Tailscale](https://tailscale.com) on the server and on every phone. The server then has a private address that only your devices can reach.
2. Run `tailscale serve --https=443 http://localhost:8000` on the server. This gives you a real `https://` address on your private network.
3. On the phone, open `https://<server-name>.<tailnet>.ts.net/app/` and choose "Add to Home Screen".

HTTPS matters: browsers only allow the **live camera barcode scanner** and the **offline cache (service worker)** on HTTPS. Taking meal photos works either way. If the scanner isn't available, he can type the number under the barcode.

## Configuration

Environment variables (see `server/app/config.py`):

| Variable | Purpose | Default |
|---|---|---|
| `DATA_DIR` | Database and photos | `./data` |
| `VISION_MODE` | `ollama` or `mock` | `ollama` |
| `OLLAMA_URL`, `VISION_MODEL` | Where the model runs, and which one | `http://localhost:11434`, `qwen2.5vl:7b` |
| `NTFY_URL` | Self-hosted [ntfy](https://ntfy.sh) topic for urgent glucose push alerts | off |
| `NIGHTSCOUT_URL`, `NIGHTSCOUT_TOKEN` | Advanced: pull CGM readings from your own Nightscout | off |
| `CGM_POLL_SECONDS` | How often to re-read a paired Dexcom/Libre account (see below) | `300` |
| `URGENT_LOW`, `URGENT_HIGH` | Push-alert thresholds (mg/dL) | `54`, `300` |

## Real-time glucose, from any CGM

The dashboard and urgent push alerts can run off his **actual sensor** instead of (or alongside) manual entry. No API key, no editing `docker-compose.yml`, no `.env` file — a caretaker (or him) opens **Settings → Glucose monitor** in the phone app, or **Glucose monitor** in the caretaker dashboard, picks the brand from a menu, and signs in with the same email and password already used in that brand's own app:

- **Dexcom G6 / G7** (US or outside-US)
- **Freestyle Libre 2 / 3** (via LibreLinkUp)

That's it — the server (`server/app/cgm.py`) does the rest: it checks the login immediately so pairing fails fast with a clear message if it's wrong, then re-reads that account every few minutes in the background (`CGM_POLL_SECONDS`, default 300) and feeds readings straight into the same glucose table manual entries use, so the dashboard chart, time-in-range, and the existing urgent-low/high push alert all pick them up automatically. It's read-only: this app can't change anything on the sensor or in his Dexcom/Libre account. The account password is encrypted at rest with a key that lives only on this server (`server/app/secrets_store.py`) — no one types or copies it.

**Eversense (implant):** Eversense doesn't offer a personal read-only "follow" API the way Dexcom and Libre do, so it isn't in the menu. The fallback is the advanced path below.

**Medtronic, or any sensor not in the menu above, via Nightscout (advanced, needs one-time setup):**

The app is brand-agnostic underneath — it can also just poll a [Nightscout](https://nightscout.github.io/) instance you run (`nightscout_loop` in `server/app/integrations.py`), and Nightscout has bridges for almost every sensor including Medtronic CareLink and Eversense-via-Glooko. `docker-compose.yml` has `mongo` + `nightscout` + `cgm-bridge` services ready to go, commented out. To turn it on:

1. Create a `.env` file next to `docker-compose.yml` (already in `.gitignore` — never commit sensor-account credentials):
   ```
   NIGHTSCOUT_API_SECRET=choose-a-long-random-string
   # then only the block for his actual sensor, e.g. for Eversense/Glooko:
   CGM_GLOOKO_EMAIL=his-glooko-email
   CGM_GLOOKO_PASSWORD=his-glooko-password
   ```
2. In `docker-compose.yml`, uncomment the `mongo`, `nightscout`, and `cgm-bridge` services, and uncomment the matching driver block inside `cgm-bridge`'s `environment:` (e.g. the Glooko lines for an Eversense implant).
3. Under the `app` service, uncomment `NIGHTSCOUT_URL: http://nightscout:1337` and set `NIGHTSCOUT_TOKEN` to the same value as `NIGHTSCOUT_API_SECRET`.
4. `docker compose up -d --build`.

Nightscout isn't exposed to your network or the internet — only the `app` and `cgm-bridge` containers can reach it.

## Caretaker tools

These live in the caretaker dashboard, under **Log for him** and **Settings**:

- **Log for him** — if he can't log a meal, glucose reading, or insulin dose himself, a caretaker can add it here. It's saved marked "logged by [caretaker's name]" so it's never confused with his own entries.
- **Supplies** — track anything replaced on a schedule (a sensor, a pen, test strips): add it once with how often it's replaced, tap "Replaced today" when it is, and it'll flag when something's due or overdue.
- **Shift handoff** — a running log between caretakers (not shown to him), for things like "ran low around 3pm, gave juice, recovered fine."
- **Backup contact & escalation** — a second contact and a number of minutes; if an urgent glucose alert hasn't resolved by then, a follow-up push names them as backup. This only affects push *wording* — it still goes out over the same `NTFY_URL` topic as the first alert (see Configuration below), it doesn't call or text anyone directly.
- **Missed-meal nudge** — a gentle push if nothing's been logged well past his usual breakfast, lunch, or dinner time. Toggle it off under caretaker Settings if it's not useful.

What's *shared* with caretakers (meals, glucose, insulin, mood) stays his call alone, set in his own app's Settings — caretakers can't change that, by design.

## Privacy and consent (by design)

- He decides what caretakers see, in the app's **Settings**: meals, glucose, insulin, mood icon, mood notes. **Insulin and mood notes are private by default.** The server enforces this, not just the screens, and the dashboard says when something isn't shared.
- Caretakers can't change his settings. Only the main account can.
- Push alerts for urgent readings are only sent if he shares glucose.
- No analytics, no third-party scripts, no external fonts or requests from either web app.
- Passwords use scrypt. Sessions are random tokens that expire after 90 days. Login attempts are rate limited.

## Safety notes

- Photo carb counts are **estimates**. The app shows a range, asks him to check it, and says so on screen. It **does not calculate insulin doses**. If you add that later, it needs his clinician's ratios and likely regulatory review.
- Urgent alerts are a convenience, not a medical alarm. Don't rely on them in place of his CGM's own alarms.
- The nutrition table is a small, approximate set of common foods (rounded from USDA FoodData Central). Extend or replace `FOODS` in `server/app/nutrition.py` for better coverage, and treat barcode entries as only as good as the label he typed in.
- This app supports tracking. It doesn't replace his care team. The help screen links to the 988 crisis line (US).

## Project layout

```
server/app/
  main.py          app setup, serves /app and /dashboard
  api.py           all API routes (auth, analyze, logging, dashboard)
  vision.py        talks to Ollama; parses the model's answer defensively
  nutrition.py     local food table, matching, carb range estimate
  insights.py      status banner, glucose episodes, weekly patterns
  integrations.py  optional ntfy push + Nightscout import
  cgm.py           pair/poll a Dexcom or LibreLinkUp account for real-time glucose
  secrets_store.py encrypts the paired CGM account's password at rest
  manage.py        add-user, reset-password, seed-demo
  static/app/      phone PWA (index.html, app.js, app.css, sw.js)
  static/dashboard/ caretaker dashboard
server/tests/      API and logic tests
docs/              write-up PDF and UI mockups
```

## Known limitations / next steps

- The live barcode scanner needs a browser with the `BarcodeDetector` API (Chrome on Android; not yet iPhone Safari) and HTTPS. Barcode products are learned one at a time from the label, since there's no offline product database.
- Photo accuracy depends on the vision model and on portion size. Test it on his real meals and adjust the food table before relying on it.
- Insulin dose suggestions and a native app are not built.
- Dexcom Share and LibreLinkUp are unofficial-but-widely-used "follower" APIs (the same ones other CGM-follower apps use); they can change without notice. If pairing starts failing, disconnect and reconnect in Settings — nothing else to debug. Eversense and Medtronic need the Nightscout path above.
- Alert "escalation" changes the push message, not the delivery channel — it's still one `NTFY_URL` topic. If your caretakers need truly separate phones/channels, give each their own push client subscribed to the same topic, or look at ntfy's own per-subscriber routing.
- Push alerts only cover urgent glucose. A "meal not logged" nudge isn't implemented.
