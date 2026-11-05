"""Turns raw logs into the plain-language summaries the dashboards show."""
import json
from datetime import datetime, timedelta, timezone

MOOD_LABELS = {1: "Rough", 2: "Low", 3: "Okay", 4: "Good", 5: "Great"}


def day_bounds(date_str: str | None, tz_min: int, now: int) -> tuple[int, int, str]:
    """Start/end epoch for a local calendar day. tz_min = minutes east of UTC."""
    tz = timezone(timedelta(minutes=tz_min))
    if date_str:
        day = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=tz)
    else:
        local = datetime.fromtimestamp(now, tz)
        day = local.replace(hour=0, minute=0, second=0, microsecond=0)
    start = int(day.timestamp())
    return start, start + 86400, day.strftime("%Y-%m-%d")


def local_hour(ts: int, tz_min: int) -> float:
    dt = datetime.fromtimestamp(ts, timezone(timedelta(minutes=tz_min)))
    return dt.hour + dt.minute / 60


def meal_type_for(ts: int, tz_min: int) -> str:
    h = local_hour(ts, tz_min)
    if h < 4:
        return "snack"
    if h < 11:
        return "breakfast"
    if h < 16:
        return "lunch"
    if h < 21:
        return "dinner"
    return "snack"


# (meal type, hour it should clearly be logged by, with a grace period built in)
_MEAL_DUE_BY = [("breakfast", 12), ("lunch", 17), ("dinner", 22)]


def missed_meal_types(logged_types: set, hour_now: float) -> list[str]:
    """Meal types whose usual window has passed with nothing logged for them yet today."""
    return [kind for kind, due in _MEAL_DUE_BY if hour_now >= due and kind not in logged_types]


def glucose_state(value: int, low: int, high: int) -> str:
    if value < low:
        return "low"
    if value > high:
        return "high"
    return "in_range"


def trend(readings: list[dict]) -> str:
    """readings: oldest -> newest. Compare latest to ~20 minutes earlier."""
    if len(readings) < 2:
        return "unknown"
    latest = readings[-1]
    earlier = [r for r in readings if 600 <= latest["ts"] - r["ts"] <= 2400]
    if not earlier:
        return "unknown"
    diff = latest["mgdl"] - earlier[-1]["mgdl"]
    if diff >= 20:
        return "rising"
    if diff <= -20:
        return "falling"
    return "steady"


def time_in_range(readings: list[dict], low: int, high: int):
    if not readings:
        return None
    ok = sum(1 for r in readings if low <= r["mgdl"] <= high)
    return round(100 * ok / len(readings))


def glucose_events(readings: list[dict], low: int, high: int, urgent_high: int = 250) -> list[dict]:
    """Find episodes of low or very-high glucose. readings: oldest -> newest."""
    # Hysteresis: once an episode starts it only ends after a clear recovery (10 mg/dL past the
    # threshold). Without this, sensor noise around 70 would count as dozens of separate lows.
    events, current = [], None
    for r in readings:
        v = r["mgdl"]
        if current and current["kind"] == "low" and v < low + 10:
            kind = "low"
        elif current and current["kind"] == "high" and v > urgent_high - 10:
            kind = "high"
        else:
            kind = "low" if v < low else "high" if v > urgent_high else None
        if current and kind == current["kind"]:
            current["worst"] = min(current["worst"], r["mgdl"]) if kind == "low" else max(current["worst"], r["mgdl"])
            current["end_ts"] = r["ts"]
        else:
            if current:
                current["recovered_ts"] = r["ts"]
                events.append(current)
                current = None
            if kind:
                current = {"kind": kind, "ts": r["ts"], "worst": r["mgdl"], "end_ts": r["ts"], "recovered_ts": None}
    if current:
        events.append(current)
    return events


def status_banner(glucose: dict | None, meals_today: int, hour_now: float, shares: dict) -> dict:
    """One plain-language sentence for caretakers. Only uses data he shares."""
    if glucose and glucose.get("state") == "low":
        return {"level": "attention", "title": "Glucose is below range",
                "detail": f"Latest reading is {glucose['mgdl']} mg/dL. Check in, he may want company or help with the low steps."}
    if glucose and glucose.get("state") == "high":
        return {"level": "attention", "title": "Glucose is above range",
                "detail": f"Latest reading is {glucose['mgdl']} mg/dL."}
    parts = []
    if glucose:
        if glucose["age_min"] > 90:
            return {"level": "info", "title": "No recent glucose reading",
                    "detail": f"The last one was {glucose['age_min'] // 60} hours ago."}
        parts.append("Glucose is in range")
    if shares.get("share_meals"):
        parts.append(f"{meals_today} meal{'s' if meals_today != 1 else ''} logged today")
        # Rough expectation: breakfast by 11, lunch by 4 pm, dinner by 9 pm.
        expected = 0 if hour_now < 11 else 1 if hour_now < 16 else 2 if hour_now < 21 else 3
        if meals_today < expected:
            parts.append("a meal hasn't been logged yet")
    if not parts:
        return {"level": "info", "title": "Nothing shared yet",
                "detail": "He hasn't turned on sharing for any data."}
    return {"level": "ok", "title": "Doing well so far today", "detail": ". ".join(parts) + "."}


def week_patterns(meals: list[dict], events: list[dict], tz_min: int) -> list[str]:
    out = []
    dinners = [m["carbs"] for m in meals if m["meal_type"] == "dinner"]
    if len(dinners) >= 3 and max(dinners) - min(dinners) >= 30:
        out.append(f"Dinner carbs varied from {round(min(dinners))} g to {round(max(dinners))} g.")
    lows = [e for e in events if e["kind"] == "low"]
    if len(lows) >= 2:
        hours = sorted(local_hour(e["ts"], tz_min) for e in lows)
        if hours[-1] - hours[0] <= 3:
            mid = int(sum(hours) / len(hours))
            out.append(f"{len(lows)} lows happened around {_fmt_hour(mid)}.")
        else:
            out.append(f"{len(lows)} lows this week.")
    elif len(lows) == 1:
        out.append("1 low this week.")
    if not out:
        out.append("Nothing unusual stood out this week.")
    return out


def _fmt_hour(h: int) -> str:
    suffix = "am" if h < 12 else "pm"
    return f"{(h % 12) or 12} {suffix}"


def meal_row(row, photo_ok: bool = True) -> dict:
    return {
        "id": row["id"], "ts": row["ts"], "meal_type": row["meal_type"], "name": row["name"],
        "carbs": row["carbs"], "carbs_low": row["carbs_low"], "carbs_high": row["carbs_high"],
        "confidence": row["confidence"], "source": row["source"], "edited": bool(row["edited"]),
        "photo": row["photo"] if photo_ok else None,
        "items": json.loads(row["items"] or "[]"),
        "logged_by": row["logged_by"] if "logged_by" in row.keys() else None,
    }
