# Paprika API Reference

The unofficial Paprika v1 API supports both read and write access to the recipe library via HTTP Basic Auth.

## Endpoints

- **List all recipe UIDs:** `GET /recipes/`
- **Fetch a single recipe:** `GET /recipe/{uid}/`
- **List categories:** `GET /categories/` — each category has a `cookbook_uid` (Paprika 4)
- **Create or update a recipe:** `POST /recipe/{uid}/` — multipart/form-data with a `data` field containing gzipped JSON of the full recipe

Base URL: `https://www.paprikaapp.com/api/v1/sync`

## Auth

HTTP Basic Auth with credentials from the project `.env` file (`PAPRIKA_EMAIL`, `PAPRIKA_PASSWORD`).

## Python helpers

All live in `paprika.py` in the project root:

- `api_get(path, email, password)` — read any endpoint
- `create_recipe(name=..., ingredients=..., directions=..., ...)` — creates a new recipe in the Test Kitchen cookbook and returns its UID
- `trash_recipe(uid)` — soft-deletes by re-pushing with `in_trash=True`
- `api_post_recipe(recipe_dict, email, password)` — low-level push (used by the two above)

## Cookbooks (Paprika 4)

Each recipe belongs to one cookbook via its `cookbook_uid`. The UIDs are constants in `paprika.py`:

| Cookbook | Constant | Holds |
|---|---|---|
| Sethi House Cooks | `COOKBOOK_SETHI_HOUSE_COOKS` | All tried vegetarian dinner recipes |
| Test Kitchen | `COOKBOOK_TEST_KITCHEN` | New recipes to try. `create_recipe` files here; Betsy moves keepers to Sethi House Cooks by hand |
| Just Desserts | `COOKBOOK_JUST_DESSERTS` | Desserts |
| My Cookbook | `cookbook_uid: null` | Everything else: salads, snacks, breakfast, non-veg |

Remy plans only from Sethi House Cooks and Test Kitchen (`PLANNING_COOKBOOKS`). My Cookbook and Just Desserts are ignored unless Betsy asks for something in them. The Salad, Snack, Non-veg and Breakfast categories belong to My Cookbook.

The API has no endpoint that lists cookbooks, so their names can't be read: the UIDs were taken from recipes' `cookbook_uid`. Renaming a cookbook in the app keeps its UID; deleting and recreating one changes it, and the constants then need updating.

## Important notes

- **Writes require the gzipped multipart format.** A plain JSON POST returns `200 {"result": true}` but silently does nothing — only gzipped JSON inside a multipart `data` field actually persists. Use `api_post_recipe` or `create_recipe`; don't hand-roll the request.
- **There is no working DELETE.** HTTP `DELETE` returns 405. Use `trash_recipe(uid)` to soft-delete; emptying the trash must be done manually in the Paprika app.
- **Use v1 only** — the v2 API returns "Unrecognized client".
- **Send the full Paprika 4 recipe shape.** `create_recipe` fills `cookbook_uid`, `metadata_version`, `prep_minutes` / `cook_minutes` / `total_minutes` and `servings_min` / `servings_max` (parsed from the text fields), plus `photo_url` and `nutrition`, matching what the app writes.
- This API is unofficial and undocumented; it may change without notice.

## When to use

- **Adding a new recipe:** `create_recipe(...)` — called by `/suggest-recipe` after Betsy confirms a choice.
- **Re-syncing manifest:** run `uv run sync_recipes.py` to refresh `data/recipes.md` from Paprika (tried/untried from cookbook, cookbook moves, renames, trashed recipes, recipes created in the app).
