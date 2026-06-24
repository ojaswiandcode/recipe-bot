"""
Recipe Bot — Flask + Gemini API
================================
Concepts demonstrated:
  1. LLM Basics      → BPE-style tokenizer (tokenize_ingredients)
  2. Memory Mgmt     → Sliding-window session memory (session[])
  3. Tool Calling    → Parallel API calls via ThreadPoolExecutor
"""
from dotenv import load_dotenv
import os
import re
import json
import time
import random
from concurrent.futures import ThreadPoolExecutor, as_completed
from flask import Flask, render_template, request, jsonify, session
from google import genai
from google.genai import errors as genai_errors

load_dotenv()

print("APP FILE LOADED")
app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", "recipe-bot-secret-key")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

print("API key loaded:", GEMINI_API_KEY is not None)

client = genai.Client(api_key=GEMINI_API_KEY)

MAX_MEMORY_WINDOW = 5

# Retry config for transient Gemini errors (503 overload, 429 rate limit, etc.)
MAX_RETRIES = 4
BASE_BACKOFF_SECONDS = 3.0
RETRYABLE_STATUS_CODES = {429, 500, 503, 504}
# ══════════════════════════════════════════════════════════════
# CONCEPT 1 — BPE-style Tokenizer
# ══════════════════════════════════════════════════════════════
def tokenize_ingredients(ingredient_string: str) -> list[dict]:
    """
    Simplified BPE tokenization.
    Real BPE builds a merge table from corpus statistics;
    this mimics the subword-splitting output visually.

    Rules:
      ≤3 chars  → keep whole
      4–6 chars → split at midpoint
      7+ chars  → split into three pieces
    """
    tokens = []
    color_classes = ["tok-0", "tok-1", "tok-2", "tok-3", "tok-4"]
    color_index = 0

    for ingredient in ingredient_string.split(","):
        ingredient = ingredient.strip().lower()
        if not ingredient:
            continue
        for word in ingredient.split():
            n = len(word)
            if n <= 3:
                pieces = [word]
            elif n <= 6:
                mid = n // 2
                pieces = [word[:mid], word[mid:]]
            else:
                pieces = [word[:4], word[4:7], word[7:]]

            for piece in pieces:
                piece = piece.strip()
                if piece:
                    tokens.append({
                        "text": piece,
                        "color": color_classes[color_index % len(color_classes)]
                    })
                    color_index += 1

    return tokens


# ══════════════════════════════════════════════════════════════
# Retry helper — handles transient Gemini errors (503/429/etc.)
# ══════════════════════════════════════════════════════════════
def call_gemini_with_retry(prompt: str, model: str = "gemini-1.5-flash"):
    """
    Calls Gemini with exponential backoff + jitter on retryable errors.
    Raises the final error if all retries are exhausted.
    """
    last_exc = None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            return client.models.generate_content(model=model, contents=prompt)
        except genai_errors.APIError as exc:
            status_code = getattr(exc, "code", None)
            is_retryable = status_code in RETRYABLE_STATUS_CODES

            print(f"Gemini call attempt {attempt}/{MAX_RETRIES} failed "
                  f"(status={status_code}, retryable={is_retryable}): {exc}")

            last_exc = exc
            if not is_retryable or attempt == MAX_RETRIES:
                raise

            # Exponential backoff with jitter so retries don't all collide
            sleep_time = BASE_BACKOFF_SECONDS * (2 ** (attempt - 1))
            sleep_time += random.uniform(0, 0.5)
            time.sleep(sleep_time)


