"""
Shared Paprika API helpers used by sync scripts.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv

BASE_URL = "https://www.paprikaapp.com/api/v1/sync/"
ENV_PATH = Path(__file__).parent / ".env"

load_dotenv(ENV_PATH)

# Paprika 4 cookbook UIDs for this household's account. The API has no cookbook
# list endpoint, so names can't be looked up: these were read off recipes'
# `cookbook_uid`. Renaming a cookbook in the app keeps its UID; deleting and
# recreating one does not. Recipes in "My Cookbook" have `cookbook_uid: null`.
COOKBOOK_SETHI_HOUSE_COOKS = "01A24721-3D29-7000-8937-3CDEDCE8071C"  # tried vegetarian dinners
COOKBOOK_TEST_KITCHEN = "01A24795-906D-7000-A1AC-4D571C0782DF"  # new recipes to try
COOKBOOK_JUST_DESSERTS = "01A24794-3DCB-7000-8804-FA0F75B48D2C"
PLANNING_COOKBOOKS = {COOKBOOK_SETHI_HOUSE_COOKS, COOKBOOK_TEST_KITCHEN}

# Paprika 4 recipe schema version, as written by the app.
METADATA_VERSION = 2


def load_credentials() -> tuple[str, str]:
    """Return (email, password) from environment (loaded from .env)."""
    email = os.environ.get("PAPRIKA_EMAIL")
    password = os.environ.get("PAPRIKA_PASSWORD")
    if not email or not password:
        raise RuntimeError(
            "Could not find Paprika credentials. "
            "Add PAPRIKA_EMAIL and PAPRIKA_PASSWORD to the project .env file."
        )
    return email, password


GET_TIMEOUT = 30
GET_ATTEMPTS = 3


def api_get(path: str, email: str, password: str) -> dict:
    """GET a Paprika API endpoint and return the 'result' value.

    Paprika's API intermittently stalls or returns 5xx; timeouts, connection
    errors, and 5xx responses are retried with backoff. 4xx (e.g. 404 for a
    deleted recipe) is raised immediately.
    """
    url = f"{BASE_URL}{path.lstrip('/')}"
    for attempt in range(1, GET_ATTEMPTS + 1):
        try:
            resp = requests.get(url, auth=(email, password), timeout=GET_TIMEOUT)
            if resp.status_code >= 500 and attempt < GET_ATTEMPTS:
                raise requests.HTTPError(response=resp)
            resp.raise_for_status()
            return resp.json().get("result", {})
        except (requests.Timeout, requests.ConnectionError, requests.HTTPError) as e:
            retryable = not isinstance(e, requests.HTTPError) or (
                e.response is not None and e.response.status_code >= 500
            )
            if not retryable or attempt == GET_ATTEMPTS:
                raise
            time.sleep(2 ** attempt)


def api_post_recipe(recipe: dict, email: str, password: str) -> None:
    """
    POST a recipe (new or updated) to Paprika.

    The sync API requires multipart/form-data with a single `data` field
    containing gzipped JSON of the recipe. A plain JSON POST returns 200 but
    silently does nothing — the gzip wrapper is required.
    """
    uid = recipe["uid"]
    # Recompute hash from the current payload so the server's stored hash
    # matches what we sent. The exact canonical form Paprika uses is unknown,
    # but the server accepts any valid SHA-256 hex string.
    body_for_hash = json.dumps(recipe, sort_keys=True).encode()
    recipe["hash"] = hashlib.sha256(body_for_hash).hexdigest().upper()

    payload = json.dumps(recipe).encode()
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb") as gz:
        gz.write(payload)

    resp = requests.post(
        f"{BASE_URL}recipe/{uid}/",
        files={"data": ("data", buf.getvalue(), "application/octet-stream")},
        auth=(email, password),
        timeout=30,
    )
    resp.raise_for_status()
    result = resp.json()
    if not result.get("result"):
        raise RuntimeError(f"Paprika rejected recipe push: {result}")


def parse_minutes(text: str) -> int | None:
    """Parse a Paprika time string ("15 min", "1 hr 10 min", "1h30m") into minutes."""
    if not text:
        return None
    t = text.lower()
    hours = re.search(r"(\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hour|hours)(?![a-z])", t)
    mins = re.search(r"(\d+)\s*(?:m|min|mins|minute|minutes)(?![a-z])", t)
    if not hours and not mins:
        bare = re.fullmatch(r"\s*(\d+)\s*", t)
        return int(bare.group(1)) if bare else None
    total = (float(hours.group(1)) * 60 if hours else 0) + (int(mins.group(1)) if mins else 0)
    return round(total)


def parse_servings(text: str) -> tuple[int | None, int | None]:
    """Parse a servings string ("4", "4-6", "Serves 2") into (min, max)."""
    m = re.search(r"(\d+)(?:\s*(?:-|–|to)\s*(\d+))?", text or "")
    if not m:
        return None, None
    low = int(m.group(1))
    high = int(m.group(2)) if m.group(2) else low
    return min(low, high), max(low, high)


def create_recipe(
    *,
    name: str,
    ingredients: str,
    directions: str,
    source: str = "",
    source_url: str = "",
    servings: str = "",
    prep_time: str = "",
    cook_time: str = "",
    total_time: str = "",
    difficulty: str = "",
    description: str = "",
    notes: str = "",
    nutritional_info: str = "",
    cookbook_uid: str = COOKBOOK_TEST_KITCHEN,
    email: str | None = None,
    password: str | None = None,
) -> str:
    """
    Create a new recipe in Paprika. Returns the new recipe's UID.

    New recipes go into the Test Kitchen cookbook; Betsy moves them to Sethi
    House Cooks by hand once they're cooked and liked.

    Credentials default to the project .env if not provided.
    """
    if email is None or password is None:
        email, password = load_credentials()

    uid = str(uuid.uuid4()).upper()
    servings_min, servings_max = parse_servings(servings)
    recipe = {
        "uid": uid,
        "name": name,
        "ingredients": ingredients,
        "directions": directions,
        "description": description,
        "notes": notes,
        "nutritional_info": nutritional_info,
        "servings": servings,
        "difficulty": difficulty,
        "prep_time": prep_time,
        "cook_time": cook_time,
        "total_time": total_time,
        "prep_minutes": parse_minutes(prep_time),
        "cook_minutes": parse_minutes(cook_time),
        "total_minutes": parse_minutes(total_time),
        "servings_min": servings_min,
        "servings_max": servings_max,
        "source": source,
        "source_url": source_url,
        "image_url": None,
        "photo": None,
        "photo_hash": None,
        "photo_large": None,
        "photo_url": None,
        "nutrition": None,
        "scale": None,
        "categories": [],
        "cookbook_uid": cookbook_uid,
        "metadata_version": METADATA_VERSION,
        "rating": 0,
        "in_trash": False,
        "is_pinned": False,
        "on_favorites": False,
        "on_grocery_list": False,
        "created": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
    }
    api_post_recipe(recipe, email, password)
    return uid


def trash_recipe(uid: str, email: str | None = None, password: str | None = None) -> None:
    """
    Soft-delete a recipe by re-pushing it with in_trash=True.

    The API has no working DELETE — HTTP DELETE returns 405. Recipes in the
    trash can be emptied manually from the Paprika app.
    """
    if email is None or password is None:
        email, password = load_credentials()
    recipe = api_get(f"/recipe/{uid}/", email, password)
    if not recipe:
        raise RuntimeError(f"Recipe {uid} not found")
    recipe["in_trash"] = True
    api_post_recipe(recipe, email, password)
