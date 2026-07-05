#!/usr/bin/env python3
"""
Sync data/recipes.md with current Paprika data.
Updates ratings and removes trashed recipes.

Usage: python3 sync_recipes.py

Credentials are read from the project .env file (PAPRIKA_EMAIL, PAPRIKA_PASSWORD).
Override with environment variables if needed.
"""

import re
from datetime import date
from pathlib import Path

from paprika import api_get, load_credentials

RECIPES_FILE = Path(__file__).parent / "data" / "recipes.md"


def stars(n):
    return "⭐" * n if n > 0 else None


def main():
    email, password = load_credentials()

    with open(RECIPES_FILE) as f:
        content = f.read()

    # Parse UID table to get name -> UID mapping
    uid_rows = re.findall(r"\| (.+?) \| ([A-F0-9-]{36}) \|", content)
    if not uid_rows:
        print("No UID table found in recipes.md — nothing to sync.")
        return

    print(f"Fetching {len(uid_rows)} recipes from Paprika...")

    paprika = {}
    fetch_errors = []
    for name, uid in uid_rows:
        try:
            r = api_get(f"/recipe/{uid}/", email, password)
        except Exception as e:
            # Skip this recipe — its existing row in recipes.md stays untouched.
            print(f"  {name}: FETCH FAILED ({e}) — leaving existing row as-is")
            fetch_errors.append(name)
            continue
        paprika[name] = {
            "rating": r.get("rating", 0),
            "in_trash": r.get("in_trash", False),
        }
        status = "TRASHED" if r.get("in_trash") else f"rating={r.get('rating', 0)}"
        print(f"  {name}: {status}")

    # Process line by line
    lines = content.splitlines(keepends=True)
    new_lines = []
    changes = []

    for line in lines:
        # Skip UID table rows — don't treat the UID column as a rating cell
        if re.search(r"[A-F0-9]{8}-[A-F0-9]{4}-", line):
            new_lines.append(line)
            continue

        matched = False
        for name, data in paprika.items():
            escaped = re.escape(name)
            if not re.match(rf"^\| \*{{0,2}}{escaped}\*{{0,2}} \|", line):
                continue

            matched = True
            if data["in_trash"]:
                changes.append(f"Removed (trashed): {name}")
                # Drop the line entirely
            elif stars(data["rating"]) is None:
                # No rating — mark as untried (bold name and cell)
                new_line = re.sub(
                    rf"(\| )\*{{0,2}}({escaped})\*{{0,2}}( \| )\*{{0,2}}[^|]+?\*{{0,2}}( \|)",
                    rf"\1**\2**\3**untried**\4",
                    line,
                )
                if new_line != line:
                    changes.append(f"Marked untried: {name}")
                new_lines.append(new_line)
            else:
                # Has rating — update stars, strip bold from name if present
                new_line = re.sub(
                    rf"(\| )\*{{0,2}}({escaped})\*{{0,2}}( \| )\*{{0,2}}[^|]+?\*{{0,2}}( \|)",
                    rf"\1\2\3{stars(data['rating'])}\4",
                    line,
                )
                if new_line != line:
                    changes.append(f"Updated rating: {name}")
                new_lines.append(new_line)
            break

        if not matched:
            new_lines.append(line)

    new_content = "".join(new_lines)

    # Recount untried in the planning pool only, and rebuild the header's name list
    pool_match = re.search(
        r"## Dinner / Mains \(planning pool\)(.*?)## Not for Planning",
        new_content,
        re.DOTALL,
    )
    untried_names = (
        re.findall(r"^\| \*\*(.+?)\*\* \| \*\*untried\*\* \|", pool_match.group(1), re.MULTILINE)
        if pool_match
        else []
    )
    untried = len(untried_names)

    new_content = re.sub(
        r"^\*\*Untried count: \d+\*\*.*$",
        lambda _: f"**Untried count: {untried}** ({', '.join(untried_names)})  ",
        new_content,
        count=1,
        flags=re.MULTILINE,
    )
    new_content = re.sub(
        r"_Last synced: \d{4}-\d{2}-\d{2}_",
        f"_Last synced: {date.today()}_",
        new_content,
    )

    with open(RECIPES_FILE, "w") as f:
        f.write(new_content)

    if changes:
        print(f"\nChanges ({len(changes)}):")
        for c in changes:
            print(f"  {c}")
    else:
        print("\nNo changes — recipes.md is already up to date.")

    print(f"Untried count: {untried}")

    if fetch_errors:
        print(f"\n{len(fetch_errors)} recipe(s) failed to fetch and were not updated:")
        for name in fetch_errors:
            print(f"  - {name}")
        print("Re-run sync_recipes.py to retry.")


if __name__ == "__main__":
    main()
