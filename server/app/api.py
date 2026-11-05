"""HTTP API for the phone app and the caretaker dashboard."""
import json
import re
import secrets
import time

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import cgm, config, insights, integrations, nutrition, vision
from .db import get_db, get_settings, put_settings
from .security import (check_throttle, clear_failures, current_user, new_token, record_failure,
                       require_role, verify_password)

router = APIRouter(prefix="/api")

PHOTO_RE = re.compile(r"^[a-f0-9]{32}\.(jpg|png|webp)$")


def _now() -> int:
    return int(time.time())


def _ts(value: int | None) -> int:
    now = _now()
    if value is None:
        return now
    if value > now + 86400 or value < now - 400 * 86400:
        raise HTTPException(422, "That time doesn't look right.")
    return value


# ---------------------------------------------------------------- auth

class LoginIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=200)


@router.post("/login")
def login(body: LoginIn, request: Request, db=Depends(get_db)):
    key = f"{request.client.host if request.client else '?'}:{body.name.lower()}"
    check_throttle(key)
    row = db.execute("SELECT * FROM users WHERE name = ?", (body.name,)).fetchone()
    if not row or not verify_password(body.password, row["pw_hash"]):
        record_failure(key)
        raise HTTPException(401, "Wrong name or password")
    clear_failures(key)
    return {"token": new_token(db, row["id"]), "name": row["name"], "role": row["role"]}


@router.post("/logout")
def logout(request: Request, user=Depends(current_user), db=Depends(get_db)):
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.lower().startswith("bearer ") else request.query_params.get("t")
    db.execute("DELETE FROM tokens WHERE token = ?", (token,))
    db.commit()
    return {"ok": True}


@router.get("/me")
def me(user=Depends(current_user)):
    return {"name": user["name"], "role": user["role"]}


# ---------------------------------------------------------------- settings

class SettingsIn(BaseModel):
    share_meals: bool | None = None
    share_glucose: bool | None = None
    share_insulin: bool | None = None
    share_mood: bool | None = None
    share_mood_note: bool | None = None
    target_low: int | None = Field(None, ge=40, le=120)
    target_high: int | None = Field(None, ge=120, le=300)
    contact_name: str | None = Field(None, max_length=80)
    contact_phone: str | None = Field(None, max_length=30)
    contact2_name: str | None = Field(None, max_length=80)
    contact2_phone: str | None = Field(None, max_length=30)
    escalation_minutes: int | None = Field(None, ge=5, le=120)
    nudge_missed_meals: bool | None = None
    simple_mode: bool | None = None


@router.get("/settings")
def read_settings(user=Depends(current_user), db=Depends(get_db)):
    return get_settings(db)


@router.put("/settings")
def write_settings(body: SettingsIn, user=Depends(require_role("user")), db=Depends(get_db)):
    return put_settings(db, body.model_dump(exclude_none=True))


class CaretakerSettingsIn(BaseModel):
    """What a caretaker is allowed to set up without him: escalation contact
    and the missed-meal nudge. Everything about what's *shared* with
    caretakers stays his call alone -- see write_settings above."""
    contact2_name: str | None = Field(None, max_length=80)
    contact2_phone: str | None = Field(None, max_length=30)
    escalation_minutes: int | None = Field(None, ge=5, le=120)
    nudge_missed_meals: bool | None = None


@router.put("/settings/caretaker")
def write_caretaker_settings(body: CaretakerSettingsIn, user=Depends(require_role("caretaker")), db=Depends(get_db)):
    return put_settings(db, body.model_dump(exclude_none=True))


# ---------------------------------------------------------------- photo -> carbs

@router.post("/analyze")
async def analyze(photo: UploadFile = File(...), user=Depends(require_role("user"))):
    data = await photo.read(config.MAX_PHOTO_BYTES + 1)
    if len(data) > config.MAX_PHOTO_BYTES:
        raise HTTPException(413, "That photo is too large.")
    ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}.get(photo.content_type or "")
    if not ext:
        raise HTTPException(415, "Please use a JPEG, PNG or WebP photo.")
    name = f"{secrets.token_hex(16)}.{ext}"
    (config.PHOTO_DIR).mkdir(parents=True, exist_ok=True)
    (config.PHOTO_DIR / name).write_bytes(data)
    try:
        found = await vision.identify_foods(data)
    except vision.VisionUnavailable as exc:
        # 503 lets the phone fall back to manual entry. The photo is kept.
        raise HTTPException(503, {"message": str(exc), "photo": name}) from exc
    result = nutrition.estimate(found["items"], found["confidence"])
    result["photo"] = name
    return result


