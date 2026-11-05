"""Optional outbound integrations. Everything here is off unless configured,
and both talk only to services you run yourself."""
import asyncio
import logging
import time

import httpx

from . import config, db, insights

log = logging.getLogger("carbtracker")

NUDGE_CHECK_SECONDS = 600


def send_push(title: str, message: str, priority: str = "high") -> None:
    """Push to a self-hosted ntfy topic. Silently skipped if NTFY_URL is unset."""
    if not config.NTFY_URL:
        return
    try:
        httpx.post(
            config.NTFY_URL,
            content=message.encode(),
            headers={"Title": title, "Priority": priority},
            timeout=5,
        )
    except httpx.HTTPError as exc:
        log.warning("push failed: %s", exc)


def _set_marker(conn, key: str, value: str | None) -> None:
    if value is None:
        conn.execute("DELETE FROM settings WHERE key = ?", (key,))
    else:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
    conn.commit()


def _get_marker(conn, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def maybe_alert_urgent_glucose(mgdl: int) -> None:
    """Push an alert for a dangerous reading, at most once every 30 minutes,
    and only if he shares glucose with caretakers. If it's still unresolved
    after the configured escalation window, send one more push naming the
    second contact, so someone who missed the first one still finds out."""
    conn = db.connect()
    try:
        s = db.get_settings(conn)
        now = int(time.time())
        urgent = not (config.URGENT_LOW < mgdl < config.URGENT_HIGH)
        if not urgent:
            _set_marker(conn, "urgent_episode_start", None)
            _set_marker(conn, "last_escalation_push", None)
            return
        if not config.NTFY_URL or not s["share_glucose"]:
            return
        episode_start = _get_marker(conn, "urgent_episode_start")
        if episode_start is None:
            episode_start = str(now)
            _set_marker(conn, "urgent_episode_start", episode_start)
        minutes_unresolved = (now - int(episode_start)) / 60
        kind = "low" if mgdl <= config.URGENT_LOW else "high"

        last_push = _get_marker(conn, "last_urgent_push")
        if not last_push or now - int(last_push) >= 1800:
            _set_marker(conn, "last_urgent_push", str(now))
            send_push(f"Glucose {kind}", f"Latest reading is {mgdl} mg/dL.", priority="urgent")

        last_escalation = _get_marker(conn, "last_escalation_push")
        if (
            s["contact2_name"]
            and minutes_unresolved >= max(5, int(s["escalation_minutes"]))
            and not last_escalation
        ):
            _set_marker(conn, "last_escalation_push", str(now))
            send_push(
                f"Still {kind} — please check on him",
                f"Glucose has been {kind} for about {int(minutes_unresolved)} minutes (now {mgdl} mg/dL). "
                f"If you can't reach him, try {s['contact2_name']}"
                + (f" ({s['contact2_phone']})" if s["contact2_phone"] else "") + ".",
                priority="urgent",
            )
    finally:
        conn.close()


def record_tz(tz_min: int) -> None:
    """Remembers the last timezone offset a phone or dashboard reported, so the
    background nudge check (which has no request to read it from) can tell
    what time it is for him."""
    conn = db.connect()
    try:
        _set_marker(conn, "last_tz_min", str(tz_min))
    finally:
        conn.close()


async def nudge_loop() -> None:
    """Checks every ~10 minutes for a meal window that's passed with nothing
    logged, and pushes one gentle reminder per meal per day -- not a medical
    alarm, just a nudge in case he or a caretaker forgot."""
    while True:
        await asyncio.sleep(NUDGE_CHECK_SECONDS)
        conn = db.connect()
        try:
            s = db.get_settings(conn)
            if not s["nudge_missed_meals"] or not s["share_meals"] or not config.NTFY_URL:
                continue
            tz_min = int(_get_marker(conn, "last_tz_min") or 0)
            now = int(time.time())
            day0, _, date_str = insights.day_bounds(None, tz_min, now)
            hour_now = insights.local_hour(now, tz_min)
            logged = {r["meal_type"] for r in conn.execute(
                "SELECT DISTINCT meal_type FROM meals WHERE ts >= ? AND ts < ?", (day0, day0 + 86400)
            )}
            for kind in insights.missed_meal_types(logged, hour_now):
                marker = f"nudge_sent_{date_str}_{kind}"
                if _get_marker(conn, marker):
                    continue
                _set_marker(conn, marker, "1")
                send_push("Meal not logged yet", f"No {kind} has been logged today. Worth checking in?", priority="default")
        except Exception as exc:  # keep the loop alive through transient failures
            log.warning("nudge check failed: %s", exc)
        finally:
            conn.close()


async def nightscout_loop() -> None:
    """Pull CGM readings from Nightscout every few minutes."""
    headers = {}
    params = {"count": 50}
    if config.NIGHTSCOUT_TOKEN:
        params["token"] = config.NIGHTSCOUT_TOKEN
    url = f"{config.NIGHTSCOUT_URL}/api/v1/entries/sgv.json"
    while True:
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.get(url, params=params, headers=headers)
                resp.raise_for_status()
                entries = resp.json()
            conn = db.connect()
            try:
                newest = None
                for e in entries:
                    ts, val = int(e["date"]) // 1000, int(e["sgv"])
                    cur = conn.execute(
                        "INSERT OR IGNORE INTO glucose(ts, mgdl, source) VALUES(?,?,'cgm')", (ts, val)
                    )
                    if cur.rowcount and (newest is None or ts > newest[0]):
                        newest = (ts, val)
                conn.commit()
            finally:
                conn.close()
            if newest and time.time() - newest[0] < 900:
                await asyncio.to_thread(maybe_alert_urgent_glucose, newest[1])
        except Exception as exc:  # keep polling through transient failures
            log.warning("nightscout poll failed: %s", exc)
        await asyncio.sleep(config.NIGHTSCOUT_POLL_SECONDS)
