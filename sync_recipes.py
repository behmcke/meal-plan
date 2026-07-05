#!/usr/bin/env python3
"""
Sync data/recipes.md with current Paprika data.
Updates ratings, removes trashed recipes, prunes permanently deleted ones, and
adds recipes created directly in the Paprika app (with placeholder columns).

Usage: python3 sync_recipes.py

Credentials are read from the project .env file (PAPRIKA_EMAIL, PAPRIKA_PASSWORD).
Override with environment variables if needed.
"""

from pathlib import Path

import requests

import manifest
from paprika import DINNER_MAIN_CATEGORIES, api_get, load_credentials

RECIPES_FILE = Path(__file__).parent / "data" / "recipes.md"


def fetch_unmanifested(uid_map: dict[str, str], email: str, password: str) -> list[dict]:
    """Fetch non-trashed Paprika recipes missing from the UID table.

    These are recipes added directly in the Paprika app.
    """
    known_uids = {uid.upper() for uid in uid_map.values()}
    try:
        all_recipes = api_get("/recipes/", email, password)
    except Exception as e:
        print(f"\nCould not list Paprika recipes to check for new ones ({e})")
        return []

    found = []
    for entry in all_recipes:
        uid = entry.get("uid", "").upper()
        if not uid or uid in known_uids:
            continue
        try:
            r = api_get(f"/recipe/{uid}/", email, password)
        except Exception as e:
            print(f"\nCould not fetch new Paprika recipe {uid} ({e})")
            continue
        if r and not r.get("in_trash"):
            r["uid"] = uid
            found.append(r)
    return sorted(found, key=lambda r: r.get("name", ""))


def add_unmanifested(content: str, recipes: list[dict]) -> tuple[str, list[str]]:
    """Add manifest and UID-table rows for recipes created directly in the Paprika app.

    Recipes categorized as Dinners + Vegetarian in Paprika go into the planning
    pool with placeholder Format/Cuisine cells; everything else goes under Not
    for Planning pending categorization.
    """
    changes = []
    for r in recipes:
        name = r.get("name") or r["uid"]
        rating = manifest.stars(r.get("rating", 0))
        cook = r.get("cook_time") or r.get("total_time") or ""
        if set(DINNER_MAIN_CATEGORIES) <= set(r.get("categories") or []):
            name_cell, rating_cell = (
                (name, rating) if rating else (f"**{name}**", "**untried**")
            )
            row = (
                f"| {name_cell} | {rating_cell} | ? | ? | {cook} "
                "| Added directly in Paprika — fill in format/cuisine |"
            )
            content = manifest.append_pool_row(content, row)
            changes.append(f"Added to planning pool (new in Paprika): {name}")
        else:
            row = f"| {name} | {rating or 'untried'} | Added directly in Paprika — categorize |"
            content = manifest.append_not_for_planning_row(content, row)
            changes.append(f"Added to Not for Planning (new in Paprika): {name}")
        content = manifest.append_uid_row(content, name, r["uid"])
    return content, changes


def main():
    email, password = load_credentials()

    content = RECIPES_FILE.read_text()

    uid_map = manifest.parse_uid_table(content)
    if not uid_map:
        print("No UID table found in recipes.md — nothing to sync.")
        return

    print(f"Fetching {len(uid_map)} recipes from Paprika...")

    paprika_data = {}
    gone = []  # UIDs that no longer resolve — deleted, or re-added under a new UID
    fetch_errors = []
    for name, uid in uid_map.items():
        try:
            r = api_get(f"/recipe/{uid}/", email, password)
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 404:
                print(f"  {name}: GONE from Paprika (404)")
                gone.append(name)
            else:
                print(f"  {name}: FETCH FAILED ({e}) — leaving existing row as-is")
                fetch_errors.append(name)
            continue
        except Exception as e:
            print(f"  {name}: FETCH FAILED ({e}) — leaving existing row as-is")
            fetch_errors.append(name)
            continue
        if not r:
            # Paprika returns 200 with an empty result for some deleted recipes.
            print(f"  {name}: GONE from Paprika (empty result)")
            gone.append(name)
            continue
        paprika_data[name] = {
            "rating": r.get("rating", 0),
            "in_trash": r.get("in_trash", False),
        }
        status = "TRASHED" if r.get("in_trash") else f"rating={r.get('rating', 0)}"
        print(f"  {name}: {status}")

    new_in_paprika = fetch_unmanifested(uid_map, email, password)

    # A gone name that reappears among the unmanifested recipes was re-added in
    # the app under a new UID — repoint its UID row instead of deleting its rows.
    readded, truly_new = [], []
    for r in new_in_paprika:
        rname = r.get("name")
        if rname in uid_map:
            if rname in gone:
                readded.append(r)
            else:
                print(f"  WARNING: two live copies of '{rname}' in Paprika — not adding a row")
        else:
            truly_new.append(r)

    changes = []
    for r in readded:
        rname = r["name"]
        content = manifest.replace_uid(content, rname, r["uid"])
        gone.remove(rname)
        paprika_data[rname] = {"rating": r.get("rating", 0), "in_trash": False}
        changes.append(f"Re-added in Paprika with new UID: {rname}")

    new_content, sync_changes = manifest.apply_sync(content, paprika_data, gone)
    changes += sync_changes
    new_content, add_changes = add_unmanifested(new_content, truly_new)
    changes += add_changes
    new_content = manifest.refresh_untried_header(new_content)
    new_content = manifest.update_last_synced(new_content)

    RECIPES_FILE.write_text(new_content)

    if changes:
        print(f"\nChanges ({len(changes)}):")
        for c in changes:
            print(f"  {c}")
    else:
        print("\nNo changes — recipes.md is already up to date.")

    print(f"Untried count: {len(manifest.untried_names(new_content))}")

    if truly_new:
        print(
            f"\n{len(truly_new)} new Paprika recipe(s) added with placeholder "
            "Format/Cuisine — ask Claude to fill them in."
        )

    if fetch_errors:
        print(f"\n{len(fetch_errors)} recipe(s) failed to fetch and were not updated:")
        for name in fetch_errors:
            print(f"  - {name}")
        print("Re-run sync_recipes.py to retry.")


if __name__ == "__main__":
    main()
