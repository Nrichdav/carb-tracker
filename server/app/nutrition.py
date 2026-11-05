"""Local nutrition lookup and carb estimation.

Carbs always come from this table (or the user), never straight from the vision
model's guess when a match exists. Values are approximate, rounded from USDA
FoodData Central. Replace or extend FOODS with a full USDA import for more
coverage (see README).

Each entry: name, carbs per 100 g, a typical serving in grams, and a plain
description of that serving.
"""
import difflib
import re

# (name, aliases, carbs_per_100g, serving_g, serving_desc)
FOODS = [
    ("white rice, cooked", ["rice", "steamed rice", "jasmine rice", "basmati rice"], 28, 160, "1 cup"),
    ("brown rice, cooked", ["brown rice"], 23, 195, "1 cup"),
    ("pasta, cooked", ["spaghetti", "noodles", "penne", "macaroni", "fettuccine", "linguine"], 31, 140, "1 cup"),
    ("ramen noodles, cooked", ["ramen", "instant noodles"], 26, 190, "1 cup"),
    ("white bread", ["bread", "toast", "sandwich bread"], 49, 28, "1 slice"),
    ("whole wheat bread", ["wheat bread", "brown bread", "whole grain bread"], 41, 28, "1 slice"),
    ("bagel", ["bagels"], 53, 100, "1 medium bagel"),
    ("flour tortilla", ["tortilla", "wrap"], 49, 45, "1 tortilla"),
    ("hamburger bun", ["bun", "burger bun", "roll", "dinner roll"], 49, 50, "1 bun"),
    ("oatmeal, cooked", ["oatmeal", "oats", "porridge"], 12, 234, "1 cup"),
    ("corn flakes", ["cereal", "cornflakes"], 84, 30, "1 cup"),
    ("baked potato", ["potato", "jacket potato"], 21, 173, "1 medium potato"),
    ("mashed potatoes", ["mashed potato"], 17, 210, "1 cup"),
    ("french fries", ["fries", "chips", "potato fries"], 41, 117, "1 medium serving"),
    ("sweet potato", ["yam"], 20, 130, "1 medium"),
    ("corn", ["sweet corn", "corn on the cob"], 19, 90, "1/2 cup"),
    ("green peas", ["peas"], 14, 80, "1/2 cup"),
    ("broccoli", ["broccoli florets"], 7, 91, "1 cup"),
    ("carrots", ["carrot"], 10, 61, "1/2 cup"),
    ("green beans", ["string beans"], 7, 100, "1 cup"),
    ("salad greens", ["salad", "lettuce", "mixed greens", "spinach"], 3, 55, "1 cup"),
    ("tomato", ["tomatoes", "cherry tomatoes"], 4, 123, "1 medium"),
    ("onion", ["onions"], 9, 110, "1 medium"),
    ("apple", ["apples"], 14, 182, "1 medium"),
    ("banana", ["bananas"], 23, 118, "1 medium"),
    ("orange", ["oranges", "mandarin", "clementine"], 12, 131, "1 medium"),
    ("grapes", ["grape"], 18, 92, "1 cup"),
    ("strawberries", ["strawberry"], 8, 152, "1 cup"),
    ("blueberries", ["blueberry"], 14, 148, "1 cup"),
    ("watermelon", ["melon"], 8, 152, "1 cup"),
    ("pear", ["pears"], 15, 178, "1 medium"),
    ("pineapple", ["pineapple chunks"], 13, 165, "1 cup"),
    ("milk", ["whole milk", "2% milk", "skim milk"], 5, 244, "1 cup"),
    ("yogurt, plain", ["plain yogurt", "greek yogurt"], 5, 245, "1 cup"),
    ("yogurt, sweetened", ["fruit yogurt", "flavored yogurt"], 15, 170, "1 container"),
    ("cheese", ["cheddar", "mozzarella", "swiss cheese"], 1, 28, "1 oz"),
    ("egg", ["eggs", "scrambled eggs", "fried egg", "boiled egg", "omelette", "omelet"], 1, 50, "1 egg"),
    ("chicken", ["grilled chicken", "chicken breast", "roast chicken", "fried chicken"], 0, 120, "1 piece"),
    ("beef", ["steak", "ground beef", "hamburger patty", "burger patty"], 0, 120, "1 serving"),
    ("pork", ["pork chop", "ham"], 0, 120, "1 serving"),
    ("fish", ["salmon", "tuna", "cod", "grilled fish"], 0, 120, "1 fillet"),
    ("bacon", ["bacon strips"], 1, 24, "3 slices"),
    ("sausage", ["hot dog", "bratwurst"], 2, 70, "1 link"),
    ("cheese pizza", ["pizza", "pizza slice"], 33, 107, "1 slice"),
    ("black beans, cooked", ["beans", "kidney beans", "pinto beans", "refried beans"], 24, 172, "1 cup"),
    ("chickpeas, cooked", ["chickpeas", "garbanzo beans", "hummus"], 27, 164, "1 cup"),
    ("lentils, cooked", ["lentils", "dal"], 20, 198, "1 cup"),
    ("peanut butter", ["almond butter"], 20, 32, "2 tbsp"),
    ("potato chips", ["crisps"], 53, 28, "1 oz bag"),
    ("tortilla chips", ["nachos"], 62, 28, "1 oz"),
    ("popcorn", ["popped corn"], 78, 28, "3 cups"),
    ("crackers", ["cracker", "saltines"], 69, 16, "5 crackers"),
    ("cookie", ["cookies", "biscuit"], 65, 30, "1 cookie"),
    ("cake", ["cake slice", "cupcake"], 50, 80, "1 slice"),
    ("donut", ["doughnut"], 51, 60, "1 donut"),
    ("ice cream", ["gelato"], 24, 66, "1/2 cup"),
    ("chocolate bar", ["chocolate"], 60, 43, "1 bar"),
    ("granola bar", ["cereal bar", "snack bar"], 64, 24, "1 bar"),
    ("pancake", ["pancakes"], 28, 77, "1 medium pancake"),
    ("waffle", ["waffles"], 43, 75, "1 waffle"),
    ("soda", ["cola", "soft drink", "coke", "sprite", "pop"], 11, 355, "1 can"),
    ("orange juice", ["juice"], 10, 248, "1 cup"),
    ("apple juice", ["apple cider"], 11, 248, "1 cup"),
    ("macaroni and cheese", ["mac and cheese", "mac n cheese"], 20, 200, "1 cup"),
    ("lasagna", ["baked pasta"], 18, 250, "1 piece"),
    ("avocado", ["guacamole"], 9, 150, "1 whole"),
]


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", text.lower()).strip()


