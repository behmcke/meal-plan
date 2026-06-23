---
name: generate-grocery-list
description: Generate a consolidated grocery list from selected meals. Fetches ingredients from Paprika, deduplicates across recipes, and formats for Kroger ordering.
---

Generate a grocery list for a set of upcoming meals. Follow these steps in order.

## Step 1 — Confirm the meal selection

If Betsy has already named the meals, use those. Otherwise, ask which meals she wants to include before proceeding. Only use recipes from the "Dinner / Mains" planning pool in `data/recipes.md`.

## Step 2 — Fetch ingredients from Paprika

For each selected meal:
- Look up the recipe UID in the `## Paprika UIDs` table in `data/recipes.md`
- Fetch the full recipe using the Paprika v1 API (`GET /api/v1/sync/recipe/{uid}/`) — see `.claude/paprika-api.md` for auth details
- Extract the ingredients list from the response

## Step 3 — Consolidate ingredients

Combine ingredients across all recipes:
- Merge duplicates (e.g., two recipes both need garlic → one line item with combined quantity)
- Group by category for easier shopping: **Produce**, **Dairy**, **Pantry**, **Other**
- Keep quantities specific where possible

## Step 4 — Format for Kroger

Present the final list grouped by category. Format each item as a simple line — name and quantity — so it's easy to search and add in Kroger.

If you mention which items will be "buy in store" vs. delivered, first read `data/preferred_items.json` — produce with a direct `upc` there is delivered, not buy-in-store (see the Produce note in Step 5). Don't predict buy-in-store behavior without checking that file.

Remind Betsy that Kroger delivery is free at a **$35 minimum** — if the list looks light, flag it so she can consider adding pantry staples or other items to the order.

## Step 5 — Offer to place the Kroger order

Ask if Betsy is ready to add the list to her Kroger cart.

If yes, first read `data/preferred_items.json` and check each ingredient against its keys. For any ingredient that matches a preferred item key (e.g., "limes", "yellow onions", "bell pepper"), use the **exact key name** from that file when passing to `kroger_cart.py` — the lookup is an exact lowercase match and will miss preferred UPCs if the name differs even slightly (e.g., "lime" won't hit "limes", "onion" won't hit "yellow onions").

Then run `kroger_cart.py` from the project directory with the item names as arguments:

```bash
uv run kroger_cart.py "whole milk" "garlic" "extra firm tofu" ...
```

Or pipe a newline-separated list:

```bash
uv run kroger_cart.py <<'EOF'
whole milk
garlic
extra firm tofu
EOF
```

**First run:** the script will open a browser for Kroger login, then ask for a zip code to pick a store. Both are saved for future runs.

**Produce:** loose produce items (garlic, onions, peppers, etc.) are detected by PLU code and printed as a "buy in store" list rather than added to the cart — this is intentional for freshness. **Exception:** any produce item with a direct `upc` in `data/preferred_items.json` bypasses PLU detection and is added to the cart for delivery. Check that file before telling Betsy an item will be buy-in-store — most of the common produce (broccoli, red onions, bell pepper, etc.) already has a UPC and will be delivered. Only produce with a `search`-only entry (no `upc`) actually falls back to buy-in-store.

**If an item isn't found:** the script will report it at the end. Tell Betsy which items need to be added to the cart manually on kroger.com.

**Note:** the cart reflects on kroger.com in a browser. The Kroger app may not show it — that's normal for this account, not a script issue.