@router.get("/photos/{name}")
def photo(name: str, user=Depends(current_user), db=Depends(get_db)):
    if not PHOTO_RE.match(name):
        raise HTTPException(404)
    if user["role"] == "caretaker" and not get_settings(db)["share_meals"]:
        raise HTTPException(403, "Not shared")
    path = config.PHOTO_DIR / name
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})


@router.get("/foods/search")
def foods_search(q: str = Query("", max_length=60), user=Depends(current_user), db=Depends(get_db)):
    q = q.strip()
    results = [{"kind": "food", **f} for f in nutrition.search(q)]
    if q:
        like = f"%{q}%"
        for p in db.execute("SELECT * FROM products WHERE name LIKE ? LIMIT 8", (like,)):
            results.insert(0, {"kind": "product", "name": p["name"], "barcode": p["barcode"],
                               "carbs_per_serving": p["carbs"], "serving_desc": p["serving"] or "1 serving"})
    return results


class ProductIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    carbs: float = Field(ge=0, le=500)
    serving: str | None = Field(None, max_length=60)


@router.get("/barcode/{code}")
def barcode_get(code: str, user=Depends(current_user), db=Depends(get_db)):
    row = db.execute("SELECT * FROM products WHERE barcode = ?", (code,)).fetchone()
    if not row:
        raise HTTPException(404, "Not seen before")
    return dict(row)


@router.put("/barcode/{code}")
def barcode_put(code: str, body: ProductIn, user=Depends(require_role("user")), db=Depends(get_db)):
    if not re.fullmatch(r"\d{6,14}", code):
        raise HTTPException(422, "That doesn't look like a barcode.")
    db.execute(
        "INSERT INTO products(barcode, name, carbs, serving) VALUES(?,?,?,?) "
        "ON CONFLICT(barcode) DO UPDATE SET name=excluded.name, carbs=excluded.carbs, serving=excluded.serving",
        (code, body.name, body.carbs, body.serving),
    )
    db.commit()
    return {"barcode": code, **body.model_dump()}


# ---------------------------------------------------------------- logging (phone)

class MealIn(BaseModel):
    client_id: str = Field(min_length=8, max_length=64)
    ts: int | None = None
    tz: int = 0
    meal_type: str | None = Field(None, pattern="^(breakfast|lunch|dinner|snack)$")
    name: str = Field(min_length=1, max_length=200)
    items: list[dict] = Field(default_factory=list, max_length=30)
    carbs: float = Field(ge=0, le=1000)
    carbs_low: float | None = Field(None, ge=0, le=1000)
    carbs_high: float | None = Field(None, ge=0, le=1000)
    confidence: str | None = Field(None, pattern="^(low|medium|high)$")
    source: str = Field("manual", pattern="^(photo|barcode|search|favorite|manual)$")
    edited: bool = False
    photo: str | None = None
    favorite: bool = False


def _logged_by(user: dict) -> str | None:
    """None means he logged it himself. A caretaker's name otherwise, so the
    feed can say so and it's clear whose entry this was."""
    return user["name"] if user["role"] == "caretaker" else None


@router.post("/meals")
def add_meal(body: MealIn, user=Depends(current_user), db=Depends(get_db)):
    if body.photo and not PHOTO_RE.match(body.photo):
        raise HTTPException(422, "Bad photo reference")
    ts = _ts(body.ts)
    meal_type = body.meal_type or insights.meal_type_for(ts, body.tz)
    cur = db.execute(
        "INSERT OR IGNORE INTO meals(client_id, ts, meal_type, name, items, carbs, carbs_low, carbs_high,"
        " confidence, source, edited, photo, logged_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (body.client_id, ts, meal_type, body.name, json.dumps(body.items), body.carbs,
         body.carbs_low, body.carbs_high, body.confidence, body.source, int(body.edited), body.photo,
         _logged_by(user)),
    )
    if body.favorite and cur.rowcount:
        db.execute("INSERT INTO favorites(name, items, carbs, photo) VALUES(?,?,?,?)",
                   (body.name, json.dumps(body.items), body.carbs, body.photo))
    db.commit()
    row = db.execute("SELECT id FROM meals WHERE client_id = ?", (body.client_id,)).fetchone()
    return {"id": row["id"], "duplicate": cur.rowcount == 0}


