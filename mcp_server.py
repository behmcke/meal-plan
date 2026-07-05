#!/usr/bin/env python3
"""Hosted MCP server for Remy meal planning — wraps Paprika and Kroger for mobile use."""

from __future__ import annotations

import base64
import os
import re

import requests
from fastmcp import FastMCP
from fastmcp.server.auth.providers.github import GitHubProvider
from fastmcp.server.dependencies import get_access_token

import manifest
import paprika
from kroger_cart import (
    get_kroger_access_token,
    load_env_credentials,
    load_preferred_items,
    process_items,
)
from sync_pantry import sync_pantry

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

ALLOWED_GITHUB_LOGINS = {
    login.strip() for login in os.environ["ALLOWED_GITHUB_LOGINS"].split(",") if login.strip()
}
GITHUB_PAT = os.environ["GITHUB_PAT"]
GITHUB_REPO = "behmcke/meal-plan"
RECIPES_PATH = "data/recipes.md"
INSTRUCTIONS_PATH = "data/mobile-instructions.md"

# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

auth_provider = GitHubProvider(
    client_id=os.environ["GITHUB_CLIENT_ID"],
    client_secret=os.environ["GITHUB_CLIENT_SECRET"],
    base_url=os.environ["MCP_BASE_URL"],
    # default redirect_path is /auth/callback — must match the GitHub OAuth App callback URL
    allowed_client_redirect_uris=["https://claude.ai/api/mcp/auth_callback"],
)

mcp = FastMCP(name="meal-plan", auth=auth_provider)


def _require_authorized_user() -> None:
    token = get_access_token()
    login = token.claims.get("login") if token else None
    if login not in ALLOWED_GITHUB_LOGINS:
        raise PermissionError(f"GitHub account '{login}' is not authorized for this server")


# ---------------------------------------------------------------------------
# GitHub Contents API helpers
# ---------------------------------------------------------------------------