# ══════════════════════════════════════════════════════════════
# CONCEPT 3 — Tool 1: Recipe search via Gemini
# ══════════════════════════════════════════════════════════════
def call_recipe_tool(ingredient_input: str, prefs: list, memory: list) -> dict:
    """Calls Gemini to generate recipes, with retry on transient failures."""
    print("Calling Gemini...")

    prefs_ctx = (
        f"Dietary preferences: {', '.join(prefs)}."
        if prefs else ""
    )

    memory_ctx = (
        f"Recent searches: "
        + ", ".join(f'"{m["query"]}"' for m in memory)
        + "."
    ) if memory else ""

    prompt = f"""
{prefs_ctx}
{memory_ctx}

Ingredients: {ingredient_input}

You are a recipe assistant.

Respond ONLY with valid JSON.

{{
  "recipes": [
    {{
      "name": "Recipe Name",
      "time": "25 mins",
      "servings": 2,
      "calories": 420,
      "protein": 35,
      "carbs": 28,
      "fat": 18,
      "match": "high",
      "steps": [
        "Step 1",
        "Step 2",
        "Step 3"
      ]
    }}
  ]
}}

Rules:
- Return 2 or 3 recipes.
- Steps should be concise.
- All nutritional values must be integers.
- Return JSON only.
"""

    try:
        response = call_gemini_with_retry(prompt, model="gemini-1.5-flash")
    except genai_errors.APIError as exc:
        status_code = getattr(exc, "code", "unknown")
        raise RuntimeError(
            f"Gemini is temporarily unavailable (status {status_code}). "
            f"Please try again in a moment."
        ) from exc

    text = response.text.strip()

    # Remove markdown if Gemini adds it
    text = re.sub(r"```json|```", "", text).strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        print("Failed to parse Gemini JSON:", text[:500])
        raise RuntimeError("Recipe service returned an unexpected response. Please try again.") from exc


# ══════════════════════════════════════════════════════════════
# CONCEPT 3 — Tool 2: Nutrition API (simulated)
# ══════════════════════════════════════════════════════════════
def call_nutrition_tool(ingredient_input: str) -> dict:
    """
    Simulated nutrition API call.
    In production this would hit a real nutrition API (e.g. Nutritionix).
    Returns a status and a rough per-ingredient breakdown.
    """
    # Simulate a small network delay
    time.sleep(0.3)

    ingredients = [i.strip() for i in ingredient_input.split(",") if i.strip()]
    return {
        "status": "ok",
        "ingredient_count": len(ingredients),
        "note": "Nutritional values are estimated by the recipe tool."
    }
# ══════════════════════════════════════════════════════════════
# ROUTES
# ══════════════════════════════════════════════════════════════
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/search", methods=["POST"])
def search():
    print("SEARCH ROUTE HIT")

    data = request.get_json()
    print("Received data:", data)

    ingredient_input = data.get("ingredients", "").strip()
    prefs = data.get("prefs", [])

    if not ingredient_input:
        return jsonify({"error": "No ingredients provided"}), 400

    # ── CONCEPT 1: Tokenize ──────────────────────────────────
    tokens = tokenize_ingredients(ingredient_input)

    # ── CONCEPT 2: Sliding-window memory ────────────────────
    if "memory" not in session:
        session["memory"] = []

    memory: list = session["memory"]

    # ── CONCEPT 3: Parallel tool calls ──────────────────────
    results = {}
    errors  = {}

    with ThreadPoolExecutor(max_workers=2) as executor:
        future_recipe    = executor.submit(call_recipe_tool, ingredient_input, prefs, memory)
        future_nutrition = executor.submit(call_nutrition_tool, ingredient_input)
        future_map = {future_recipe: "recipe", future_nutrition: "nutrition"}

        try:
            for future in as_completed(future_map, timeout=30):
                key = future_map[future]
                try:
                    results[key] = future.result()
                except Exception as exc:
                    errors[key] = str(exc)
                    print(f"[{key}] tool error:", exc)
        except TimeoutError:
            for future, key in future_map.items():
                if not future.done():
                    errors[key] = "Request timed out. The service may be overloaded — please try again."

    if "recipe" in errors:
        is_overload = "temporarily unavailable" in errors["recipe"] or "timed out" in errors["recipe"]
        return jsonify({
            "error": errors["recipe"],
            "retryable": is_overload
        }), 503 if is_overload else 500

    # Update sliding window AFTER successful call
    memory.append({"query": ingredient_input, "prefs": prefs})
    if len(memory) > MAX_MEMORY_WINDOW:
        memory.pop(0)
    session["memory"] = memory          # persist back to session
    session.modified  = True

    return jsonify({
        "tokens":  tokens,
        "recipes": results.get("recipe", {}).get("recipes", []),
        "memory":  memory,
        "nutrition_status": results.get("nutrition", {}).get("status", "error")
    })


@app.route("/clear-memory", methods=["POST"])
def clear_memory():
    session.pop("memory", None)
    return jsonify({"ok": True})


# ══════════════════════════════════════════════════════════════
if __name__ == "__main__":
    print("=" * 50)
    print("  Recipe Bot running at http://localhost:5000")
    print("=" * 50)
    app.run(debug=True, port=5000)