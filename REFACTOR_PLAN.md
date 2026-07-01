# Plan: Hosted MCP Server for Mobile Meal Planning

## Context

Betsy currently uses Claude Code CLI on her Mac for all meal planning tasks. The goal is to replicate that workflow from the Claude iOS app by exposing the Paprika and Kroger integrations as a hosted MCP server that Claude.ai Projects can connect to — same way Apify already works.

## Approach

Build a single FastMCP Python server (`mcp_server.py`) that wraps the existing `paprika.py` and `kroger_cart.py` logic, then deploy it to Railway using **Streamable HTTP** transport, reachable at `https://<railway-url>/mcp`. Add it to Claude.ai as a custom connector with GitHub OAuth for auth.

The three blockers in `kroger_cart.py` (browser OAuth, stdin zip prompt, file-based token storage) are handled by:
1. Doing the Kroger OAuth flow once locally **in a session dedicated to the server**, extracting the refresh token, and storing it as a Railway env var (`KROGER_REFRESH_TOKEN`) — used only as a cold-start **seed**
2. Hardcoding location ID as a Railway env var (`KROGER_LOCATION_ID`)
3. Persisting updated tokens to a Railway volume mounted at `/data`

**Refresh-token rotation (important):** Kroger rotates the refresh token on every use and invalidates the old one. So the server must read the *latest* refresh token from the `/data` volume first and only fall back to the `KROGER_REFRESH_TOKEN` env seed on a true cold start (empty volume), persisting the rotated token back **before** returning. If the server kept replaying the env-var seed it would authenticate exactly once and then lock itself out. This needs a dedicated headless auth function (`get_kroger_access_token`, see below) — the existing `get_access_token_and_location` can't be reused because it also runs the interactive zip-code picker. Logic verified by `token_rotation_proto.py`.

**One refresh-token chain per authorization — don't share with the Mac.** A refresh token is single-use and tied to one authorization. The moment the server refreshes, Kroger invalidates the token that was extracted as the seed — so if that seed came from the Mac's `~/.kroger_tokens.json`, the Mac's local `kroger_cart.py` is now locked out (and vice versa). Two clients cannot run off one chain. Therefore: **run a separate, dedicated OAuth authorization for the server** and seed `KROGER_REFRESH_TOKEN` from that, leaving the Mac's own chain intact. (Alternatively, accept that Kroger ordering becomes mobile-only and the Mac stops using `kroger_cart.py` — but a dedicated authorization is cheaper and keeps both working.)

**Re-seeding after volume loss.** Because the env seed is consumed on first use, it is *not* a durable fallback — once the volume holds a rotated token, the env seed is dead. If the Railway volume is ever wiped, recovery means **re-running the local browser OAuth** to mint a fresh authorization and updating `KROGER_REFRESH_TOKEN`, not just redeploying. Document this in the runbook.

**Concurrency caveat.** The rotating chain tolerates only one refresh in flight: two overlapping `add_to_kroger_cart` calls would both read the same refresh token and the first to refresh invalidates the other, failing the second call. This is single-user (just Betsy) so it's unlikely, but if it surfaces, guard `get_kroger_access_token` with a process-level lock (or just let the rare second call retry). Don't run multiple server replicas against one volume — they'd fight over the chain.

### Auth: GitHub OAuth via FastMCP's `GitHubProvider`, restricted to one account

FastMCP's `GitHubProvider` wraps a GitHub OAuth App as an `OAuthProxy`, handling the OAuth 2.1 + PKCE flow Claude.ai's connector UI requires. The OAuth App itself isn't restricted to a specific account, so the server checks the authenticated GitHub login inside each tool and rejects anyone but Betsy's account.

`GitHubProvider` stores the GitHub user record in the token claims, so `get_access_token().claims.get("login")` returns the authenticated username inside any tool — per the FastMCP GitHub integration docs (`gofastmcp.com/integrations/github`). No extra call to the GitHub `/user` API is needed.