def _as_dict(row):
    name, aliases, per100, serving_g, serving_desc = row
    return {
        "name": name,
        "carbs_per_100g": per100,
        "serving_g": serving_g,
        "serving_desc": serving_desc,
    }


_INDEX = []  # (normalized key, row)
for _row in FOODS:
    _INDEX.append((_norm(_row[0]), _row))
    for _a in _row[1]:
        _INDEX.append((_norm(_a), _row))


def match(name: str):
    """Best local match for a food name, or None."""
    q = _norm(name)
    if not q:
        return None
    best, best_score = None, 0.0
    q_words = set(q.split())
    for key, row in _INDEX:
        if q == key:
            return _as_dict(row)
        score = difflib.SequenceMatcher(None, q, key).ratio()
        # Whole-word containment ("grilled chicken breast" ~ "chicken").
        if key in q or q in key:
            key_words = set(key.split())
            if key_words and (key_words <= q_words or q_words <= key_words):
                score = max(score, 0.86)
        if score > best_score:
            best, best_score = row, score
    return _as_dict(best) if best and best_score >= 0.74 else None


def search(query: str, limit: int = 12):
    q = _norm(query)
    if not q:
        return []
    hits = []
    for key, row in _INDEX:
        if q in key:
            hits.append((0, len(key), row))
        else:
            r = difflib.SequenceMatcher(None, q, key).ratio()
            if r >= 0.7:
                hits.append((1, -r, row))
    hits.sort(key=lambda h: (h[0], h[1]))
    seen, out = set(), []
    for _, _, row in hits:
        if row[0] in seen:
            continue
        seen.add(row[0])
        d = _as_dict(row)
        d["carbs_per_serving"] = round(d["carbs_per_100g"] * d["serving_g"] / 100, 1)
        out.append(d)
        if len(out) >= limit:
            break
    return out


