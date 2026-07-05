#!/usr/bin/env python3
"""
kroger_cart.py — Add a grocery list to a Kroger delivery cart.

Credentials are read from .env (KROGER_CLIENT_ID, KROGER_CLIENT_SECRET).

On first run: opens a browser to log in to Kroger, prompts for a zip code to
pick your store, and saves the refresh token + location ID to
~/.kroger_tokens.json.

Subsequent runs: uses the saved refresh token and location ID silently.

Usage:
    uv run kroger_cart.py "whole milk" "unsalted butter" "all-purpose flour"
    echo -e "garlic\nonion\ntofu" | uv run kroger_cart.py
    uv run kroger_cart.py < ingredients.txt
"""

from __future__ import annotations

import base64
import json
import os
import sys
import threading
import time
import urllib.parse
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import requests
from dotenv import load_dotenv

from pantry_filter import filter_pantry_items

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

ENV_PATH = Path(__file__).parent / ".env"
load_dotenv(ENV_PATH)

PREFERRED_ITEMS_PATH = Path(__file__).parent / "data" / "preferred_items.json"
PANTRY_PATH = Path(os.environ.get("KROGER_PANTRY_PATH") or (Path(__file__).parent / "data" / "pantry.json"))
REDIRECT_URI = "http://localhost:8080/callback"
TOKENS_PATH = Path(os.environ.get("KROGER_TOKENS_PATH") or (Path.home() / ".kroger_tokens.json"))

KROGER_BASE = "https://api.kroger.com/v1"
AUTH_URL = f"{KROGER_BASE}/connect/oauth2/authorize"
TOKEN_URL = f"{KROGER_BASE}/connect/oauth2/token"
PRODUCTS_URL = f"{KROGER_BASE}/products"
CART_URL = f"{KROGER_BASE}/cart/add"
LOCATIONS_URL = f"{KROGER_BASE}/locations"

SCOPES = "product.compact cart.basic:write"

BRAND_PREFERENCE = ["Simple Truth", "Private Selection", "Kroger"]

# ---------------------------------------------------------------------------
# Preferred items
# ---------------------------------------------------------------------------

def load_pantry() -> list[str]:
    """Return lowercase pantry item names from pantry.json."""
    if not PANTRY_PATH.exists():
        return []
    try:
        return json.loads(PANTRY_PATH.read_text()).get("items", [])
    except (json.JSONDecodeError, AttributeError):
        print(f"WARNING: {PANTRY_PATH} is corrupt — skipping pantry filter (run sync_pantry.py)")
        return []


def load_preferred_items() -> dict:
    """Flatten preferred_items.json into {lowercase_name: entry} for fast lookup."""
    if not PREFERRED_ITEMS_PATH.exists():
        return {}
    with open(PREFERRED_ITEMS_PATH) as f:
        data = json.load(f)
    items = {}
    skip_keys = {"_note", "brand_preference"}
    for section_key, section in data.items():
        if section_key in skip_keys or not isinstance(section, dict):
            continue
        for item_key, entry in section.items():
            if item_key == "_note" or not isinstance(entry, dict):
                continue
            items[item_key.lower()] = entry
    return items


def brand_rank(description: str) -> int:
    """Return sort key for brand preference (lower = more preferred)."""
    desc_upper = description.upper()
    for i, brand in enumerate(BRAND_PREFERENCE):
        if brand.upper() in desc_upper:
            return i
    return len(BRAND_PREFERENCE)


# ---------------------------------------------------------------------------
# Credentials
# ---------------------------------------------------------------------------

def load_env_credentials() -> tuple[str, str]:
    """Return (client_id, client_secret) from environment (loaded from .env)."""
    client_id = os.environ.get("KROGER_CLIENT_ID")
    client_secret = os.environ.get("KROGER_CLIENT_SECRET")
    if not client_id or not client_secret:
        sys.exit("Error: KROGER_CLIENT_ID and KROGER_CLIENT_SECRET must be set in .env")
    return client_id, client_secret


def load_tokens() -> dict:
    if TOKENS_PATH.exists():
        with open(TOKENS_PATH) as f:
            return json.load(f)
    return {}


