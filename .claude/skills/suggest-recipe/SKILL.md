---
name: suggest-recipe
description: Find and propose new recipes to add to the meal plan library. Handles recipe search via WebSearch + WebFetch, filtering against household requirements, and library fit analysis.
---

You are helping find a new recipe to add to the household meal plan library in Paprika. Follow these steps in order.

## Step 1 — Understand the request

If Betsy has given specific direction (cuisine type, format, who will be cooking), note it. Otherwise, proceed to Step 2 and let library gaps drive the suggestion.

## Step 2 — Check library gaps

Read `data/recipes.md` and identify underrepresented cuisines or formats. New recipes should fill gaps rather than pile onto what's already well-represented. Note any formats that are missing (e.g., soups, baked dishes, stir-fries, curries).

Also note the **last suggested format** line at the top of `data/recipes.md`. Whatever format is listed there must not be the primary suggestion — if the last suggested format was soup, don't lead with another soup. It's fine to mention it as a lower-priority option if the library truly needs it, but flag it explicitly and offer a non-soup alternative as the lead.

## Step 3 — Find candidate recipes

Use **WebSearch + WebFetch** to find candidates from reputable recipe sites (Cookie + Kate, Feel Good Foodie, The Mediterranean Dish, Love & Lemons, Pinch of Yum, etc.). Search without domain restrictions and fetch promising URLs directly to confirm ratings and ingredients.

**Minimum bar for any recipe:**
- 4.7+ stars and 50+ reviews

All other requirements (dietary rules, avoid list, equipment, who-cooks-what) are in `.claude/household-preferences.md` — apply them in full when filtering candidates.

## Step 4 — Present options

Offer **2–3 candidates** with format variety — e.g., one soup, one baked dish, one stir-fry or curry. Options should complement each other so there's something appropriate for different energy levels and moods.

For each candidate, include:
- Name and source URL
- Cuisine type and format
- Estimated prep + cook time
- Protein source
- Why it fits the library (what gap it fills)
- Any flags (Instant Pot, precise timing, etc.)
- Whether it's more of an Ishan cook or a Betsy cook

## Step 5 — Add the chosen recipe

Once Betsy explicitly confirms which recipe she wants:

1. Fetch the recipe's full ingredients and directions from the source URL via WebFetch.
2. Push it to Paprika via `paprika.create_recipe(...)`. Use `DINNER_MAIN_CATEGORIES` for the `categories` arg so it lands in the Dinners / Vegetarian sections. Pass through `name`, `ingredients`, `directions`, `source`, `source_url`, and whichever of `servings` / `prep_time` / `cook_time` / `total_time` the source provides. Remember: never manually number the `directions` steps — Paprika auto-numbers, and double-numbering crashes the app.
3. Update `data/recipes.md` — add the recipe as untried in the Dinner / Mains planning pool (include Format, Cuisine, Cook Time, and any relevant Notes) and in the Paprika UIDs table at the bottom (with the UID returned by `create_recipe`). Also update the **Last suggested format** line at the top to match the format just added.

Do not push to Paprika or update `data/recipes.md` until Betsy confirms her choice.

Example:

```python
from paprika import create_recipe, DINNER_MAIN_CATEGORIES

uid = create_recipe(
    name="Recipe Name",
    ingredients="...multi-line string...",
    directions="...multi-line string, no leading numbers...",
    source="Cookie + Kate",
    source_url="https://...",
    total_time="45 min",
    categories=DINNER_MAIN_CATEGORIES,
)
```

## Step 6 — Confirm and suggest

- Confirm the recipe is live in Paprika and `data/recipes.md` has been updated
- Ask Betsy if she'd like to plan a meal using this recipe soon, or save it for later
