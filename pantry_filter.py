"""
pantry_filter.py — Use Claude to classify recipe ingredients as pantry-covered or need-to-order.

A single API call handles the whole ingredient list. The pantry is placed in the system
prompt with cache_control so repeat calls within 5 minutes are served from cache.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import anthropic
from dotenv import load_dotenv

_ENV_PATH = Path(__file__).parent / ".env"

load_dotenv(_ENV_PATH)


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

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        print("  (pantry filter unavailable: ANTHROPIC_API_KEY not set — ordering everything)")
        return ingredients, []

    client = anthropic.Anthropic(api_key=api_key)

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
        response = client.messages.create(
            model="claude-haiku-4-5",
            max_tokens=2048,
            system=[
                {
                    "type": "text",
                    "text": system_prompt,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            messages=[
                {
                    "role": "user",
                    "content": f"Classify these ingredients:\n{ingredients_text}",
                }
            ],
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

        result = json.loads(text)
        # Trust only the skip list: anything the model didn't explicitly mark as
        # pantry-covered gets ordered, so a forgotten item can't silently vanish.
        skip = set(result.get("skip", []))
        to_order = [i for i in ingredients if i not in skip]
        skipped = [i for i in ingredients if i in skip]
        return to_order, skipped

    except Exception as e:
        print(f"  (pantry filter unavailable: {e} — ordering everything)")
        return ingredients, []