**Verify the `login` claim before building on it (spike first).** The entire access model hinges on `claims["login"]` being populated on the token the `OAuthProxy` issues to the client. Confirm this with a one-tool throwaway server (return `get_access_token().claims`) before wiring up the real tools; if `login` isn't present, fall back to a single authenticated `GET /user` call cached per token.

**Centralize the check — don't rely on per-tool discipline.** As written, every tool must remember to call `_require_authorized_user()`; one omission silently exposes a tool with no gate. Prefer enforcing the allowlist once — as FastMCP auth middleware or a shared dependency that runs before every tool — so authorization isn't a per-tool-author responsibility. The `_require_authorized_user()` helper below is the fallback if middleware isn't practical.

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


# NB: every tool param needs a type annotation — FastMCP builds the MCP input
# schema from them; unannotated params break schema generation.

@mcp.tool
def create_recipe(name: str, ingredients: str, directions: str, servings: str,
                  notes: str, source_url: str, prep_time: str, cook_time: str,
                  total_time: str, manifest_row: str) -> str:
    _require_authorized_user()
    # Must categorize as a dinner main, or it won't appear in the planning pool.
    uid = paprika.create_recipe(
        name=name, ingredients=ingredients, directions=directions,
        servings=servings, notes=notes, source_url=source_url,
        prep_time=prep_time, cook_time=cook_time, total_time=total_time,
        categories=paprika.DINNER_MAIN_CATEGORIES,
    )
    # THEN (not before — the write-back must run after we have the uid) append the
    # curated row to data/recipes.md and write it back to GitHub via the Contents
    # API (read current file+sha, append row, PUT). No git binary or local checkout
    # involved. The model supplies the curated manifest_row (format/cuisine/notes),
    # since that judgment is part of the suggest-recipe flow. See "Recipe Manifest".
    github_append_manifest_row(uid, manifest_row)
    return uid


@mcp.tool
def get_recipe_ingredients(recipe_names: list[str]) -> dict:
    """Raw per-recipe ingredient lists from Paprika. The MODEL consolidates and
    name-maps these (see Connector Setup) — that logic is not reimplemented here."""
    _require_authorized_user()
    ...


@mcp.tool
def add_to_kroger_cart(items: list[str]) -> dict:
    """`items` is the already-consolidated, preferred-key-mapped ingredient list
    the model produced — mirrors kroger_cart.py's argv. Thin wrapper, no
    consolidation in Python."""
    _require_authorized_user()
    sync_pantry_to_disk()  # refresh KROGER_PANTRY_PATH from live Paprika first
    # Headless auth: volume-first refresh token, env seed only on cold start.
    access_token, location_id = kroger_cart.get_kroger_access_token(
        *kroger_cart.load_env_credentials())
    return kroger_cart.process_items(items, location_id, access_token)  # summary dict


@mcp.tool
def sync_recipes() -> str:
    _require_authorized_user()
    ...


