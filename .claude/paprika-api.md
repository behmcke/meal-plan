# Paprika API Reference

The unofficial Paprika v1 API supports both read and write access to the recipe library via HTTP Basic Auth.

## Endpoints

- **List all recipe UIDs:** `GET /recipes/`
- **Fetch a single recipe:** `GET /recipe/{uid}/`
- **List categories:** `GET /categories/`
- **Create or update a recipe:** `POST /recipe/{uid}/` — multipart/form-data with a `data` field containing gzipped JSON of the full recipe

Base URL: `https://www.paprikaapp.com/api/v1/sync`

## Auth

HTTP Basic Auth with credentials from the project `.env` file (`PAPRIKA_EMAIL`, `PAPRIKA_PASSWORD`).

## Python helpers

All live in `paprika.py` in the project root:

- `api_get(path, email, password)` — read any endpoint
- `create_recipe(name=..., ingredients=..., directions=..., categories=..., ...)` — creates a new recipe and returns its UID
- `trash_recipe(uid)` — soft-deletes by re-pushing with `in_trash=True`
- `api_post_recipe(recipe_dict, email, password)` — low-level push (used by the two above)

For dinner mains, pass `categories=DINNER_MAIN_CATEGORIES` (the "Dinners" and "Vegetarian" UIDs for this household's account).

## Important notes

- **Writes require the gzipped multipart format.** A plain JSON POST returns `200 {"result": true}` but silently does nothing — only gzipped JSON inside a multipart `data` field actually persists. Use `api_post_recipe` or `create_recipe`; don't hand-roll the request.
- **There is no working DELETE.** HTTP `DELETE` returns 405. Use `trash_recipe(uid)` to soft-delete; emptying the trash must be done manually in the Paprika app.
- **Use v1 only** — the v2 API returns "Unrecognized client".
- This API is unofficial and undocumented; it may change without notice.

## When to use

- **Adding a new recipe:** `create_recipe(...)` — called by `/suggest-recipe` after Betsy confirms a choice.
- **Re-syncing manifest:** run `uv run sync_recipes.py` to refresh `data/recipes.md` from Paprika (updates ratings, drops trashed recipes).
