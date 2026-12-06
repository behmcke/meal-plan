# Paprika 4 — Impact on Remy

_Assessed 2026-12-05 against the live Paprika account (read-only API probes) and the code at commit `8854668`. Updated the same day with Betsy's decisions and the fixes that followed._

## Summary

Paprika 4 shipped on 2026-11-06. It added **cookbooks**, cook mode, advanced search, and a duplicate finder. Cookbook sharing is a Premium feature. ([announcement](https://www.paprikaapp.com/news/2026/11/06/paprika-4-is-now-available-for-all-users/), [App Store notes](https://apps.apple.com/us/app/paprika-recipe-manager-4/id1303222868))

- **No read functionality is lost.** The unofficial v1 sync API still works for recipes, categories, the pantry, and the meal calendar.
- **Two features were silently broken**, both by the move from the "Dinners" / "Vegetarian" categories to cookbooks. Both are now fixed (B1, B2).
- **Remy now follows the cookbook layout:** new recipes go into Test Kitchen, and the manifest's planning pool mirrors Sethi House Cooks (tried) and Test Kitchen (untried). Ratings are no longer tracked.

---

## How the household uses cookbooks

| Cookbook | UID | Holds | Remy |
|---|---|---|---|
| **Sethi House Cooks** | `01A24721-3D29-7000-8937-3CDEDCE8071C` | All vegetarian dinner recipes (21 today). Anything here has been tried and kept, rated or not. | Plans from it |
| **Test Kitchen** | `01A24795-906D-7000-A1AC-4D571C0782DF` | Every new recipe. Betsy moves keepers to Sethi House Cooks by hand. | Adds new recipes here; plans from it |
| **Just Desserts** | `01A24794-3DCB-7000-8804-FA0F75B48D2C` | Desserts (4) | Ignores unless asked |
| **My Cookbook** | `null` (no `cookbook_uid`) | Salads, snacks, breakfast, non-veg (9) | Ignores unless asked |
| _(fifth cookbook)_ | _unknown_ | `/status/` counts 5 cookbooks, but no recipe or category points to a fifth UID. Betsy doesn't recognize one. | — |

The **Salad, Snack, Non-veg and Breakfast** categories have `cookbook_uid: null`, which is My Cookbook's scope, and no recipe outside My Cookbook uses them. They already sit where Betsy wants them.

The categories inside Sethi House Cooks are Asian, Mexican, Indian, Italian, Mediterranean, American, Soup, Pasta, Casserole, Grill, Tofu, Beans, Dairy, Chorizo, and No Protein. Just Desserts has Cookie.

### Where the 11-28 recipes landed

| Recipe | Cookbook | Categories |
|---|---|---|
| Caramelised Onion Pasta with Crispy Tofu Fillets | Test Kitchen | none |
| Miso Broccoli Soup (was "Warming Miso Broccoli Soup") | Sethi House Cooks | Asian, Soup, Tofu |

Remy created both with no cookbook; they were filed by hand in the app afterwards. Being in Sethi House Cooks makes Miso Broccoli Soup tried.

---

## What changed in Paprika's data

| Change | Detail |
|---|---|
| Recipes have a `cookbook_uid` | Each recipe belongs to one cookbook, or none (`null` = My Cookbook). |
| Categories are scoped to a cookbook | Each category has a `cookbook_uid`. |
| New recipe fields | `metadata_version` (2), `prep_minutes` / `cook_minutes` / `total_minutes`, `servings_min` / `servings_max`, `photo_url`, `nutrition` |
| No cookbook-list endpoint | `/cookbooks/` and every variant tried return 404, on both v1 and v2. Cookbook **names can't be read through the API**, only their UIDs on recipes and categories. |
| Dinners / Vegetarian categories are gone | `45F7F971…` and `9E126924…` no longer appear in `/categories/`. |

---

## Still working (verified)

| Feature | Code path | Why it's unaffected |
|---|---|---|
| Grocery-list ingredient fetch | `mcp_server.get_recipe_ingredients`, `/generate-grocery-list` skill | Looks recipes up by UID. UIDs didn't change. |
| Trash / deletion sync | `sync_recipes.sync`, `manifest.apply_sync`, MCP `sync_recipes` | Reads `in_trash` by UID. |
| Pantry sync → Kroger filter | `sync_pantry.py`, MCP `add_to_kroger_cart` | `/pantry/` is unchanged. |
| Recipe creation (the write path itself) | `paprika.api_post_recipe` | API writes on 11-20 and 11-28 came after the Paprika 4 release and persisted. |
| Soft delete | `paprika.trash_recipe` | Re-pushes the full fetched dict, so the new fields are kept. |

---

## Breaking changes

### B1 — New recipes land unfiled · **Fixed**
`paprika.create_recipe` now sets `cookbook_uid` to Test Kitchen and sends no categories. The dead `CATEGORY_DINNERS` / `CATEGORY_VEGETARIAN` / `DINNER_MAIN_CATEGORIES` constants are gone, and the MCP `create_recipe` tool and `/suggest-recipe` skill no longer pass them.

**Not yet verified against the live server:** that a write carrying `cookbook_uid` lands in Test Kitchen. One create-then-trash smoke test would confirm it.

### B2 — Recipes added in the app always went to "Not for Planning" · **Fixed**
Sync now decides everything by cookbook (`sync_recipes.recipe_state`): a recipe in Sethi House Cooks or Test Kitchen (`paprika.PLANNING_COOKBOOKS`) is in the planning pool, and Sethi House Cooks means tried. Moving a recipe between cookbooks in the app moves or relabels its row on the next sync. The "Not for Planning" table is gone; recipes outside the planning cookbooks appear only in the UID table, so Claude can still find them when asked.

---

## Risks

| # | Risk | Status |
|---|---|---|
| R1 | **Cookbook names aren't exposed by the API** | Accepted. Cookbook UIDs are hardcoded in `paprika.py`. |
| R2 | **Reorganizing in the app silently breaks hardcoded UIDs** | Accepted. Cookbooks get renamed in the app, never deleted and recreated, so the UIDs stay valid. |
| R3 | **`create_recipe` left out the new Paprika 4 fields** | **Fixed.** It now sends `cookbook_uid`, `metadata_version`, `*_minutes` and `servings_min/max` (parsed from the text fields by `paprika.parse_minutes` / `parse_servings`), plus `photo_url` and `nutrition`. |
| R4 | **The duplicate finder can merge or trash recipes** | Accepted. Betsy doesn't use the duplicate finder. |
| R5 | **Manifest names drifted from Paprika names** | **Fixed.** Sync renames manifest and UID rows to match Paprika (`manifest.apply_renames`), and skips a rename that would collide with another recipe's name. The MCP `sync_recipes` view does the same. The first run renamed Panang Curry, Pad Thai, Miso Broccoli Soup and Mac 'n Cheese. |
| R6 | **Dangling category on Mexican Black Beans** | Accepted. Harmless. |
| R7 | **Long-term API stability** | Accepted. If the v1 API breaks, Remy is out of action until the codebase is revisited; the code carries no fallback for it. |
| R8 | **Stale documentation** | **Fixed.** `.claude/paprika-api.md` (new Cookbooks section), the suggest-recipe SKILL, `mcp_server.create_recipe`, `data/mobile-instructions.md`, `sync_recipes.add_unmanifested`, README and CLAUDE.md now describe the cookbook model. |

---

## Opportunities

### O1 — Cookbooks as the planning-pool signal · **Done** (see B2)

### O2 — New suggestions go into Test Kitchen · **Done** (see B1)

### O3 — Pre-fill Format, Cuisine and protein from categories · **Done**
For recipes that join the planning pool, sync fills the Format, Cuisine and Notes cells from their Sethi House Cooks categories (`manifest.describe_from_categories`):
- **Cuisine:** Asian, Mexican, Indian, Italian, Mediterranean, American
- **Format:** Soup, Pasta, Casserole, Grill
- **Protein:** Tofu, Beans, Dairy, Chorizo → "Protein: tofu" etc. in Notes; **No Protein** → "No protein — pair with a protein side"

Cells with no matching category stay `?` for Claude to fill in. The existing No Protein meals in the planning pool (Eggplant Parmesan, Pav Bhaji, Cheddar Broccoli Cauliflower Soup) now carry the same note, and CLAUDE.md and the mobile instructions tell Claude to add a protein side for them.

### O4 — Sync manifest names on rename · **Done** (see R5)

### O5 — Health warnings in sync · **Not pursued**

### Not relevant to Remy
- **Cookbook sharing (Premium):** the household uses one shared account.
- **Cook mode, advanced search, the social-media importer:** app UI features, outside Remy's scope.