@router.delete("/meals/{meal_id}")
def delete_meal(meal_id: int, user=Depends(current_user), db=Depends(get_db)):
    db.execute("DELETE FROM meals WHERE id = ?", (meal_id,))
    db.commit()
    return {"ok": True}


class GlucoseIn(BaseModel):
    ts: int | None = None
    mgdl: int = Field(ge=20, le=600)


@router.post("/glucose")
def add_glucose(body: GlucoseIn, tasks: BackgroundTasks, user=Depends(current_user), db=Depends(get_db)):
    db.execute("INSERT OR IGNORE INTO glucose(ts, mgdl, source, logged_by) VALUES(?,?,'manual',?)",
               (_ts(body.ts), body.mgdl, _logged_by(user)))
    db.commit()
    tasks.add_task(integrations.maybe_alert_urgent_glucose, body.mgdl)
    return {"ok": True}


class InsulinIn(BaseModel):
    ts: int | None = None
    units: float = Field(gt=0, le=200)
    kind: str = Field("rapid", pattern="^(rapid|long|other)$")


@router.post("/insulin")
def add_insulin(body: InsulinIn, user=Depends(current_user), db=Depends(get_db)):
    db.execute("INSERT INTO insulin(ts, units, kind, logged_by) VALUES(?,?,?,?)",
               (_ts(body.ts), body.units, body.kind, _logged_by(user)))
    db.commit()
    return {"ok": True}


class MoodIn(BaseModel):
    ts: int | None = None
    level: int = Field(ge=1, le=5)
    tags: list[str] = Field(default_factory=list, max_length=12)
    note: str | None = Field(None, max_length=1000)


@router.post("/mood")
def add_mood(body: MoodIn, user=Depends(require_role("user")), db=Depends(get_db)):
    tags = [t[:30] for t in body.tags]
    db.execute("INSERT INTO mood(ts, level, tags, note) VALUES(?,?,?,?)",
               (_ts(body.ts), body.level, json.dumps(tags), body.note))
    db.commit()
    return {"ok": True}


@router.get("/favorites")
def favorites(user=Depends(require_role("user")), db=Depends(get_db)):
    return [{"id": r["id"], "name": r["name"], "carbs": r["carbs"], "items": json.loads(r["items"]),
              "photo": r["photo"] if "photo" in r.keys() else None}
            for r in db.execute("SELECT * FROM favorites ORDER BY id DESC LIMIT 50")]


@router.delete("/favorites/{fav_id}")
def delete_favorite(fav_id: int, user=Depends(require_role("user")), db=Depends(get_db)):
    db.execute("DELETE FROM favorites WHERE id = ?", (fav_id,))
    db.commit()
    return {"ok": True}


@router.get("/today")
def today(tz: int = Query(0, ge=-840, le=840), user=Depends(require_role("user")), db=Depends(get_db)):
    """Everything the phone's home screen needs."""
    integrations.record_tz(tz)
    now = _now()
    start, end, date = insights.day_bounds(None, tz, now)
    s = get_settings(db)
    readings = [dict(r) for r in db.execute(
        "SELECT ts, mgdl FROM glucose WHERE ts >= ? ORDER BY ts", (now - 3 * 3600,))]
    latest = None
    if readings:
        last = readings[-1]
        latest = {"mgdl": last["mgdl"], "ts": last["ts"], "age_min": (now - last["ts"]) // 60,
                  "state": insights.glucose_state(last["mgdl"], s["target_low"], s["target_high"]),
                  "trend": insights.trend(readings)}
    meals = [insights.meal_row(r) for r in db.execute(
        "SELECT * FROM meals WHERE ts >= ? AND ts < ? ORDER BY ts", (start, end))]
    notes = [{"id": n["id"], "ts": n["ts"], "text": n["text"]} for n in db.execute(
        "SELECT id, ts, text FROM notes WHERE read = 0 ORDER BY ts DESC LIMIT 5")]
    return {"date": date, "glucose": latest, "spark": [{"ts": r["ts"], "v": r["mgdl"]} for r in readings],
            "meals": meals, "carbs_today": round(sum(m["carbs"] for m in meals), 1),
            "notes": notes, "settings": s}


@router.post("/notes/{note_id}/read")
def note_read(note_id: int, user=Depends(require_role("user")), db=Depends(get_db)):
    db.execute("UPDATE notes SET read = 1 WHERE id = ?", (note_id,))
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- caretaker dashboard

class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=300)


