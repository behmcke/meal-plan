#!/usr/bin/env python3
"""
sync_pantry.py — Refresh pantry.json from Paprika (in-stock items only).

Usage:
    uv run sync_pantry.py
"""

from __future__ import annotations

import json
from datetime import date

from paprika import api_get, load_credentials
from kroger_cart import PANTRY_PATH


def sync_pantry() -> list[str]:
    """Fetch in-stock pantry items from Paprika and write them to PANTRY_PATH.

    Returns the in-stock item names. Shared by the CLI below and the MCP server's
    add_to_kroger_cart tool, which must refresh the pantry before each run.
    """
    email, password = load_credentials()

    items = api_get("/pantry/", email, password)
    in_stock = sorted(
        item["ingredient"].lower()
        for item in items
        if item.get("in_stock")
    )

    PANTRY_PATH.parent.mkdir(parents=True, exist_ok=True)
    existing = {}
    if PANTRY_PATH.exists():
        existing = json.loads(PANTRY_PATH.read_text())

    existing["_last_synced"] = str(date.today())
    existing["items"] = in_stock

    PANTRY_PATH.write_text(json.dumps(existing, indent=2) + "\n")
    return in_stock


def main():
    print("Fetching pantry from Paprika...")
    in_stock = sync_pantry()
    print(f"Saved {len(in_stock)} in-stock items to {PANTRY_PATH.name}")


if __name__ == "__main__":
    main()
