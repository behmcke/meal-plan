# Plan: Hosted MCP Server for Mobile Meal Planning

## Context

Betsy currently uses Claude Code CLI on her Mac for all meal planning tasks. The goal is to replicate that workflow from the Claude iOS app by exposing the Paprika and Kroger integrations as a hosted MCP server that Claude.ai Projects can connect to — same way Apify already works.

## Approach

Build a single FastMCP Python server (`mcp_server.py`) that wraps the existing `paprika.py` and `kroger_cart.py` logic, then deploy it to Railway using **Streamable HTTP** transport, reachable at `https://<railway-url>/mcp`. Add it to Claude.ai as a custom connector with GitHub OAuth for auth.

The three blockers in `kroger_cart.py` (browser OAuth, stdin zip prompt, file-based token storage) are handled by:
1. Doing the Kroger OAuth flow once locally (already done), extracting the refresh token, and storing it as a Railway env var (`KROGER_REFRESH_TOKEN`) — used only as a cold-start **seed**
2. Hardcoding location ID as a Railway env var (`KROGER_LOCATION_ID`)
3. Persisting updated tokens to a Railway volume mounted at `/data`

**Refresh-token rotation (important):** Kroger rotates the refresh token on every use and invalidates the old one. So the server must read the *latest* refresh token from the `/data` volume first and only fall back to the `KROGER_REFRESH_TOKEN` env seed on a true cold start (empty volume), persisting the rotated token back **before** returning. If the server kept replaying the env-var seed it would authenticate exactly once and then lock itself out. This needs a dedicated headless auth function (`get_kroger_access_token`, see below) — the existing `get_access_token_and_location` can't be reused because it also runs the interactive zip-code picker. Logic verified by `token_rotation_proto.py`.

### Auth: GitHub OAuth via FastMCP's `GitHubProvider`, restricted to one account

FastMCP's `GitHubProvider` wraps a GitHub OAuth App as an `OAuthProxy`, handling the OAuth 2.1 + PKCE flow Claude.ai's connector UI requires. The OAuth App itself isn't restricted to a specific account, so the server checks the authenticated GitHub login inside each tool and rejects anyone but Betsy's account.

`GitHubProvider` stores the GitHub user record in the token claims, so `get_access_token().claims.get("login")` returns the authenticated username inside any tool — verified against the FastMCP GitHub integration docs (`gofastmcp.com/integrations/github`). No extra call to the GitHub `/user` API is needed.

## Files to Create

### `mcp_server.py` (new)

```python
import os
from fastmcp import FastMCP
from fastmcp.server.auth.providers.github import GitHubProvider
from fastmcp.server.dependencies import get_access_token

ALLOWED_GITHUB_LOGIN = os.environ["ALLOWED_GITHUB_LOGIN"]

auth_provider = GitHubProvider(
    client_id=os.environ["GITHUB_CLIENT_ID"],
    client_secret=os.environ["GITHUB_CLIENT_SECRET"],
    base_url=os.environ["MCP_BASE_URL"],  # e.g. https://<railway-url>
    # default redirect_path is /auth/callback — must match the GitHub OAuth App's callback URL
    allowed_client_redirect_uris=[
        "https://claude.ai/api/mcp/auth_callback",
    ],
)

mcp = FastMCP(name="meal-plan", auth=auth_provider)


def _require_authorized_user() -> None:
    token = get_access_token()
    login = token.claims.get("login")
    if login != ALLOWED_GITHUB_LOGIN:
        raise PermissionError(f"GitHub account '{login}' is not authorized for this server")


@mcp.tool
def list_recipes() -> str:
    _require_authorized_user()
    ...


@mcp.tool
def create_recipe(name, ingredients, directions, servings, notes, source_url,
                   prep_time, cook_time, total_time) -> str:
    _require_authorized_user()
    # Must categorize as a dinner main, or it won't appear in the planning pool.
    return paprika.create_recipe(
        name=name, ingredients=ingredients, directions=directions,
        servings=servings, notes=notes, source_url=source_url,
        prep_time=prep_time, cook_time=cook_time, total_time=total_time,
        categories=paprika.DINNER_MAIN_CATEGORIES,
    )
    # ...then append the curated row to data/recipes.md and commit+push to GitHub
    # (see "Recipe Manifest Source of Truth")


@mcp.tool
def add_to_kroger_cart(recipe_names: list[str]) -> dict:
    _require_authorized_user()
    # Headless auth: volume-first refresh token, env seed only on cold start.
    access_token, location_id = kroger_cart.get_kroger_access_token(client_id, client_secret)
    # ...resolve UIDs -> fetch ingredients -> consolidate, then:
    return kroger_cart.process_items(items, location_id, access_token)  # returns a summary dict


@mcp.tool
def sync_recipes() -> str:
    _require_authorized_user()
    ...


if __name__ == "__main__":
    mcp.run(transport="http", host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
```