if __name__ == "__main__":
    mcp.run(transport="http", host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
```

**Tool-boundary principle (important):** the consolidation, dedup, and preferred-key name-mapping that `generate-grocery-list/SKILL.md` performs today are **model reasoning, not Python** — `kroger_cart.py` already expects a finished, name-mapped flat list as argv. Don't reimplement that in the server (it's substantial, fuzzy, and would lose the model's semantic name→`preferred_items.json` key mapping, e.g. "lime"→"limes", regressing preferred-UPC hits). Keep that work in the model on mobile and keep the tools thin. Tools expose *data access and side effects*; the model does the planning judgment. This is why the cart tool takes a finished `items` list, not `recipe_names`. (See "Skill Procedures" under Connector Setup — those procedures must reach mobile via the Project prompt.)

Tool behavior:
- **`list_recipes()`** → fetches `data/recipes.md` **live from GitHub** (Contents API `GET /repos/behmcke/meal-plan/contents/data/recipes.md`, decode the base64 body), returns full content. Claude uses this for all planning conversations. **Do not read the local checkout** — see "Recipe Manifest Source of Truth" for why the on-disk copy goes stale.
- **`get_recipe_ingredients(recipe_names: list[str])`** → looks up each UID in the live `recipes.md` and returns the raw per-recipe ingredient lists from Paprika. The **model** then consolidates/dedups and maps names to `preferred_items.json` keys (the skill's Steps 3–4), exactly as on the Mac. This replaces the skill's "fetch ingredients" step with a callable tool; the judgment stays in the model.
- **`create_recipe(...)`** → calls `paprika.create_recipe()` **with `categories=paprika.DINNER_MAIN_CATEGORIES`** so the recipe lands in the Dinner/Mains pool (without it, `categories` defaults to `[]` and the recipe is invisible to planning). Captures the returned UID, **then** appends the curated manifest row (`manifest_row`, built by the model during the `/suggest-recipe` flow — format/cuisine/notes) to `data/recipes.md` and **writes it back to GitHub via the Contents API**. Order matters: the write-back runs *after* the UID exists. Returns UID. See "Recipe Manifest Source of Truth".
- **`add_to_kroger_cart(items: list[str])`** → thin wrapper. `items` is the model's already-consolidated, preferred-key-mapped list (mirrors `kroger_cart.py` argv). It **refreshes the pantry from the live Paprika API into the configured pantry path first** (`process_items` reads the pantry file off disk via `load_pantry()`, it does *not* query Paprika, and that file is gitignored so it's absent on a fresh deploy; without this step the pantry filter silently no-ops and already-stocked items get ordered — **and both writer and reader must point at the same path, see Files to Modify**), then gets a Kroger access token via `kroger_cart.get_kroger_access_token()` (volume-first refresh, see auth section) and calls `kroger_cart.process_items()`. **`process_items` must be refactored to return** a summary dict `{added, buy_in_store, not_found}` — today it only prints to stdout and returns `None`, which is invisible over MCP. (`preferred_items.json` is committed to the repo, so `load_preferred_items()` reads it from the deploy checkout; a UPC edit on the Mac triggers a normal redeploy and is picked up.)
- **`sync_recipes()`** → runs the `sync_recipes.py` logic against the live Paprika API to refresh ratings/trash. This is a pure projection of Paprika and is **not persisted from the server** (the Mac's `uv run sync_recipes.py` regenerates it losslessly) — return the refreshed view for the session, but don't commit it. See "Recipe Manifest Source of Truth".

### `railway.toml` (new)
```toml
[build]
builder = "nixpacks"

[deploy]
startCommand = "uv run python mcp_server.py"

# Don't redeploy when create_recipe writes a manifest-only change back to the repo
# via the Contents API (it still lands as a commit Railway would otherwise watch).
# Safe because the server reads recipes.md live from GitHub, not from this checkout —
# so skipping the redeploy doesn't leave it serving stale data.
[deploy.watchPatterns]
ignore = ["data/recipes.md"]
```

## Files to Modify

### `pyproject.toml`
Add `fastmcp` to dependencies (it bundles the runtime and the auth providers). **Pin to a version that actually ships `fastmcp.server.auth.providers.github.GitHubProvider`** — that and `OAuthProxy` landed well into the 2.x line, so a bare `fastmcp>=2.0` can resolve to a build missing the import on line 39. Check the installed version exposes `GitHubProvider` and pin its minimum (e.g. `fastmcp>=2.11`, adjust to whatever is current). There is no existing `mcp` dependency to replace — current deps are just `anthropic`, `python-dotenv`, `requests`.

### `kroger_cart.py`
Four changes (the rest — `search_product`, `add_to_cart`, `load_preferred_items`, `brand_rank`, `resolve_item` — are imported as-is):

1. **Make `TOKENS_PATH` env-configurable** via `KROGER_TOKENS_PATH` (default `~/.kroger_tokens.json`) so the server can use the `/data` volume.
2. **Make `PANTRY_PATH` env-configurable** via `KROGER_PANTRY_PATH` (default `data/pantry.json`) so the server can write the freshly-synced pantry to a writable location and `load_pantry()` reads it back. **`sync_pantry.py` has its own duplicate hardcoded `PANTRY_PATH` constant** (`sync_pantry.py:17`) — it must read the same `KROGER_PANTRY_PATH` env var (import the constant from `kroger_cart`, or have both resolve the env var), or the writer and reader point at different files, the pantry filter silently no-ops, and already-stocked items get ordered — the exact failure the live-pantry-sync step is meant to prevent.
3. **Add `get_kroger_access_token(client_id, client_secret) -> (access_token, location_id)`** — the headless auth function. Reads the refresh token from `KROGER_TOKENS_PATH` (volume) first, falls back to the `KROGER_REFRESH_TOKEN` env seed only when the volume is empty, refreshes via the existing `refresh_access_token()`, persists the rotated refresh token back **before** returning, and takes `location_id` from `KROGER_LOCATION_ID` (no interactive picker). Reference implementation + tests: `token_rotation_proto.py`.
4. **Refactor `process_items()` to return** `{added: [...], buy_in_store: [...], not_found: [...]}`, so the MCP tool can surface the result. Today it returns `None`. **Keep the existing `print()` calls** — the Mac CLI's `main()` discards the return value and relies entirely on those prints for feedback (`kroger_cart.py:453`); *add* the return, don't replace the prints, or the CLI goes silent.

### `sync_pantry.py`
Make its `PANTRY_PATH` (line 17) honor `KROGER_PANTRY_PATH` so the pantry it writes is the same file `kroger_cart.load_pantry()` reads (see kroger_cart change #2). Simplest: import `PANTRY_PATH` from `kroger_cart` instead of redefining it.

## Recipe Manifest Source of Truth

`data/recipes.md` holds curated metadata that exists only here, not in Paprika — the Format, Cuisine, Cook Time, and Notes columns (used for variety checks), the "Not for Planning" reasons, and the "Last suggested format" tracker. The GitHub repo is its source of truth. The key principle: **the server treats GitHub as the live store and never trusts its own local checkout** — that checkout is frozen at deploy time and never refreshes (the `watchPatterns` ignore below means manifest commits don't redeploy, and nothing else updates it), so reading it would serve stale data while the Mac edits ratings and tried-status. Reads and writes both go through the GitHub Contents API:

- **`list_recipes`, `add_to_kroger_cart`** — read `recipes.md` **live** via Contents API `GET` (decode the base64 body). Never read the local file. This is what keeps Mac-side edits (sync_recipes rewrites, manual tried-status changes) visible to mobile.
- **`sync_recipes`** — pure projection of Paprika ratings/trash; **not persisted from the server**. Re-running `uv run sync_recipes.py` on the Mac regenerates it losslessly, so the server version stays ephemeral (or this tool stays Mac-only).
- **`create_recipe`** — the only write carrying irreplaceable curated data (format/cuisine/notes, already determined by the `/suggest-recipe` flow). It creates the recipe in Paprika **and appends the new manifest row back to GitHub via the Contents API**, so the Mac picks it up on the next `git pull`. Creation is rare and effectively single-writer, so conflict risk is minimal.

The write-back uses the **GitHub Contents API**, not a git checkout — nixpacks deploys copy source without a `.git` dir or `git` binary, so shelling out to `git fetch/rebase/push` would fail at runtime. The Contents API needs no working tree:
1. **Credential** — a fine-grained GitHub PAT scoped to `behmcke/meal-plan` with `contents: write`, stored as the `GITHUB_PAT` Railway secret. Set the commit author to a bot identity in the API payload.
2. **Read-modify-write with the blob `sha`** — `create_recipe` does `GET .../contents/data/recipes.md` (current content + `sha`), appends its one row, then `PUT` with the new base64 content and that `sha`. If the `PUT` returns `409` (sha moved because the Mac pushed in between), re-`GET` and retry once — this replaces the git fetch/rebase step with no merge machinery.
3. **Break the redeploy loop** — exclude `data/recipes.md` from Railway's `watchPatterns` so manifest-only commits don't trigger a rebuild. Safe precisely because reads go to GitHub live, not the checkout.

## Coexistence with the Existing Mac Workflow

A hard requirement: the current Claude Code CLI workflow on the Mac keeps working unchanged, and mobile runs alongside it. The design preserves this — here's the guarantee per shared resource, and the two conditions that enforce it:

- **`recipes.md`** — GitHub is the shared source of truth. The server reads it live and writes back via the Contents API; the Mac reads/writes via git. Each side sees the other's changes (server writes → `git pull` on the Mac; Mac writes → server's live read). *Hygiene:* `git pull` on the Mac before editing so you're appending to server-created rows, not diverging from them.
- **`pantry.json`** — separate files (Mac's `data/pantry.json` vs. the server's `/data` volume), each refreshed from the same Paprika pantry. No shared state to corrupt.
- **Paprika** — already a shared, concurrent account; both sides just call the v1 API. No change.
- **`kroger_cart.py` / `sync_pantry.py`** — every new env var (`KROGER_TOKENS_PATH`, `KROGER_PANTRY_PATH`) **defaults to the current Mac path**, and the new `get_kroger_access_token()` is additive — `main()` still calls `get_access_token_and_location()`. Running the CLI with no env vars set behaves exactly as today. (Plus the `process_items` prints are preserved — see Files to Modify #4.)
- **Skills / memory** — untouched on the Mac. Mobile gets a *copy* of the procedures in the Project prompt (see "Skill Procedures"). Both work independently; the only cost is keeping the two in sync when a skill or memory changes.

**Two conditions that make coexistence real, not just intended:**
1. **Kroger needs its own authorization.** Seed `KROGER_REFRESH_TOKEN` from a *dedicated* server OAuth authorization, never from the Mac's live token — otherwise the first server refresh locks the Mac out (single-use rotating chain). The "mobile-only" alternative in the auth section is **not** an option for this goal.
2. **Keep `process_items`' prints** so the CLI still reports results.

## GitHub OAuth App Setup

> **Ordering:** the callback URL below needs the Railway domain, which doesn't exist until the first deploy. Either do a provisional Railway deploy first to obtain the stable `<project>.railway.app` domain (recommended), or assign a custom domain up front — then come back and fill in the URLs here. The Railway steps account for this with a deploy-then-set-`MCP_BASE_URL`-and-redeploy pass.

1. Create a new OAuth App at github.com/settings/developers (under Betsy's GitHub account)
2. Homepage URL: `https://<railway-url>`
3. Authorization callback URL: `https://<railway-url>/auth/callback` (must match `GitHubProvider`'s default `redirect_path`)
4. Note the generated Client ID and generate a Client Secret

## Railway Setup Steps

1. Connect Railway to `behmcke/meal-plan` on GitHub (private is fine — Railway connects via GitHub OAuth)
2. Set env vars:
   - `PAPRIKA_EMAIL`, `PAPRIKA_PASSWORD`
   - `KROGER_CLIENT_ID`, `KROGER_CLIENT_SECRET`
   - `KROGER_REFRESH_TOKEN` — seed from a **dedicated server OAuth authorization**, not the Mac's live token (sharing one chain locks the Mac out; see "One refresh-token chain per authorization"). Consumed on first use — re-seed by re-running local OAuth if the `/data` volume is ever lost.
   - `KROGER_LOCATION_ID` — extract from `~/.kroger_tokens.json` on local Mac
   - `KROGER_TOKENS_PATH=/data/kroger_tokens.json`
   - `KROGER_PANTRY_PATH=/data/pantry.json`
   - `ANTHROPIC_API_KEY`
   - `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` — from the GitHub OAuth App above
   - `ALLOWED_GITHUB_LOGIN` — Betsy's GitHub username
   - `GITHUB_PAT` — fine-grained PAT scoped to `behmcke/meal-plan` with `contents: write` (used by `list_recipes`/`add_to_kroger_cart` to read `recipes.md` live and by `create_recipe` to write the manifest row back, both via the Contents API)
   - `MCP_BASE_URL` — `https://<railway-url>` (known only after first deploy; set once the URL exists, then redeploy)
3. Add a Railway volume mounted at `/data` (for persisting `kroger_tokens.json`)
4. Deploy — note the generated `.railway.app` URL, then set `MCP_BASE_URL` and redeploy

## Claude.ai Connector Setup

Custom connectors are added at the account level, then enabled per conversation/Project.

1. On claude.ai: **Settings → Connectors → Add custom connector**
2. Paste the remote MCP server URL: `https://<railway-url>/mcp`
3. Claude.ai redirects to GitHub for login/consent — log in with Betsy's GitHub account
4. Open (or create) the household meal-planning Project; in a conversation, use **"+" → Connectors** and toggle the new connector on
5. Add the household context to the Project's system prompt: contents of `CLAUDE.md` + `.claude/household-preferences.md` — **plus the skill procedures (see "Skill Procedures" below)**
6. (The Apify MCP can also be enabled alongside this one)

### Skill Procedures (must be ported into the Project prompt)

**An MCP connector exposes tools, not skills.** The Mac runs `.claude/skills/generate-grocery-list/SKILL.md` and `.claude/skills/suggest-recipe/SKILL.md`, plus the recall memories (recipe-search criteria, no-Moroccan, Paprika directions formatting, etc.). None of that exists on mobile — there are no skills and no memory over a connector. Without porting it, mobile Claude won't know to fetch→consolidate→name-map ingredients before calling `add_to_kroger_cart`, won't apply the recipe filter criteria (4.7★ / 50+ reviews, no eggs, no Moroccan, format variety) before `create_recipe`, and won't build a correct `manifest_row`. So the Project system prompt must also include:
- The **grocery-list procedure**: fetch via `get_recipe_ingredients` → consolidate/dedup → map names to `preferred_items.json` keys (exact lowercase match) → call `add_to_kroger_cart(items)`. (The model can't see `preferred_items.json` on mobile — either expose a small `list_preferred_keys()` tool or paste the key list into the prompt.)
- The **suggest-recipe procedure**: the filter criteria and the "present options, get Betsy's approval before adding" rule, ending in a `create_recipe` call with a curated `manifest_row`.
- The relevant **memory facts** that act as standing constraints (recipe-search bar, no-Moroccan, etc.).

Treat this as a maintained artifact: when the skills or memories change on the Mac, update the Project prompt too, or mobile and desktop behavior diverge.

## Verification

1. In Claude.ai (browser or iOS app), with the connector enabled: ask "what recipes do we have?" → should return the recipe library
2. Ask "add black bean soup to Kroger cart" → tool call should complete and cart should appear on kroger.com
3. Ask to suggest a new recipe → web search → `create_recipe` tool call → recipe appears in Paprika app, and a manifest-row commit lands on `behmcke/meal-plan` (confirm `git pull` on the Mac brings in the new row, and Railway did **not** redeploy)
4. Log in with a different GitHub account and confirm tool calls raise the "not authorized" error
5. **Live-read freshness:** edit a tried-status in `recipes.md` on the Mac and `git push` (no Railway redeploy); then ask mobile "what recipes do we have?" → the edit should appear, proving `list_recipes` reads GitHub live and isn't serving the frozen checkout
6. **Mac Kroger still works:** after seeding the server and running an `add_to_kroger_cart` from mobile, run `kroger_cart.py` on the Mac → it should still authenticate (confirms the server was seeded from a dedicated authorization, not the Mac's chain)
7. Check Railway logs for any auth or import errors after the first few tool calls