@router.post("/notes")
def send_note(body: NoteIn, user=Depends(require_role("caretaker")), db=Depends(get_db)):
    db.execute("INSERT INTO notes(ts, from_user, text) VALUES(?,?,?)", (_now(), user["id"], body.text.strip()))
    db.commit()
    return {"ok": True}


def _person(db) -> str:
    row = db.execute("SELECT name FROM users WHERE role='user' ORDER BY id LIMIT 1").fetchone()
    return row["name"] if row else "Your person"


def _shares(s: dict) -> dict:
    return {k: s[k] for k in ("share_meals", "share_glucose", "share_insulin", "share_mood", "share_mood_note")}


@router.get("/dashboard/today")
def dash_today(tz: int = Query(0, ge=-840, le=840), user=Depends(require_role("caretaker")), db=Depends(get_db)):
    integrations.record_tz(tz)
    now = _now()
    s = get_settings(db)
    start, end, date = insights.day_bounds(None, tz, now)
    low, high = s["target_low"], s["target_high"]
    out = {"person": _person(db), "date": date, "updated": now, "shared": _shares(s),
           "targets": {"low": low, "high": high}}

    glucose = None
    if s["share_glucose"]:
        day_readings = [dict(r) for r in db.execute(
            "SELECT ts, mgdl FROM glucose WHERE ts >= ? AND ts < ? ORDER BY ts", (start, end))]
        recent = [dict(r) for r in db.execute(
            "SELECT ts, mgdl FROM glucose WHERE ts >= ? ORDER BY ts", (now - 24 * 3600,))]
        if recent:
            last = recent[-1]
            glucose = {"mgdl": last["mgdl"], "ts": last["ts"], "age_min": (now - last["ts"]) // 60,
                       "state": insights.glucose_state(last["mgdl"], low, high),
                       "trend": insights.trend(recent), "tir_24h": insights.time_in_range(recent, low, high)}
        out["series"] = [{"ts": r["ts"], "v": r["mgdl"]} for r in day_readings]
        events = insights.glucose_events(
            [dict(r) for r in db.execute("SELECT ts, mgdl FROM glucose WHERE ts >= ? ORDER BY ts",
                                         (now - 3 * 86400,))], low, high)
        out["alerts"] = [{"kind": e["kind"], "ts": e["ts"], "worst": e["worst"],
                          "recovered_ts": e["recovered_ts"]} for e in events][-8:][::-1]
    out["glucose"] = glucose

    meals = []
    if s["share_meals"]:
        meals = [insights.meal_row(r) for r in db.execute(
            "SELECT * FROM meals WHERE ts >= ? AND ts < ? ORDER BY ts", (start, end))]
    out["meals"] = meals
    out["carbs_today"] = round(sum(m["carbs"] for m in meals), 1) if s["share_meals"] else None

    if s["share_insulin"]:
        out["insulin_today"] = round(db.execute(
            "SELECT COALESCE(SUM(units),0) AS u FROM insulin WHERE ts >= ? AND ts < ?", (start, end)).fetchone()["u"], 1)

    mood = None
    if s["share_mood"]:
        row = db.execute("SELECT * FROM mood WHERE ts >= ? ORDER BY ts DESC LIMIT 1", (start,)).fetchone()
        if row:
            mood = {"level": row["level"], "label": insights.MOOD_LABELS[row["level"]], "ts": row["ts"],
                    "tags": json.loads(row["tags"]) if s["share_mood_note"] else [],
                    "note": row["note"] if s["share_mood_note"] else None}
    out["mood"] = mood

    from_h = insights.local_hour(now, tz)
    out["status"] = insights.status_banner(glucose, len(meals), from_h, s)
    out["notes_sent"] = [{"ts": n["ts"], "text": n["text"], "read": bool(n["read"])} for n in db.execute(
        "SELECT ts, text, read FROM notes ORDER BY ts DESC LIMIT 3")]
    return out


