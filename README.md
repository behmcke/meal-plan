# Remy

Household meal planning assistant for Betsy and Ishan. Suggests meals, generates grocery lists, and adds items to a Kroger delivery cart.

## Scripts

- `kroger_cart.py` — add a grocery list to the Kroger delivery cart
- `sync_pantry.py` — refresh `data/pantry.json` from Paprika
- `sync_recipes.py` — sync `data/recipes.md` ratings and removals from Paprika

## Data

- `data/recipes.md` — recipe manifest and planning pool
- `data/pantry.json` — in-stock pantry items (cached from Paprika)
- `data/preferred_items.json` — preferred Kroger search terms and UPCs by ingredient

## Setup

Copy `.env.example` to `.env` and fill in credentials:
- `KROGER_CLIENT_ID`, `KROGER_CLIENT_SECRET` — from developer.kroger.com
- `ANTHROPIC_API_KEY` — from console.anthropic.com
- `PAPRIKA_EMAIL`, `PAPRIKA_PASSWORD` — your Paprika account login
