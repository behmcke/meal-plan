# Remy — Project Context

## What This Project Is

Remy is a household meal planning tool for Betsy and Ishan. The core goals are:

1. Maintain a **growing curated recipe library** of approved household meals
2. **Select 2–3 upcoming meals** from that library at a time
3. **Generate a grocery list** from the selected meals
4. (Nice to have) Help place a **Kroger delivery order** from the grocery list

Meals are planned a few days at a time. Lunches are almost always leftovers from the previous night's dinner, so dinner planning drives the whole system.

---

## The Household

Remy serves a two-person vegetarian household. Detailed dietary rules, cooking
preferences, protein needs, and who-cooks-what live in
`.claude/household-preferences.md` (kept local, not checked in).

---

## Current Favorite Meals

These are the household's established, approved recipes — a starting point for the recipe library:

- Black bean enchiladas
- Eggplant parmesan
- Fried rice (with tofu)
- Asian noodle stir fry (with tofu)
- Vegetarian chili
- Pav bhaji
- Tofu patty melts

---

## Grocery Shopping

- Delivery from **Kroger**, a few times per week
- Free delivery when the order hits a **$35 minimum**
- No hard budget limit
- Use the `/generate-grocery-list` skill for any grocery list request — it handles ingredient fetching, consolidation, and Kroger formatting

---

## Technical Architecture

### Recipe Storage: Paprika
All recipes live in **Paprika Recipe Manager** (paprikaapp.com). Both Betsy and Ishan have access. Paprika is the source of truth for the recipe library — it handles display, shared access, and screen-on mode while cooking. We are not replacing it.

Paprika also has built-in meal calendar, grocery list, and pantry features. These are used occasionally. If the new system produces a better workflow for any of these, it's fine to route around them — we are not attached to staying inside Paprika's UI for planning.

### Planning Interface: Claude
Claude is the conversational interface for everything above the recipe layer:
- Suggesting which 2–3 meals to make next (based on preferences, variety, available time)
- Generating a grocery list from selected meals
- Placing a Kroger delivery order from the grocery list

The interaction model is conversational: Betsy describes what she wants ("we have about 45 minutes tonight and haven't had anything Asian in a while") and Claude does the planning work.

### Integration Approach
Paprika is read and written via the **unofficial Paprika v1 API** — see `.claude/paprika-api.md` for endpoints, auth details, and the `paprika.create_recipe(...)` helper used by `/suggest-recipe` to push new recipes directly.

### Recipe Manifest
The project maintains **`data/recipes.md`**, Claude's index of what's in Paprika. Betsy doesn't read it; it exists so Claude can find recipes and plan without fetching the whole library from the slow Paprika API (about 3 minutes for every recipe). It holds the planning pool (with format, cuisine, cook time and notes for variety checks) and a name → UID table for every recipe.

**Keeping it in sync:**
- Claude updates `data/recipes.md` whenever it adds a recipe via the Paprika API
- To do a full re-sync from Paprika, run `uv run sync_recipes.py` (any directory works) — it sets tried/untried from each recipe's cookbook, follows recipes moved into or out of the planning cookbooks, renames rows to match names changed in the app, removes trashed/deleted recipes, and adds recipes created directly in the app. New planning-pool rows get Format/Cuisine/protein from their Paprika categories; Claude fills in any `?` cells that remain

### Kroger Integration
Complete. The workflow: Claude generates a consolidated ingredient list → `kroger_cart.py` filters pantry items, looks up preferred products, and adds everything to a Kroger delivery cart.

**Credentials stored in `.env`:**
- `KROGER_CLIENT_ID`, `KROGER_CLIENT_SECRET` — from developer.kroger.com
- `ANTHROPIC_API_KEY` — used by the pantry filter (Claude Haiku)
- `PAPRIKA_EMAIL`, `PAPRIKA_PASSWORD` — used by `paprika.py` and sync scripts

**Auth flow:** OAuth Authorization Code — first run opens a browser for Kroger login and prompts for zip code to pick a store. Tokens and location ID saved to `~/.kroger_tokens.json` for subsequent runs.

**Key files:**
- `kroger_cart.py` — main script; searches Kroger catalog and adds items to cart
- `data/preferred_items.json` — maps ingredient names to preferred Kroger search terms or direct UPCs; brand preference is Simple Truth → Private Selection → Kroger
- `pantry_filter.py` — calls Claude (Haiku) to semantically match ingredients before each run: skips items already in the pantry, and maps the rest to `data/preferred_items.json` keys (so "lime juice" finds "limes"). An entry's optional `note` (e.g. "default for plain 'tofu'") guides that match
- `data/pantry.json` — local cache of in-stock Paprika pantry items
- `sync_pantry.py` — refreshes `data/pantry.json` from the Paprika API; run before a grocery trip if the pantry has changed

**Notes:** The laptop (`~/.kroger_tokens.json`) and the Railway server each hold their own Kroger refresh token from separate browser logins — never copy one to the other, since Kroger rotates tokens on use and a shared token means each side invalidates the other. Every item, loose produce included, is added to the cart: a direct UPC in `data/preferred_items.json` is used as-is; otherwise the preferred search term, then the plain item name, is searched for a delivery-eligible product. Cart reflects on kroger.com and in the Kroger app.

---

## Recipe Library Rules

**Paprika cookbooks:**
- **Sethi House Cooks** holds all of the household's vegetarian dinner recipes.
- **Test Kitchen** is where every new recipe goes. Betsy moves a recipe to Sethi House Cooks by hand once it's been cooked and liked.
- **My Cookbook** and **Just Desserts** are ignored by Remy unless Betsy specifically asks for something in them. My Cookbook holds salads, snacks, breakfast, and non-veg recipes; the Salad, Snack, Non-veg and Breakfast categories belong only there.

**Planning pool:** Only pull meal suggestions from the "Dinner / Mains" planning pool in `data/recipes.md`, which mirrors the Sethi House Cooks and Test Kitchen cookbooks. A Notes cell reading "No protein — pair with a protein side" means that meal needs a protein side in the plan.

**Tried vs. untried:** A recipe in Sethi House Cooks has been tried and kept, whether or not it has a rating. A recipe in Test Kitchen is untried. Ratings aren't tracked.

**Betsy's filing is authoritative.** Never suggest moving a recipe to another cookbook or tagging it differently.

**Finding new recipes:** Any request to find or add a new recipe — whether Betsy invokes `/suggest-recipe` directly or asks conversationally — should run the `/suggest-recipe` skill. Always present options for Betsy to choose from before adding anything to Paprika.

---

## Guiding Principles for This Project

- **Respect both preferences equally.** Betsy's need for speed and low-stress cooking is as valid as Ishan's preference for taste and whole ingredients. Solutions should serve both without treating one as the default.
- **Protein is non-negotiable.** Every meal plan should account for adequate protein given a vegetarian diet with no eggs.
- **Variety matters.** The recipe library should actively grow. When suggesting meals, avoid clustering too many similar cuisines or repeated ingredients in the same planning window.
- **Betsy should feel capable.** When writing or selecting recipes for Betsy to cook, prioritize clarity, forgiveness, and confidence over complexity.
- **Ishan's rotation is a feature, not a bug** — his reliable meals are the backbone of the system. New additions should complement, not replace them.
- **Add new recipes on request only.** Only search for or suggest new recipes when Betsy explicitly asks — don't proactively push new additions.
