"""Runtime configuration, read from environment variables."""
import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", "./data")).resolve()
DB_PATH = DATA_DIR / "carbtracker.db"
PHOTO_DIR = DATA_DIR / "photos"

# Vision: "ollama" talks to a local Ollama server; "mock" returns a fixed sample
# meal (for development and tests, no model needed).
VISION_MODE = os.environ.get("VISION_MODE", "ollama")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
VISION_MODEL = os.environ.get("VISION_MODEL", "qwen2.5vl:7b")
VISION_TIMEOUT = float(os.environ.get("VISION_TIMEOUT", "180"))

# Optional: push alerts to caretakers through a self-hosted ntfy topic.
NTFY_URL = os.environ.get("NTFY_URL", "")  # e.g. http://ntfy:80/carb-alerts

# Optional: pull CGM readings from a Nightscout instance you run. This is the
# advanced/manual path (see README). Most people should use the in-app
# "Connect glucose monitor" picker instead (server/app/cgm.py), which needs no
# Nightscout, no API key, and no docker-compose editing.
NIGHTSCOUT_URL = os.environ.get("NIGHTSCOUT_URL", "").rstrip("/")
NIGHTSCOUT_TOKEN = os.environ.get("NIGHTSCOUT_TOKEN", "")
NIGHTSCOUT_POLL_SECONDS = int(os.environ.get("NIGHTSCOUT_POLL_SECONDS", "300"))

# How often to pull a fresh reading from a paired CGM app account (cgm.py).
CGM_POLL_SECONDS = int(os.environ.get("CGM_POLL_SECONDS", "300"))

TOKEN_TTL_SECONDS = 90 * 24 * 3600
MAX_PHOTO_BYTES = 10 * 1024 * 1024

# Urgent glucose thresholds that trigger a push alert (mg/dL).
URGENT_LOW = int(os.environ.get("URGENT_LOW", "54"))
URGENT_HIGH = int(os.environ.get("URGENT_HIGH", "300"))
