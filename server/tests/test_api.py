import os
import tempfile
import time

import pytest

# Point the app at a throwaway data dir and the mock vision backend BEFORE importing it.
_tmp = tempfile.mkdtemp()
os.environ["DATA_DIR"] = _tmp
os.environ["VISION_MODE"] = "mock"

from fastapi.testclient import TestClient  # noqa: E402

from app import db, nutrition  # noqa: E402
from app.main import app  # noqa: E402
from app.security import hash_password  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        conn = db.connect()
        conn.execute("INSERT INTO users(name, role, pw_hash, created_at) VALUES('sam','user',?,?)",
                     (hash_password("sam-password"), int(time.time())))
        conn.execute("INSERT INTO users(name, role, pw_hash, created_at) VALUES('alex','caretaker',?,?)",
                     (hash_password("alex-password"), int(time.time())))
        conn.commit()
        conn.close()
        yield c


def login(client, name, pw):
    r = client.post("/api/login", json={"name": name, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def test_login_rejects_bad_password(client):
    assert client.post("/api/login", json={"name": "sam", "password": "nope"}).status_code == 401


def test_requires_auth(client):
    assert client.get("/api/today").status_code == 401


def test_roles_are_enforced(client):
    care = login(client, "alex", "alex-password")
    assert client.get("/api/today", headers=care).status_code == 403
    user = login(client, "sam", "sam-password")
    assert client.get("/api/dashboard/today", headers=user).status_code == 403


def test_analyze_mock_returns_estimate(client):
    user = login(client, "sam", "sam-password")
    r = client.post("/api/analyze", headers=user,
                    files={"photo": ("meal.jpg", b"\xff\xd8\xff fake", "image/jpeg")})
    assert r.status_code == 200, r.text
    data = r.json()
    assert [i["name"] for i in data["items"]] == ["white rice", "grilled chicken", "broccoli"]
    # rice 160 g * 28/100 = 44.8, broccoli 91 g * 7/100 = 6.4, chicken 0
    assert 50 <= data["carbs"] <= 52
    assert data["carbs_low"] < data["carbs"] < data["carbs_high"]
    assert data["photo"].endswith(".jpg")


def test_analyze_rejects_non_images(client):
    user = login(client, "sam", "sam-password")
    r = client.post("/api/analyze", headers=user, files={"photo": ("x.txt", b"hello", "text/plain")})
    assert r.status_code == 415


def test_meal_logging_is_idempotent(client):
    user = login(client, "sam", "sam-password")
    body = {"client_id": "abcdefgh-1", "name": "Toast", "carbs": 28, "tz": 0, "source": "manual"}
    first = client.post("/api/meals", headers=user, json=body).json()
    again = client.post("/api/meals", headers=user, json=body).json()
    assert again["duplicate"] is True and again["id"] == first["id"]
    today = client.get("/api/today", headers=user).json()
    assert sum(1 for m in today["meals"] if m["name"] == "Toast") == 1


def test_validation(client):
    user = login(client, "sam", "sam-password")
    assert client.post("/api/glucose", headers=user, json={"mgdl": 5}).status_code == 422
    assert client.post("/api/meals", headers=user,
                       json={"client_id": "abcdefgh-2", "name": "x", "carbs": -1}).status_code == 422
    assert client.post("/api/meals", headers=user,
                       json={"client_id": "abcdefgh-3", "name": "x", "carbs": 1,
                             "photo": "../../etc/passwd"}).status_code == 422


def test_dashboard_respects_sharing(client):
    user = login(client, "sam", "sam-password")
    care = login(client, "alex", "alex-password")
    client.post("/api/glucose", headers=user, json={"mgdl": 112})
    client.post("/api/insulin", headers=user, json={"units": 4})
    client.post("/api/mood", headers=user, json={"level": 3, "note": "private thoughts"})

    r = client.get("/api/dashboard/today", headers=care).json()
    assert r["glucose"]["mgdl"] == 112
    assert "insulin_today" not in r            # insulin is private by default
    assert r["mood"]["note"] is None           # mood notes are private by default
    assert r["status"]["level"] in ("ok", "info")

    client.put("/api/settings", headers=user, json={"share_glucose": False, "share_meals": False})
    r = client.get("/api/dashboard/today", headers=care).json()
    assert r["glucose"] is None and r["meals"] == [] and r["carbs_today"] is None
    assert client.get("/api/dashboard/meals", headers=care).json()["meals"] == []

    client.put("/api/settings", headers=user, json={"share_glucose": True, "share_meals": True})


def test_caretaker_cannot_change_settings(client):
    care = login(client, "alex", "alex-password")
    assert client.put("/api/settings", headers=care, json={"share_insulin": True}).status_code == 403


def test_notes_flow(client):
    user = login(client, "sam", "sam-password")
    care = login(client, "alex", "alex-password")
    assert client.post("/api/notes", headers=care, json={"text": "Thinking of you"}).status_code == 200
    notes = client.get("/api/today", headers=user).json()["notes"]
    assert notes and notes[0]["text"] == "Thinking of you"
    client.post(f"/api/notes/{notes[0]['id']}/read", headers=user)
    assert client.get("/api/today", headers=user).json()["notes"] == []


def test_week_view(client):
    care = login(client, "alex", "alex-password")
    r = client.get("/api/dashboard/week", headers=care).json()
    assert len(r["days"]) == 7 and r["patterns"]


def test_barcode_learning(client):
    user = login(client, "sam", "sam-password")
    assert client.get("/api/barcode/012345678905", headers=user).status_code == 404
    client.put("/api/barcode/012345678905", headers=user, json={"name": "Granola bar", "carbs": 18, "serving": "1 bar"})
    assert client.get("/api/barcode/012345678905", headers=user).json()["carbs"] == 18
    assert client.put("/api/barcode/abc", headers=user, json={"name": "x", "carbs": 1}).status_code == 422


def test_photo_requires_auth_and_safe_names(client):
    assert client.get("/api/photos/abc.jpg").status_code == 401
    user = login(client, "sam", "sam-password")
    assert client.get("/api/photos/..%2Fsecret", headers=user).status_code == 404


# ------------------------------------------------------------ pure logic

def test_nutrition_matching():
    assert nutrition.match("Steamed White Rice")["name"] == "white rice, cooked"
    assert nutrition.match("grilled chicken breast")["carbs_per_100g"] == 0
    assert nutrition.match("zzzz qqqq") is None


def test_estimate_flags_unknowns_and_lowers_confidence():
    r = nutrition.estimate([{"name": "mystery stew", "grams": 200}, {"name": "rice", "grams": 150}], "high")
    assert r["confidence"] != "high"
    assert "mystery stew" in (r["note"] or "")


def test_estimate_empty_is_low_confidence():
    assert nutrition.estimate([], "high")["confidence"] == "low"


def test_vision_output_parsing():
    from app import vision
    out = vision.parse_model_output('Sure! {"items":[{"name":"apple","grams":180}],"confidence":"high"} hope that helps')
    assert out["items"][0]["name"] == "apple"
    with pytest.raises(vision.VisionUnavailable):
        vision.parse_model_output("I can't tell")


def test_glucose_events_ignore_sensor_noise_near_threshold():
    from app import insights
    # Flaps across 70 but never recovers past 80: that is ONE low, not four.
    r = [{"ts": t * 300, "mgdl": v} for t, v in enumerate([100, 66, 71, 65, 72, 64, 90, 110])]
    ev = insights.glucose_events(r, 70, 180)
    assert len(ev) == 1 and ev[0]["worst"] == 64


def test_glucose_events():
    from app import insights
    r = [{"ts": t * 300, "mgdl": v} for t, v in enumerate([110, 66, 60, 68, 90, 100])]
    ev = insights.glucose_events(r, 70, 180)
    assert len(ev) == 1 and ev[0]["worst"] == 60 and ev[0]["recovered_ts"] == 4 * 300


def test_ollama_request_and_parsing_against_fake_server(monkeypatch):
    """Exercise the real Ollama code path (not mock mode) against a stand-in HTTP server."""
    import asyncio
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from app import config, vision

    seen = {}

    class Fake(BaseHTTPRequestHandler):
        def do_POST(self):
            seen["path"] = self.path
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            reply = {"message": {"content": 'Here you go: {"items":[{"name":"apple","grams":180,"carbs_g":25}],"confidence":"high"}'}}
            data = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(config, "VISION_MODE", "ollama")
    monkeypatch.setattr(config, "OLLAMA_URL", f"http://127.0.0.1:{srv.server_port}")
    try:
        out = asyncio.run(vision.identify_foods(b"fake-image-bytes"))
    finally:
        srv.shutdown()
    assert seen["path"] == "/api/chat"
    assert seen["body"]["model"] == config.VISION_MODEL and seen["body"]["stream"] is False
    assert len(seen["body"]["messages"][0]["images"]) == 1          # image sent base64-encoded
    assert out["items"][0]["name"] == "apple" and out["confidence"] == "high"


def test_ollama_down_gives_clean_error(monkeypatch):
    import asyncio

    from app import config, vision

    monkeypatch.setattr(config, "VISION_MODE", "ollama")
    monkeypatch.setattr(config, "OLLAMA_URL", "http://127.0.0.1:9")  # nothing listens here
    with pytest.raises(vision.VisionUnavailable):
        asyncio.run(vision.identify_foods(b"x"))