def item_from_food(food: dict, grams: float | None = None) -> dict:
    """Build a meal item from a database food, defaulting to a typical serving."""
    grams = grams or food["serving_g"]
    carbs = food["carbs_per_100g"] * grams / 100
    return {
        "name": food["name"],
        "grams": round(grams),
        "serving": food["serving_desc"],
        "carbs": round(carbs, 1),
        "carbs_low": round(carbs * 0.85, 1),
        "carbs_high": round(carbs * 1.15, 1),
        "source": "database",
    }


_CONF_ORDER = ["low", "medium", "high"]


def estimate(model_items: list, model_confidence: str = "medium") -> dict:
    """Turn the vision model's identified foods into a carb estimate.

    model_items: [{"name", "grams" (optional), "carbs_g" (optional)}]
    Returns items, total range and a plain-language note.
    """
    items = []
    downgrades = 0
    for raw in model_items[:20]:
        name = str(raw.get("name", "")).strip()[:80]
        if not name:
            continue
        grams = _num(raw.get("grams"))
        model_carbs = _num(raw.get("carbs_g"))
        food = match(name)
        if food:
            grams = grams if grams and 0 < grams <= 2000 else food["serving_g"]
            carbs = food["carbs_per_100g"] * grams / 100
            spread = 0.20  # portion size from a photo is the main uncertainty
            items.append({
                "name": name, "matched": food["name"], "grams": round(grams),
                "serving": food["serving_desc"], "carbs": round(carbs, 1),
                "carbs_low": round(carbs * (1 - spread), 1),
                "carbs_high": round(carbs * (1 + spread), 1), "source": "database",
            })
        elif model_carbs is not None and 0 <= model_carbs <= 300:
            downgrades += 1
            items.append({
                "name": name, "matched": None, "grams": round(grams) if grams else None,
                "serving": None, "carbs": round(model_carbs, 1),
                "carbs_low": round(model_carbs * 0.6, 1),
                "carbs_high": round(model_carbs * 1.4, 1), "source": "model",
            })
        else:
            downgrades += 2
            items.append({
                "name": name, "matched": None, "grams": round(grams) if grams else None,
                "serving": None, "carbs": 0.0, "carbs_low": 0.0, "carbs_high": 0.0,
                "source": "unknown",
            })

    total = round(sum(i["carbs"] for i in items), 1)
    low = round(sum(i["carbs_low"] for i in items))
    high = round(sum(i["carbs_high"] for i in items))

    conf = model_confidence if model_confidence in _CONF_ORDER else "medium"
    idx = max(0, _CONF_ORDER.index(conf) - (1 if downgrades else 0) - (1 if downgrades > 2 else 0))
    confidence = _CONF_ORDER[idx]
    if not items:
        confidence = "low"

    note = None
    unknown = [i["name"] for i in items if i["source"] == "unknown"]
    if unknown:
        note = f"Couldn't find carbs for {', '.join(unknown)}. Please add them."
    elif items and total > 0:
        biggest = max(items, key=lambda i: i["carbs"])
        if biggest["carbs"] >= 0.5 * total and confidence != "high":
            note = f"Check the {biggest['name'].split(',')[0]}: it makes up most of the carbs."
    return {"items": items, "carbs": total, "carbs_low": low, "carbs_high": high,
            "confidence": confidence, "note": note}


def _num(v):
    try:
        f = float(v)
        return f if f == f else None  # drop NaN
    except (TypeError, ValueError):
        return None
