"""
pantry_filter.py — Use Claude to match recipe ingredients against household lists.

- filter_pantry_items: classify ingredients as pantry-covered or need-to-order.
- match_preferred_items: map ingredients to preferred_items.json keys.

Each is a single API call for the whole ingredient list. The reference list (pantry or
preferred keys) is placed in the system prompt with cache_control so repeat calls within
5 minutes are served from cache.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import anthropic
from dotenv import load_dotenv

_ENV_PATH = Path(__file__).parent / ".env"

load_dotenv(_ENV_PATH)

MODEL = "claude-haiku-4-5"


def _ask_json(system_prompt: str, user_text: str) -> dict:
    """Send one classification request and return the parsed JSON object.

    Raises on a missing API key, an API error, truncation, or unparseable output —
    callers catch and fall back.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY not set")

    response = anthropic.Anthropic(api_key=api_key).messages.create(
        model=MODEL,
        max_tokens=2048,
        system=[{"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": user_text}],
    )
    if response.stop_reason == "max_tokens":
        raise ValueError("response truncated at max_tokens")

    text = next(b.text for b in response.content if b.type == "text").strip()
    # Strip markdown code fences if the model wraps in them
    if text.startswith("```"):
        text = text.split("```")[1]
        if text.startswith("json"):
            text = text[4:]
        text = text.strip()
    return json.loads(text)


def filter_pantry_items(
    ingredients: list[str],
    pantry: list[str],
) -> tuple[list[str], list[str]]:
    """Classify ingredients against the pantry using Claude.

    Returns (to_order, skipped) — both lists use the original ingredient strings.
    Falls back to ordering everything if the API call fails.
    """
    if not pantry or not ingredients:
        return ingredients, []

    pantry_text = "\n".join(f"- {item}" for item in sorted(pantry))
    ingredients_text = "\n".join(f"- {item}" for item in ingredients)

    system_prompt = f"""You are a pantry checker for a household grocery ordering system.

The pantry already contains these items:
{pantry_text}

When given a list of recipe ingredients, classify each as SKIP or ORDER:
- SKIP: the pantry already covers it (exact match or suitable equivalent)
- ORDER: needs to be purchased

Rules:
- Be strict about form — "garlic" (fresh cloves) is NOT covered by "garlic powder"
- Be lenient about specificity — "kosher salt" IS covered by "salt"; "all-purpose flour" IS covered by "flour"
- Spice equivalents are fine — "ground cumin" IS covered by "cumin powder"
- Brand and variety details don't matter — "Diamond Crystal kosher salt" IS covered by "salt"

Respond with a JSON object with exactly two keys:
  "skip": array of ingredient strings to skip (covered by pantry)
  "order": array of ingredient strings to purchase

Use the exact ingredient strings from the input. No other text."""

    try:
        result = _ask_json(system_prompt, f"Classify these ingredients:\n{ingredients_text}")
        # Trust only the skip list: anything the model didn't explicitly mark as
        # pantry-covered gets ordered, so a forgotten item can't silently vanish.
        skip = set(result.get("skip", []))
        to_order = [i for i in ingredients if i not in skip]
        skipped = [i for i in ingredients if i in skip]
        return to_order, skipped

    except Exception as e:
        print(f"  (pantry filter unavailable: {e} — ordering everything)")
        return ingredients, []


def match_preferred_items(ingredients: list[str], preferred: dict) -> dict[str, str]:
    """Map each ingredient to the preferred_items.json key it means, if any.

    preferred is {lowercase_key: entry}; an entry's optional "note" is shown to the model
    (e.g. which key is the default for a plain "tofu"). Exact key matches are resolved
    locally; the rest go to Claude in one call. Returns {ingredient: key} for matched
    ingredients only. Falls back to exact matches if the API call fails.
    """
    matches = {i: i.lower() for i in ingredients if i.lower() in preferred}
    remaining = [i for i in ingredients if i not in matches]
    if not remaining or not preferred:
        return matches

    keys_text = "\n".join(
        f"- {key}" + (f" ({entry['note']})" if entry.get("note") else "")
        for key, entry in sorted(preferred.items())
    )
    ingredients_text = "\n".join(f"- {item}" for item in remaining)

    system_prompt = f"""You match grocery ingredients to a household's preferred Kroger products.

The preferred product keys are (notes in parentheses):
{keys_text}

For each ingredient you are given, return the one key that names the same product to buy,
or null if none does.

Rules:
- Ignore quantities, prep words, and plurals — "2 cloves garlic, minced" IS "garlic"; "lime" IS "limes"
- A product's juice, zest, or wedges is the product — "lime juice" IS "limes"
- Be strict about variety and form — "silken tofu" is NOT "extra firm tofu"; "red onion" is NOT "yellow onions"; "garlic powder" is NOT "garlic"; "frozen spinach" is NOT "spinach"; "Greek yogurt" is NOT "yogurt"
- Pre-cut produce sold as its own product is NOT the whole vegetable — "shredded carrots" is NOT "carrots"; "riced cauliflower" is NOT "cauliflower"
- A plain item with no variety matches the key whose note says it is the default for it
- Shredded, sliced, or block forms of the same cheese match — "shredded cheddar" IS "cheddar cheese"
- When unsure, return null

Respond with a JSON object mapping each input ingredient string, exactly as given, to a key
string or null. No other text."""

    try:
        result = _ask_json(system_prompt, f"Match these ingredients:\n{ingredients_text}")
    except Exception as e:
        print(f"  (preferred-item matcher unavailable: {e} — using exact names only)")
        return matches

    # Keep only answers that name a real key for an ingredient we asked about.
    for item in remaining:
        key = result.get(item)
        if isinstance(key, str) and key.lower() in preferred:
            matches[item] = key.lower()
    return matches