@router.get("/dashboard/week")
def dash_week(tz: int = Query(0, ge=-840, le=840), user=Depends(require_role("caretaker")), db=Depends(get_db)):
    now = _now()
    s = get_settings(db)
    low, high = s["target_low"], s["target_high"]
    today_start, _, _ = insights.day_bounds(None, tz, now)
    week_start = today_start - 6 * 86400
    out = {"person": _person(db), "shared": _shares(s), "targets": {"low": low, "high": high},
           "start": insights.day_bounds(None, tz, week_start)[2], "end": insights.day_bounds(None, tz, now)[2]}

    days = []
    for i in range(7):
        d0 = week_start + i * 86400
        days.append({"date": insights.day_bounds(None, tz, d0)[2], "ts": d0, "carbs": None, "meals": 0,
                     "tir": None, "lows": 0, "mood": None})

    meals = []
    if s["share_meals"]:
        meals = [insights.meal_row(r) for r in db.execute(
            "SELECT * FROM meals WHERE ts >= ? ORDER BY ts", (week_start,))]
        for d in days:
            dm = [m for m in meals if d["ts"] <= m["ts"] < d["ts"] + 86400]
            d["meals"] = len(dm)
            d["carbs"] = round(sum(m["carbs"] for m in dm)) if dm else 0
    events = []
    tir = prev_tir = None
    if s["share_glucose"]:
        readings = [dict(r) for r in db.execute(
            "SELECT ts, mgdl FROM glucose WHERE ts >= ? ORDER BY ts", (week_start - 7 * 86400,))]
        this_week = [r for r in readings if r["ts"] >= week_start]
        prev_week = [r for r in readings if r["ts"] < week_start]
        tir = insights.time_in_range(this_week, low, high)
        prev_tir = insights.time_in_range(prev_week, low, high)
        events = insights.glucose_events(this_week, low, high)
        for d in days:
            day_r = [r for r in this_week if d["ts"] <= r["ts"] < d["ts"] + 86400]
            d["tir"] = insights.time_in_range(day_r, low, high)
            d["lows"] = sum(1 for e in events if e["kind"] == "low" and d["ts"] <= e["ts"] < d["ts"] + 86400)
    if s["share_mood"]:
        for d in days:
            row = db.execute("SELECT level FROM mood WHERE ts >= ? AND ts < ? ORDER BY ts DESC LIMIT 1",
                             (d["ts"], d["ts"] + 86400)).fetchone()
            if row:
                d["mood"] = {"level": row["level"], "label": insights.MOOD_LABELS[row["level"]]}

    logged_days = [d for d in days if d["meals"]]
    out.update({
        "days": days,
        "avg_carbs": round(sum(d["carbs"] for d in logged_days) / len(logged_days)) if logged_days else None,
        "meals_logged": len(meals),
        "tir": tir, "prev_tir": prev_tir,
        "lows": sum(1 for e in events if e["kind"] == "low"),
        "patterns": insights.week_patterns(meals, events, tz),
    })
    return out


@router.get("/dashboard/meals")
def dash_meals(days: int = Query(14, ge=1, le=90), user=Depends(require_role("caretaker")), db=Depends(get_db)):
    s = get_settings(db)
    if not s["share_meals"]:
        return {"person": _person(db), "shared": False, "meals": []}
    rows = db.execute("SELECT * FROM meals WHERE ts >= ? ORDER BY ts DESC", (_now() - days * 86400,))
    return {"person": _person(db), "shared": True, "meals": [insights.meal_row(r) for r in rows]}


# ---------------------------------------------------------------- glucose monitor pairing
# No API keys and no server setup: pick the brand, enter the same login already
# used in that brand's own app, done. Either account (him or a caretaker) can
# manage this, since in practice whoever finds it easiest will set it up.

class CgmPairIn(BaseModel):
    provider: str = Field(min_length=1, max_length=40)
    username: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=200)


@router.get("/cgm/providers")
def cgm_providers(user=Depends(current_user)):
    return {"providers": cgm.provider_menu()}


@router.get("/cgm/status")
def cgm_status(user=Depends(current_user), db=Depends(get_db)):
    return cgm.get_status(db)


@router.post("/cgm/pair")
async def cgm_pair_route(body: CgmPairIn, user=Depends(current_user), db=Depends(get_db)):
    return await cgm.pair(db, body.provider, body.username.strip(), body.password, user["id"])


@router.post("/cgm/unpair")
def cgm_unpair_route(user=Depends(current_user), db=Depends(get_db)):
    cgm.unpair(db)
    return {"connected": False}


# ---------------------------------------------------------------- supplies
# Recurring things that run out -- sensors, pens, test strips -- so a
# caretaker gets a heads-up before one does, instead of finding out at 11pm.

def _supply_row(r) -> dict:
    due = r["last_replaced_ts"] + r["interval_days"] * 86400
    days_left = (due - _now()) // 86400
    return {
        "id": r["id"], "label": r["label"], "interval_days": r["interval_days"],
        "last_replaced_ts": r["last_replaced_ts"], "due_ts": due, "days_left": int(days_left),
        "status": "overdue" if days_left < 0 else "due_soon" if days_left <= 2 else "ok",
    }