Tool behavior:
- **`list_recipes()`** → reads `data/recipes.md`, returns full content. Claude uses this for all planning conversations.
- **`create_recipe(...)`** → calls `paprika.create_recipe()` **with `categories=paprika.DINNER_MAIN_CATEGORIES`** so the recipe lands in the Dinner/Mains pool (without it, `categories` defaults to `[]` and the recipe is invisible to planning). Returns UID. Appends the curated manifest row (format/cuisine/notes from the `/suggest-recipe` flow) to `data/recipes.md` and **commits it back to GitHub** — see "Recipe Manifest Source of Truth".
- **`add_to_kroger_cart(recipe_names: list[str])`** → full pipeline: look up UIDs in `data/recipes.md`, fetch ingredients from Paprika, **refresh the pantry from the live Paprika API into the configured pantry path** (run `sync_pantry.py`'s logic — `process_items` reads `data/pantry.json` off disk via `load_pantry()`, it does *not* query Paprika, and that file is gitignored so it's absent on a fresh deploy; without this step the pantry filter silently no-ops and already-stocked items get ordered), load `data/preferred_items.json`, get a Kroger access token via `kroger_cart.get_kroger_access_token()` (volume-first refresh, see auth section), then call `kroger_cart.process_items()`. **`process_items` must be refactored to return** a summary dict `{added, buy_in_store, not_found}` — today it only prints to stdout and returns `None`, which is invisible over MCP.
- **`sync_recipes()`** → runs the `sync_recipes.py` logic against the live Paprika API to refresh ratings/trash. This is a pure projection of Paprika and is **not persisted from the server** (the Mac's `uv run sync_recipes.py` regenerates it losslessly) — return the refreshed view for the session, but don't commit it. See "Recipe Manifest Source of Truth".

### `railway.toml` (new)
```toml
[build]
builder = "nixpacks"

[deploy]
startCommand = "uv run python mcp_server.py"

# Don't redeploy when create_recipe commits a manifest-only change back to the repo.
[deploy.watchPatterns]
ignore = ["data/recipes.md"]
```

## Files to Modify

### `pyproject.toml`
Add `fastmcp>=2.0` to dependencies (includes the auth providers and runtime; replaces the bare `mcp` SDK dependency).

### `kroger_cart.py`
Four changes (the rest — `search_product`, `add_to_cart`, `load_preferred_items`, `brand_rank`, `resolve_item` — are imported as-is):

1. **Make `TOKENS_PATH` env-configurable** via `KROGER_TOKENS_PATH` (default `~/.kroger_tokens.json`) so the server can use the `/data` volume.
2. **Make `PANTRY_PATH` env-configurable** via `KROGER_PANTRY_PATH` (default `data/pantry.json`) so the server can write the freshly-synced pantry to a writable location and `load_pantry()` reads it back.
3. **Add `get_kroger_access_token(client_id, client_secret) -> (access_token, location_id)`** — the headless auth function. Reads the refresh token from `KROGER_TOKENS_PATH` (volume) first, falls back to the `KROGER_REFRESH_TOKEN` env seed only when the volume is empty, refreshes via the existing `refresh_access_token()`, persists the rotated refresh token back **before** returning, and takes `location_id` from `KROGER_LOCATION_ID` (no interactive picker). Reference implementation + tests: `token_rotation_proto.py`.
4. **Refactor `process_items()` to return** `{added: [...], buy_in_store: [...], not_found: [...]}` in addition to (or instead of) its current prints, so the MCP tool can surface the result. Today it returns `None`.

## Recipe Manifest Source of Truth

`data/recipes.md` holds curated metadata that exists only here, not in Paprika — the Format, Cuisine, Cook Time, and Notes columns (used for variety checks), the "Not for Planning" reasons, and the "Last suggested format" tracker. Git is its source of truth. To keep mobile and the Mac from diverging, writes are scoped by operation:

- **`list_recipes`, `add_to_kroger_cart`** — read-only against `recipes.md`. No divergence.
- **`sync_recipes`** — pure projection of Paprika ratings/trash; **not persisted from the server**. Re-running `uv run sync_recipes.py` on the Mac regenerates it losslessly, so the server version stays ephemeral (or this tool stays Mac-only).
- **`create_recipe`** — the only write carrying irreplaceable curated data (format/cuisine/notes, already determined by the `/suggest-recipe` flow). It creates the recipe in Paprika **and commits the new manifest row back to GitHub**, so the Mac picks it up on the next `git pull`. Creation is rare and effectively single-writer, so conflict risk is minimal.

The git push needs three things to be safe and non-disruptive:
1. **Credential** — a fine-grained GitHub PAT scoped to `behmcke/meal-plan` with `contents: write`, stored as the `GITHUB_PAT` Railway secret. Git author set to a bot identity.
2. **Fetch before push** — the server's checkout is from its last deploy and may be stale, so `create_recipe` runs `git fetch && git rebase origin/main` before committing its one-line change to `recipes.md` and pushing. Since it only ever touches that file and writes are serialized, rebase resolves cleanly.
3. **Break the redeploy loop** — exclude `data/recipes.md` from Railway's `watchPatterns` so manifest-only commits don't trigger a rebuild.

## GitHub OAuth App Setup

1. Create a new OAuth App at github.com/settings/developers (under Betsy's GitHub account)
2. Homepage URL: `https://<railway-url>`
3. Authorization callback URL: `https://<railway-url>/auth/callback` (must match `GitHubProvider`'s default `redirect_path`)
4. Note the generated Client ID and generate a Client Secret

## Railway Setup Steps

1. Connect Railway to `behmcke/meal-plan` on GitHub (private is fine — Railway connects via GitHub OAuth)
2. Set env vars:
   - `PAPRIKA_EMAIL`, `PAPRIKA_PASSWORD`
   - `KROGER_CLIENT_ID`, `KROGER_CLIENT_SECRET`
   - `KROGER_REFRESH_TOKEN` — extract from `~/.kroger_tokens.json` on local Mac
   - `KROGER_LOCATION_ID` — extract from `~/.kroger_tokens.json` on local Mac
   - `KROGER_TOKENS_PATH=/data/kroger_tokens.json`
   - `KROGER_PANTRY_PATH=/data/pantry.json`
   - `ANTHROPIC_API_KEY`
   - `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` — from the GitHub OAuth App above
   - `ALLOWED_GITHUB_LOGIN` — Betsy's GitHub username
   - `GITHUB_PAT` — fine-grained PAT scoped to `behmcke/meal-plan` with `contents: write` (for `create_recipe`'s manifest write-back)
   - `MCP_BASE_URL` — `https://<railway-url>` (known only after first deploy; set once the URL exists, then redeploy)
3. Add a Railway volume mounted at `/data` (for persisting `kroger_tokens.json`)
4. Deploy — note the generated `.railway.app` URL, then set `MCP_BASE_URL` and redeploy

## Claude.ai Connector Setup

Custom connectors are added at the account level, then enabled per conversation/Project.

1. On claude.ai: **Settings → Connectors → Add custom connector**
2. Paste the remote MCP server URL: `https://<railway-url>/mcp`
3. Claude.ai redirects to GitHub for login/consent — log in with Betsy's GitHub account
4. Open (or create) the household meal-planning Project; in a conversation, use **"+" → Connectors** and toggle the new connector on
5. Add the household context to the Project's system prompt: contents of `CLAUDE.md` + `.claude/household-preferences.md`
6. (The Apify MCP can also be enabled alongside this one)

## Verification

1. In Claude.ai (browser or iOS app), with the connector enabled: ask "what recipes do we have?" → should return the recipe library
2. Ask "add black bean soup to Kroger cart" → tool call should complete and cart should appear on kroger.com
3. Ask to suggest a new recipe → web search → `create_recipe` tool call → recipe appears in Paprika app, and a manifest-row commit lands on `behmcke/meal-plan` (confirm `git pull` on the Mac brings in the new row, and Railway did **not** redeploy)
4. Log in with a different GitHub account and confirm tool calls raise the "not authorized" error
5. Check Railway logs for any auth or import errors after the first few tool calls