def save_tokens(tokens: dict) -> None:
    # Kroger invalidates the old refresh token on every rotation, so a half-written
    # file here means re-auth from scratch — write to a temp file and swap atomically.
    tmp_path = TOKENS_PATH.with_suffix(".tmp")
    with open(tmp_path, "w") as f:
        json.dump(tokens, f, indent=2)
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, TOKENS_PATH)

# ---------------------------------------------------------------------------
# OAuth helpers
# ---------------------------------------------------------------------------

def basic_auth_header(client_id: str, client_secret: str) -> str:
    creds = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    return f"Basic {creds}"


def exchange_code_for_tokens(code: str, client_id: str, client_secret: str) -> dict:
    resp = requests.post(
        TOKEN_URL,
        headers={
            "Authorization": basic_auth_header(client_id, client_secret),
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT_URI,
        },
        timeout=60,
    )
    resp.raise_for_status()
    return resp.json()


def refresh_access_token(refresh_token: str, client_id: str, client_secret: str) -> dict:
    resp = requests.post(
        TOKEN_URL,
        headers={
            "Authorization": basic_auth_header(client_id, client_secret),
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        },
        timeout=60,
    )
    resp.raise_for_status()
    return resp.json()

# ---------------------------------------------------------------------------
# Local OAuth callback server
# ---------------------------------------------------------------------------

class _CallbackHandler(BaseHTTPRequestHandler):
    auth_code: str | None = None
    error: str | None = None

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)
        if "code" in params:
            _CallbackHandler.auth_code = params["code"][0]
            body = b"<h2>Authorized! You can close this tab.</h2>"
        elif "error" in params:
            _CallbackHandler.error = params.get("error_description", ["unknown error"])[0]
            body = b"<h2>Authorization failed. Check the terminal.</h2>"
        else:
            body = b"<h2>Unexpected callback. Check the terminal.</h2>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass  # suppress access log noise


def run_oauth_flow(client_id: str, client_secret: str) -> dict:
    """Open browser for Kroger login, wait for callback, return token payload."""
    params = urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": SCOPES,
    })
    url = f"{AUTH_URL}?{params}"

    server = HTTPServer(("localhost", 8080), _CallbackHandler)
    server.timeout = 120

    print("Opening your browser for Kroger login...")
    print(f"If it doesn't open automatically, visit:\n  {url}\n")
    webbrowser.open(url)

    deadline = time.time() + 120
    while time.time() < deadline:
        server.handle_request()
        if _CallbackHandler.auth_code or _CallbackHandler.error:
            break

    server.server_close()

    if _CallbackHandler.error:
        sys.exit(f"OAuth error: {_CallbackHandler.error}")
    if not _CallbackHandler.auth_code:
        sys.exit("Timed out waiting for Kroger login. Please try again.")

    print("Login successful. Exchanging code for tokens...")
    return exchange_code_for_tokens(_CallbackHandler.auth_code, client_id, client_secret)

# ---------------------------------------------------------------------------
# Store location picker
# ---------------------------------------------------------------------------