def _gh_headers() -> dict:
    return {
        "Authorization": f"Bearer {GITHUB_PAT}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _gh_raise_for_status(resp: requests.Response) -> None:
    if resp.status_code == 401:
        raise RuntimeError(
            "GitHub API returned 401 — the GITHUB_PAT is expired or invalid. "
            "Fine-grained PATs expire (max 1 year): regenerate one at "
            "https://github.com/settings/tokens and update GITHUB_PAT on Railway."
        )
    resp.raise_for_status()


def _github_get_file(path: str) -> tuple[str, str]:
    """Return (decoded_content, sha) for a file in the repo."""
    resp = requests.get(
        f"https://api.github.com/repos/{GITHUB_REPO}/contents/{path}",
        headers=_gh_headers(),
        timeout=60,
    )
    _gh_raise_for_status(resp)
    data = resp.json()
    content = base64.b64decode(data["content"]).decode()
    return content, data["sha"]


def _github_put_file(path: str, content: str, sha: str, message: str) -> None:
    """Create or update a file in the repo."""
    encoded = base64.b64encode(content.encode()).decode()
    resp = requests.put(
        f"https://api.github.com/repos/{GITHUB_REPO}/contents/{path}",
        headers=_gh_headers(),
        json={
            "message": message,
            "content": encoded,
            "sha": sha,
            "committer": {
                "name": "Remy MCP Server",
                "email": "remy-bot@users.noreply.github.com",
            },
        },
        timeout=60,
    )
    _gh_raise_for_status(resp)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@mcp.tool
def get_instructions() -> str:
    """Return the meal-planning workflow procedures plus the current preferred-item keys.

    Call this at the start of every meal-planning conversation, before any other tool —
    the returned procedures govern how the other tools are used.
    """
    _require_authorized_user()
    instructions, _ = _github_get_file(INSTRUCTIONS_PATH)
    keys = "\n".join(f"- {key}" for key in sorted(load_preferred_items()))
    return (
        f"{instructions}\n\n"
        "## Current preferred-item keys\n\n"
        "When a grocery ingredient matches one of these, pass the exact key to "
        "add_to_kroger_cart (exact lowercase match — see the grocery procedure):\n\n"
        f"{keys}\n"
    )


@mcp.tool
def list_recipes() -> str:
    """Return current recipes.md, fetched live from GitHub (not the stale deploy checkout)."""
    _require_authorized_user()
    content, _ = _github_get_file(RECIPES_PATH)
    return content


@mcp.tool
def get_recipe_ingredients(recipe_names: list[str]) -> dict:
    """Return raw per-recipe ingredient lists from Paprika for the given recipe names.

    The model consolidates, deduplicates, and maps names to preferred_items.json keys
    before calling add_to_kroger_cart — that judgment stays in the model, not here.
    """
    _require_authorized_user()
    content, _ = _github_get_file(RECIPES_PATH)
    uid_map = manifest.parse_uid_table(content)
    email, password = paprika.load_credentials()
    result = {}
    for name in recipe_names:
        uid = uid_map.get(name)
        if not uid:
            result[name] = {"error": f"UID not found in recipes.md for '{name}'"}
            continue
        recipe = paprika.api_get(f"/recipe/{uid}/", email, password)
        result[name] = {"uid": uid, "ingredients": recipe.get("ingredients", "")}
    return result


@mcp.tool
def create_recipe(
    name: str,
    ingredients: str,
    directions: str,
    servings: str,
    notes: str,
    source_url: str,
    prep_time: str,
    cook_time: str,
    total_time: str,
    manifest_row: str,
    format: str,
) -> str:
    """Add a recipe to Paprika and append its manifest row to recipes.md on GitHub.

    directions must NOT be manually numbered — Paprika auto-numbers steps, and
    double-numbering crashes the app.

    manifest_row must be a complete Dinner/Mains table row (built by the model during
    the suggest-recipe flow, including Format/Cuisine/Cook Time/Notes columns).
    format is the single-word format from that row (soup, baked, curry, ...) — it
    updates the "Last suggested format" tracker at the top of recipes.md.

    Returns the new recipe UID.
    """
    _require_authorized_user()
    uid = paprika.create_recipe(
        name=name,
        ingredients=ingredients,
        directions=directions,
        servings=servings,
        notes=notes,
        source_url=source_url,
        prep_time=prep_time,
        cook_time=cook_time,
        total_time=total_time,
        categories=paprika.DINNER_MAIN_CATEGORIES,
    )
    # Append manifest row to recipes.md, retry once on 409 (sha moved).
    try:
        for attempt in range(2):
            content, sha = _github_get_file(RECIPES_PATH)
            # Insert manifest row at the end of the Dinner/Mains table.
            insert_marker = "\n## Not for Planning"
            if insert_marker not in content:
                raise RuntimeError("Could not find '## Not for Planning' section in recipes.md")
            idx = content.index(insert_marker)
            new_content = content[:idx].rstrip("\n") + "\n" + manifest_row + "\n" + content[idx:]
            # Append UID row to the UID table at the bottom.
            new_content = new_content.rstrip("\n") + "\n" + f"| {name} | {uid} |\n"
            # Update the format tracker the suggest-recipe flow uses to avoid repeats.
            new_content = re.sub(
                r"\*\*Last suggested format: [^*]+\*\*",
                f"**Last suggested format: {format}**",
                new_content,
            )
            new_content = manifest.refresh_untried_header(new_content)
            try:
                _github_put_file(RECIPES_PATH, new_content, sha, f"Add recipe: {name} [{uid}]")
                break
            except requests.HTTPError as e:
                if e.response is not None and e.response.status_code == 409 and attempt == 0:
                    continue  # sha moved between GET and PUT; retry with fresh GET
                raise
    except Exception as e:
        raise RuntimeError(
            f"Recipe '{name}' ({uid}) WAS created in Paprika, but updating recipes.md "
            f"on GitHub failed: {e}. Do not create the recipe again — add its rows to "
            f"recipes.md manually instead. Dinner/Mains row: {manifest_row} — "
            f"UID table row: | {name} | {uid} |"
        ) from e
    return uid


@mcp.tool
def add_to_kroger_cart(items: list[str]) -> dict:
    """Add a consolidated, preferred-key-mapped ingredient list to the Kroger cart.

    items must be the model's already-consolidated list (mirrors kroger_cart.py argv).
    The pantry is synced from Paprika before each run so already-stocked items are
    correctly filtered out even on a fresh Railway deploy.

    Returns {"added": [...], "buy_in_store": [...], "not_found": [...],
    "skipped_pantry": [...]} — skipped_pantry is what the pantry filter left out,
    so the user can catch a stale pantry entry.
    """
    _require_authorized_user()
    # Refresh the pantry from live Paprika first: process_items reads the pantry
    # file off disk, and on a fresh deploy that file is absent (gitignored) — the
    # filter would silently no-op and already-stocked items would get ordered.
    sync_pantry()
    client_id, client_secret = load_env_credentials()
    access_token, location_id = get_kroger_access_token(client_id, client_secret)
    return process_items(items, location_id, access_token)


@mcp.tool
def sync_recipes() -> str:
    """Return a fresh view of recipes.md with current Paprika ratings (ephemeral — not persisted).

    Fetches recipes.md live from GitHub, pulls current ratings/trash status from Paprika,
    applies the same transformations as sync_recipes.py, and returns the updated content.
    Nothing is written back — run `uv run sync_recipes.py` on the Mac to persist changes.
    """
    _require_authorized_user()
    content, _ = _github_get_file(RECIPES_PATH)
    uid_map = manifest.parse_uid_table(content)
    email, password = paprika.load_credentials()

    paprika_data: dict[str, dict] = {}
    deleted: list[str] = []
    for name, uid in uid_map.items():
        try:
            r = paprika.api_get(f"/recipe/{uid}/", email, password)
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 404:
                deleted.append(name)  # trash emptied in Paprika — prune the rows
            continue
        except Exception:
            continue  # leave row unchanged if fetch fails
        if not r:
            # Paprika returns 200 with an empty result for some deleted recipes.
            deleted.append(name)
            continue
        paprika_data[name] = {
            "rating": r.get("rating", 0),
            "in_trash": r.get("in_trash", False),
        }

    new_content, _ = manifest.apply_sync(content, paprika_data, deleted)
    new_content = manifest.refresh_untried_header(new_content)
    new_content = manifest.update_last_synced(
        new_content, " (ephemeral — run sync_recipes.py on Mac to persist)"
    )
    return new_content


if __name__ == "__main__":
    mcp.run(transport="http", host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