class SupplyIn(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    interval_days: int = Field(ge=1, le=400)
    last_replaced_ts: int | None = None


@router.get("/supplies")
def list_supplies(user=Depends(current_user), db=Depends(get_db)):
    rows = db.execute("SELECT * FROM supplies ORDER BY id")
    return {"supplies": [_supply_row(r) for r in rows]}


@router.post("/supplies")
def add_supply(body: SupplyIn, user=Depends(current_user), db=Depends(get_db)):
    now = _now()
    cur = db.execute(
        "INSERT INTO supplies(label, interval_days, last_replaced_ts, created_at) VALUES(?,?,?,?)",
        (body.label, body.interval_days, _ts(body.last_replaced_ts) if body.last_replaced_ts else now, now),
    )
    db.commit()
    row = db.execute("SELECT * FROM supplies WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _supply_row(row)


@router.post("/supplies/{supply_id}/replaced")
def mark_supply_replaced(supply_id: int, user=Depends(current_user), db=Depends(get_db)):
    row = db.execute("SELECT * FROM supplies WHERE id = ?", (supply_id,)).fetchone()
    if not row:
        raise HTTPException(404, "No such item.")
    db.execute("UPDATE supplies SET last_replaced_ts = ? WHERE id = ?", (_now(), supply_id))
    db.commit()
    row = db.execute("SELECT * FROM supplies WHERE id = ?", (supply_id,)).fetchone()
    return _supply_row(row)


@router.delete("/supplies/{supply_id}")
def delete_supply(supply_id: int, user=Depends(current_user), db=Depends(get_db)):
    db.execute("DELETE FROM supplies WHERE id = ?", (supply_id,))
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- shift handoff (caretakers only)
# A running log between caretakers -- not shown to him, separate from the
# notes a caretaker sends into his app.

class HandoffIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)


@router.get("/handoff")
def list_handoff(user=Depends(require_role("caretaker")), db=Depends(get_db)):
    rows = db.execute(
        "SELECT notes.*, users.name AS author FROM notes JOIN users ON users.id = notes.from_user "
        "WHERE notes.scope = 'caretaker_log' ORDER BY notes.ts DESC LIMIT 100"
    )
    return {"entries": [{"id": r["id"], "ts": r["ts"], "author": r["author"], "text": r["text"]} for r in rows]}


@router.post("/handoff")
def add_handoff(body: HandoffIn, user=Depends(require_role("caretaker")), db=Depends(get_db)):
    db.execute(
        "INSERT INTO notes(ts, from_user, text, read, scope) VALUES(?,?,?,1,'caretaker_log')",
        (_now(), user["id"], body.text),
    )
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- CSV export (caretakers only)

@router.get("/dashboard/export.csv")
def export_csv(days: int = Query(14, ge=1, le=90), user=Depends(require_role("caretaker")), db=Depends(get_db)):
    import csv
    import io

    s = get_settings(db)
    since = _now() - days * 86400
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["type", "timestamp", "local_time", "detail", "logged_by"])
    if s["share_meals"]:
        for r in db.execute("SELECT * FROM meals WHERE ts >= ? ORDER BY ts", (since,)):
            w.writerow(["meal", r["ts"], time.strftime("%Y-%m-%d %H:%M", time.localtime(r["ts"])),
                        f"{r['meal_type']}: {r['name']} ({round(r['carbs'])}g carbs)", r["logged_by"] or "Sam"])
    if s["share_glucose"]:
        for r in db.execute("SELECT * FROM glucose WHERE ts >= ? ORDER BY ts", (since,)):
            w.writerow(["glucose", r["ts"], time.strftime("%Y-%m-%d %H:%M", time.localtime(r["ts"])),
                        f"{r['mgdl']} mg/dL ({r['source']})", r["logged_by"] or "Sam"])
    if s["share_insulin"]:
        for r in db.execute("SELECT * FROM insulin WHERE ts >= ? ORDER BY ts", (since,)):
            w.writerow(["insulin", r["ts"], time.strftime("%Y-%m-%d %H:%M", time.localtime(r["ts"])),
                        f"{r['units']} units ({r['kind']})", r["logged_by"] or "Sam"])
    from fastapi.responses import Response
    return Response(content=buf.getvalue(), media_type="text/csv",
                     headers={"Content-Disposition": "attachment; filename=carb-tracker-export.csv"})
