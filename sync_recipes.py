#!/usr/bin/env python3
"""
Sync data/recipes.md with current Paprika data.
Updates ratings, removes trashed recipes, and prunes permanently deleted ones.

Usage: python3 sync_recipes.py

Credentials are read from the project .env file (PAPRIKA_EMAIL, PAPRIKA_PASSWORD).
Override with environment variables if needed.
"""

from pathlib import Path

import requests

import manifest
from paprika import api_get, load_credentials

RECIPES_FILE = Path(__file__).parent / "data" / "recipes.md"


def main():
    email, password = load_credentials()

    content = RECIPES_FILE.read_text()

    uid_map = manifest.parse_uid_table(content)
    if not uid_map:
        print("No UID table found in recipes.md — nothing to sync.")
        return

    print(f"Fetching {len(uid_map)} recipes from Paprika...")

    paprika_data = {}
    gone = []  # UIDs that no longer resolve — the recipe was permanently deleted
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

    new_content, changes = manifest.apply_sync(content, paprika_data, gone)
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

    if fetch_errors:
        print(f"\n{len(fetch_errors)} recipe(s) failed to fetch and were not updated:")
        for name in fetch_errors:
            print(f"  - {name}")
        print("Re-run sync_recipes.py to retry.")


if __name__ == "__main__":
    main()
