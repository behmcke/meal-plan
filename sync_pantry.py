#!/usr/bin/env python3
"""
sync_pantry.py — Refresh pantry.json from Paprika (in-stock items only).

Usage:
    uv run sync_pantry.py
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from paprika import api_get, load_credentials

PANTRY_PATH = Path(__file__).parent / "data" / "pantry.json"


def main():
    print("Fetching pantry from Paprika...")
    email, password = load_credentials()

    items = api_get("/pantry/", email, password)
    in_stock = sorted(
        item["ingredient"].lower()
        for item in items
        if item.get("in_stock")
    )

    existing = {}
    if PANTRY_PATH.exists():
        existing = json.loads(PANTRY_PATH.read_text())

    existing["_last_synced"] = str(date.today())
    existing["items"] = in_stock

    PANTRY_PATH.write_text(json.dumps(existing, indent=2) + "\n")
    print(f"Saved {len(in_stock)} in-stock items to {PANTRY_PATH.name}")


if __name__ == "__main__":
    main()
