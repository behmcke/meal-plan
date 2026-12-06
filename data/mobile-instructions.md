# Mobile Workflow Instructions (Remy)

These procedures govern meal planning from the Claude mobile/web app via the meal-plan
MCP connector. They mirror the Mac's Claude Code skills — this file is the single
canonical mobile copy. To change it: edit here, `git push` (no redeploy needed; the
server reads it live from GitHub via `get_instructions`).

The household context (who cooks, dietary rules, guiding principles) lives in the
Project system prompt. Follow both.

## Grocery list → Kroger cart

1. **Confirm the meal selection.** If the user has named the meals, use those;
   otherwise ask. Only use recipes from the "Dinner / Mains (planning pool)" section
   of `list_recipes` output.
2. **Fetch ingredients** with `get_recipe_ingredients(recipe_names)`. Names must match
   the manifest table exactly.
3. **Consolidate.** Merge duplicates across recipes (two recipes needing garlic → one
   line with combined quantity). Group by **Produce / Dairy / Pantry / Other**. Keep
   quantities specific where possible.
4. **Present the list** grouped by category, each item a simple name + quantity line.
   Remind the user that Kroger delivery is free at a **$35 minimum** — if the list
   looks light, flag it so they can add pantry staples.
5. **On confirmation, map names to preferred keys.** Check every ingredient against
   the "Current preferred-item keys" list appended below these instructions. For any
   match, pass the **exact key** — the lookup is an exact lowercase match, so "lime"
   won't hit "limes" and "onion" won't hit "yellow onions".
6. **Call `add_to_kroger_cart(items)`** with the final flat list of names. The tool
   refreshes the pantry from Paprika first and skips already-stocked items.
7. **Report the result.** `added` is in the cart; `buy_in_store` is loose produce
   intentionally left for in-store freshness (produce with a preferred UPC is
   delivered and won't appear here); `not_found` must be added manually on
   kroger.com; `skipped_pantry` was filtered out as already stocked — mention these
   so a stale pantry entry gets caught. The cart shows on kroger.com and in the
   Kroger app.

Don't predict which items will be buy-in-store vs. delivered before calling the tool —
the result tells you.

## Suggesting and adding a new recipe

Only search for new recipes when explicitly asked — never proactively. There is no cap
on untried recipes.

1. **Understand the request** (cuisine, format, who will cook), or let library gaps
   drive the suggestion.
2. **Check library gaps** in `list_recipes` output: underrepresented cuisines and
   formats. Respect the **"Last suggested format"** line at the top — never lead with
   that format again; if the library truly needs it, flag it explicitly and lead with
   an alternative.
3. **Find candidates** via web search on reputable recipe sites (Cookie + Kate, Feel
   Good Foodie, The Mediterranean Dish, Love & Lemons, Pinch of Yum, etc.).
   **Minimum bar: 4.7+ stars and 50+ reviews.** Apply all household rules from the
   Project context (vegetarian, no eggs, avoid list, kitchen equipment). **Never
   suggest Moroccan / North African recipes** — the household doesn't enjoy those
   flavors.
4. **Present 2–3 candidates** with format variety (not all soups). For each: name and
   source URL, cuisine and format, estimated prep + cook time, protein source, what
   library gap it fills, any flags (Instant Pot, precise timing, marinade lead time),
   and whether it's more of an Ishan cook or a Betsy cook.
5. **Only after the user explicitly confirms a choice**, fetch the full recipe from
   the source and call `create_recipe(...)`:
   - `directions` must have **no manual step numbers** — Paprika auto-numbers, and
     double-numbering crashes the app.
   - `manifest_row` is one complete Dinner/Mains table row:
     `| Name | untried | format | Cuisine | ~X min | Notes |`
   - `format_word` is the single-word format from that row (soup, baked, curry, …); the
     tool uses it to update the "Last suggested format" tracker.
   The tool creates the recipe in Paprika (categorized as a dinner main) and commits
   the manifest and UID rows to `recipes.md` on GitHub.
6. **Confirm** the recipe is live, then ask whether to plan a meal with it soon or
   save it for later.

## Standing constraints

- Protein is non-negotiable: every meal plan accounts for adequate protein on a
  vegetarian, no-egg diet.
- Variety: avoid clustering similar cuisines or repeating main ingredients within one
  planning window.
- Only plan from the Dinner / Mains planning pool — never sides, desserts, condiments,
  or non-vegetarian rows. Recipes in Paprika's My Cookbook and Just Desserts are
  ignored unless the user asks for one by name.
- A Notes cell reading "No protein — pair with a protein side" means the dish needs
  a protein side added to the plan.
- `untried` rows are in Paprika's Test Kitchen cookbook; `tried` rows are in Sethi House
  Cooks. If the list looks stale, `sync_recipes` returns a fresh view (ephemeral —
  persisting it happens on the Mac).
- Never suggest moving a recipe to another cookbook or tagging it differently.
- Never look up or invent UPCs for preferred items — Betsy adds those manually on the
  Mac.
- When Betsy flags a term or concept she doesn't know, explain it from first
  principles before acting on it.