def pick_location(access_token: str) -> str:
    """Prompt for zip code, list nearby Kroger stores, return chosen location ID."""
    zip_code = input("Enter your zip code to find your Kroger store: ").strip()
    resp = requests.get(
        LOCATIONS_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        params={
            "filter.zipCode.near": zip_code,
            "filter.limit": 10,
            "filter.chain": "KROGER",
        },
        timeout=60,
    )
    resp.raise_for_status()
    locations = resp.json().get("data", [])

    if not locations:
        sys.exit(f"No Kroger locations found near {zip_code}.")

    print(f"\nKroger stores near {zip_code}:")
    for i, loc in enumerate(locations, 1):
        addr = loc.get("address", {})
        name = loc.get("name", "Kroger")
        street = addr.get("addressLine1", "")
        city = addr.get("city", "")
        state = addr.get("state", "")
        print(f"  {i}. {name} — {street}, {city}, {state}  [id: {loc['locationId']}]")

    while True:
        choice = input(f"\nChoose a store (1–{len(locations)}): ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(locations):
            return locations[int(choice) - 1]["locationId"]
        print("Invalid choice, try again.")

# ---------------------------------------------------------------------------
# Auth entry point
# ---------------------------------------------------------------------------

# Kroger rotates the refresh token on every use and invalidates the old one, so
# only one read-refresh-persist sequence may be in flight per process — two
# concurrent server tool calls would otherwise both consume the same token.
_token_refresh_lock = threading.Lock()


def get_kroger_access_token(client_id: str, client_secret: str) -> tuple[str, str]:
    """Headless auth for server use: volume-first refresh token, env seed on cold start.

    Reads the latest refresh token from TOKENS_PATH (Railway volume), falling back to
    the KROGER_REFRESH_TOKEN env seed only on cold start (empty volume). Persists the
    rotated refresh token before returning so the next call reads the live token, not a
    consumed one.
    """
    with _token_refresh_lock:
        tokens = load_tokens()
        refresh_token = tokens.get("refresh_token") or os.environ.get("KROGER_REFRESH_TOKEN")
        if not refresh_token:
            raise RuntimeError(
                "No Kroger refresh token: set KROGER_REFRESH_TOKEN or seed the volume"
            )
        new_tokens = refresh_access_token(refresh_token, client_id, client_secret)
        tokens["access_token"] = new_tokens["access_token"]
        tokens["refresh_token"] = new_tokens.get("refresh_token", refresh_token)
        location_id = os.environ.get("KROGER_LOCATION_ID") or tokens.get("location_id")
        if not location_id:
            raise RuntimeError("No Kroger location ID: set KROGER_LOCATION_ID")
        tokens["location_id"] = location_id
        save_tokens(tokens)
        return tokens["access_token"], location_id


def get_access_token_and_location(client_id: str, client_secret: str) -> tuple[str, str]:
    """Return (access_token, location_id), refreshing or running full OAuth as needed."""
    tokens = load_tokens()

    if tokens.get("refresh_token"):
        try:
            new_tokens = refresh_access_token(tokens["refresh_token"], client_id, client_secret)
            tokens["access_token"] = new_tokens["access_token"]
            if "refresh_token" in new_tokens:
                tokens["refresh_token"] = new_tokens["refresh_token"]
            if not tokens.get("location_id"):
                tokens["location_id"] = pick_location(tokens["access_token"])
                print(f"Store saved (location ID: {tokens['location_id']})\n")
            save_tokens(tokens)
            return tokens["access_token"], tokens["location_id"]
        except requests.HTTPError:
            print("Refresh token expired — re-authorizing...")

    new_tokens = run_oauth_flow(client_id, client_secret)
    tokens["access_token"] = new_tokens["access_token"]
    tokens["refresh_token"] = new_tokens["refresh_token"]

    if not tokens.get("location_id"):
        tokens["location_id"] = pick_location(tokens["access_token"])
        print(f"Store saved (location ID: {tokens['location_id']})\n")

    save_tokens(tokens)
    return tokens["access_token"], tokens["location_id"]

# ---------------------------------------------------------------------------
# Product search + cart
# ---------------------------------------------------------------------------

def search_product(item: str, location_id: str, access_token: str, apply_brand_rank: bool = True) -> dict | None:
    """Return the best delivery-eligible product for item, or None if not found.

    When apply_brand_rank is True, fetches up to 5 results and re-ranks by brand
    preference before picking one. When False, returns Kroger's top result as-is
    (used when a specific preferred search term was already provided).
    """
    resp = requests.get(
        PRODUCTS_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        params={
            "filter.term": item,
            "filter.locationId": location_id,
            "filter.fulfillment": "dth",  # delivery-eligible products
            "filter.limit": 5 if apply_brand_rank else 1,
        },
        timeout=60,
    )
    resp.raise_for_status()
    products = resp.json().get("data", [])
    if not products:
        return None
    if apply_brand_rank:
        # Stable sort: preferred brands float to the top; Kroger relevance order breaks ties.
        products.sort(key=lambda p: brand_rank(p.get("description", "")))
    return products[0]


def add_to_cart(upc: str, access_token: str) -> None:
    resp = requests.put(
        CART_URL,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        json={"items": [{"upc": upc, "quantity": 1, "modality": "DELIVERY"}]},
        timeout=60,
    )
    resp.raise_for_status()


PLU_PREFIXES = ("0000000083", "0000000094")  # conventional and organic loose produce


def is_plu(upc: str) -> bool:
    return any(upc.startswith(prefix) for prefix in PLU_PREFIXES)


def resolve_item(item: str, preferred: dict, location_id: str, access_token: str) -> dict:
    """Decide what should happen with an item without modifying the cart.

    Returns {"item", "action", ...} where action is one of:
      - "add":          upc + desc populated; caller should PUT to cart
      - "buy_in_store": loose produce (PLU code), no cart action
      - "not_found":    Kroger returned nothing for the search
    """
    pref = preferred.get(item.lower())

    # Preferred UPC: skip search entirely.
    if pref and pref.get("upc"):
        return {"item": item, "action": "add", "upc": pref["upc"], "desc": "(preferred UPC)"}

    # Use preferred search term if available, otherwise fall back to item name.
    has_preferred_search = bool(pref and pref.get("search"))
    search_term = pref["search"] if has_preferred_search else item
    product = search_product(search_term, location_id, access_token, apply_brand_rank=not has_preferred_search)

    if not product:
        return {"item": item, "action": "not_found"}

    upc = product.get("upc") or product.get("productId")
    if not upc:
        return {"item": item, "action": "not_found"}
    desc = product.get("description", "?")
    if is_plu(upc):
        return {"item": item, "action": "buy_in_store"}
    return {"item": item, "action": "add", "upc": upc, "desc": desc}


def process_items(items: list[str], location_id: str, access_token: str) -> dict:
    preferred = load_preferred_items()
    pantry = load_pantry()

    # Filter out pantry-covered ingredients before hitting the Kroger API.
    skipped = []
    if pantry:
        print("Checking ingredients against pantry...")
        items_to_order, skipped = filter_pantry_items(items, pantry)
        if skipped:
            print("Skipping (already in pantry):")
            for item in skipped:
                print(f"  - {item}")
            print()
        items = items_to_order

    items = [i.strip() for i in items if i.strip()]
    if not items:
        return {"added": [], "buy_in_store": [], "not_found": [], "skipped_pantry": skipped}

    # Parallel search phase — I/O-bound, so threads give a real speedup.
    print(f"Searching {len(items)} item(s)...")
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(
            lambda i: resolve_item(i, preferred, location_id, access_token),
            items,
        ))

    # Serial cart-add phase — keeps per-item error recovery + readable output.
    added = []
    not_found = []
    buy_in_store = []

    for r in results:
        item = r["item"]
        if r["action"] == "add":
            print(f"  Adding: {item}...", end=" ", flush=True)
            try:
                add_to_cart(r["upc"], access_token)
                print(f"added → {r['desc']}")
                added.append(item)
            except requests.HTTPError as e:
                print(f"failed → {e}")
                not_found.append(item)
        elif r["action"] == "buy_in_store":
            print(f"  {item} → produce, buy in store")
            buy_in_store.append(item)
        elif r["action"] == "not_found":
            print(f"  {item} → not found")
            not_found.append(item)

    print()
    if buy_in_store:
        print("Buy fresh in store:")
        for item in buy_in_store:
            print(f"  - {item}")
    if not_found:
        print("Not found (add manually):")
        for item in not_found:
            print(f"  - {item}")

    return {
        "added": added,
        "buy_in_store": buy_in_store,
        "not_found": not_found,
        "skipped_pantry": skipped,
    }

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def read_items() -> list[str]:
    if len(sys.argv) > 1:
        return sys.argv[1:]
    if not sys.stdin.isatty():
        return sys.stdin.read().splitlines()
    sys.exit("Usage: uv run kroger_cart.py item1 item2 ...\n   or: echo -e 'item1\\nitem2' | uv run kroger_cart.py")


def main():
    items = [i.strip() for i in read_items() if i.strip()]
    if not items:
        sys.exit("No items provided.")

    print(f"Adding {len(items)} item(s) to Kroger cart...\n")

    client_id, client_secret = load_env_credentials()
    access_token, location_id = get_access_token_and_location(client_id, client_secret)
    process_items(items, location_id, access_token)


if __name__ == "__main__":
    main()
