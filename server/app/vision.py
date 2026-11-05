"""Identify foods in a photo with a local vision-language model (via Ollama).

The model only names foods and guesses portion sizes. Carbs are computed from the
local nutrition table in nutrition.py.
"""
import base64
import json
import re

import httpx

from . import config

PROMPT = """You are helping a person with Type 1 diabetes log a meal.
Look at the photo and list each distinct food or drink you can see.
For each, estimate the portion in grams. If a fork, spoon, hand or standard plate is visible, use it for scale.
Reply with JSON only, in exactly this shape:
{"items":[{"name":"plain food name","grams":150,"carbs_g":30}],"confidence":"low|medium|high"}
Rules: use common food names (for example "white rice", "grilled chicken"). carbs_g is your best guess of
carbohydrate grams for that portion. Do not include foods you cannot see. If the photo is not food, return {"items":[],"confidence":"low"}."""


class VisionUnavailable(Exception):
    """The vision model can't be reached or returned nothing usable."""


async def identify_foods(image: bytes) -> dict:
    if config.VISION_MODE == "mock":
        return {
            "items": [
                {"name": "white rice", "grams": 160, "carbs_g": 45},
                {"name": "grilled chicken", "grams": 120, "carbs_g": 0},
                {"name": "broccoli", "grams": 91, "carbs_g": 6},
            ],
            "confidence": "medium",
        }

    payload = {
        "model": config.VISION_MODEL,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.1},
        "messages": [
            {"role": "user", "content": PROMPT, "images": [base64.b64encode(image).decode()]}
        ],
    }
    try:
        async with httpx.AsyncClient(timeout=config.VISION_TIMEOUT) as client:
            resp = await client.post(f"{config.OLLAMA_URL}/api/chat", json=payload)
            resp.raise_for_status()
            content = resp.json()["message"]["content"]
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise VisionUnavailable(f"Vision model unavailable: {exc.__class__.__name__}") from exc

    return parse_model_output(content)


def parse_model_output(content: str) -> dict:
    """Parse the model's reply defensively. Models sometimes wrap JSON in prose."""
    data = None
    try:
        data = json.loads(content)
    except ValueError:
        m = re.search(r"\{.*\}", content, re.S)
        if m:
            try:
                data = json.loads(m.group(0))
            except ValueError:
                data = None
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise VisionUnavailable("The model's answer wasn't understandable.")
    items = [i for i in data["items"] if isinstance(i, dict)]
    return {"items": items, "confidence": str(data.get("confidence", "medium")).lower()}
