#!/usr/bin/env python3
"""
Sync data/recipes.md with current Paprika data.

The planning pool mirrors the Sethi House Cooks (tried) and Test Kitchen
(untried) cookbooks. Sync follows cookbook moves and renames, drops trashed
and deleted recipes, and adds recipes created directly in the Paprika app.

Usage: uv run sync_recipes.py

Credentials are read from the project .env file (PAPRIKA_EMAIL, PAPRIKA_PASSWORD).
"""

from pathlib import Path
from typing import Callable

import requests

import manifest
from paprika import COOKBOOK_SETHI_HOUSE_COOKS, PLANNING_COOKBOOKS, api_get, load_credentials

RECIPES_FILE = Path(__file__).parent / "data" / "recipes.md"


def fetch_unmanifested(
    uid_map: dict[str, str], email: str, password: str, log: Callable = print
) -> list[dict]:
    """Fetch non-trashed Paprika recipes missing from the UID table."""
    known_uids = {uid.upper() for uid in uid_map.values()}
    try:
        all_recipes = api_get("/recipes/", email, password)
    except Exception as e:
        log(f"\nCould not list Paprika recipes to check for new ones ({e})")
        return []

    found = []
    for entry in all_recipes:
        uid = entry.get("uid", "").upper()
        if not uid or uid in known_uids:
            continue
        try:
            r = api_get(f"/recipe/{uid}/", email, password)
        except Exception as e:
            log(f"\nCould not fetch new Paprika recipe {uid} ({e})")
            continue
        if r and not r.get("in_trash"):
            r["uid"] = uid
            found.append(r)
    return sorted(found, key=lambda r: r.get("name", ""))


def fetch_category_names(email: str, password: str, log: Callable = print) -> dict[str, str]:
    """Return {category_uid: name} for the account, or {} if the fetch fails."""
    try:
        return {c["uid"]: c["name"] for c in api_get("/categories/", email, password)}
    except Exception as e:
        log(f"\nCould not fetch Paprika categories ({e}) — new rows get ? for Format/Cuisine")
        return {}


def recipe_state(name: str, r: dict, category_names: dict[str, str]) -> dict:
    """Return the apply_sync entry for a fetched Paprika recipe."""
    cookbook = r.get("cookbook_uid")
    tried = cookbook == COOKBOOK_SETHI_HOUSE_COOKS
    categories = [category_names[c] for c in r.get("categories") or [] if c in category_names]
    cook_time = r.get("total_time") or r.get("cook_time") or ""
    return {
        "in_pool": cookbook in PLANNING_COOKBOOKS and not r.get("in_trash"),
        "tried": tried,
        "row": manifest.pool_row(name, tried, categories, cook_time),
    }


def sync(
    content: str, email: str, password: str, log: Callable = print
) -> tuple[str, list[str], list[str]]:
    """Return (new_content, changes, fetch_errors) for the manifest against live Paprika."""
    uid_map = manifest.parse_uid_table(content)
    log(f"Fetching {len(uid_map)} recipes from Paprika...")

    fetched = {}  # manifest name -> Paprika recipe dict
    gone = []  # UIDs that no longer resolve — deleted, or re-added under a new UID
    fetch_errors = []
    for name, uid in uid_map.items():
        try:
            r = api_get(f"/recipe/{uid}/", email, password)
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 404:
                log(f"  {name}: GONE from Paprika (404)")
                gone.append(name)
            else:
                log(f"  {name}: FETCH FAILED ({e}) — leaving existing rows as-is")
                fetch_errors.append(name)
            continue
        except Exception as e:
            log(f"  {name}: FETCH FAILED ({e}) — leaving existing rows as-is")
            fetch_errors.append(name)
            continue
        if not r:
            # Paprika returns 200 with an empty result for some deleted recipes.
            log(f"  {name}: GONE from Paprika (empty result)")
            gone.append(name)
            continue
        fetched[name] = r

    # Follow renames made in the Paprika app so manifest names match what's on screen.
    renames = {
        name: r["name"].strip()
        for name, r in fetched.items()
        if not r.get("in_trash") and (r.get("name") or "").strip() not in ("", name)
    }
    content, applied, changes = manifest.apply_renames(content, renames)
    fetched = {applied.get(n, n): r for n, r in fetched.items()}
    uid_map = manifest.parse_uid_table(content)

    # A gone name that reappears among the unmanifested recipes was re-added in
    # the app under a new UID — repoint its UID row instead of deleting its rows.
    for r in fetch_unmanifested(uid_map, email, password, log):
        rname = (r.get("name") or "").strip() or r["uid"]
        if rname in uid_map:
            if rname in gone:
                content = manifest.replace_uid(content, rname, r["uid"])
                gone.remove(rname)
                fetched[rname] = r
                changes.append(f"Re-added in Paprika with new UID: {rname}")
            else:
                log(f"  WARNING: two live copies of '{rname}' in Paprika — not adding a row")
            continue
        content = manifest.append_uid_row(content, rname, r["uid"])
        fetched[rname] = r
        changes.append(f"New in Paprika: {rname}")

    category_names = fetch_category_names(email, password, log)
    paprika_data = {n: recipe_state(n, r, category_names) for n, r in fetched.items()}
    content, sync_changes = manifest.apply_sync(content, paprika_data, gone)
    changes += sync_changes
    content = manifest.refresh_untried_header(content)
    return content, changes, fetch_errors


def main():
    email, password = load_credentials()
    content = RECIPES_FILE.read_text()
    if not manifest.parse_uid_table(content):
        print("No UID table found in recipes.md — nothing to sync.")
        return

    new_content, changes, fetch_errors = sync(content, email, password)
    new_content = manifest.update_last_synced(new_content)
    RECIPES_FILE.write_text(new_content)

    if changes:
        print(f"\nChanges ({len(changes)}):")
        for c in changes:
            print(f"  {c}")
    else:
        print("\nNo changes — recipes.md is already up to date.")

    print(f"Untried count: {len(manifest.untried_names(new_content))}")

    if any(c.startswith("Added to planning pool") for c in changes):
        print("\nNew planning-pool rows were added — ask Claude to fill in any ? cells.")

    if fetch_errors:
        print(f"\n{len(fetch_errors)} recipe(s) failed to fetch and were not updated:")
        for name in fetch_errors:
            print(f"  - {name}")
        print("Re-run sync_recipes.py to retry.")


if __name__ == "__main__":
    main()
