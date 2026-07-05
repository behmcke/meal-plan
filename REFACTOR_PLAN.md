# Plan: Hosted MCP Server for Mobile Meal Planning

## Context

Betsy currently uses Claude Code CLI on her Mac for all meal planning tasks. The goal is to replicate that workflow from the Claude iOS app — **for both Betsy and Ishan** — by exposing the Paprika and Kroger integrations as a hosted MCP server that Claude.ai Projects can connect to — same way Apify already works.

## Status & Remaining Steps (as of 2026-07-04)

**All code is written and verified locally**: `mcp_server.py` (household allowlist, `get_instructions`, format tracker), `kroger_cart.py` (headless auth + refresh lock, env-configurable paths, `process_items` return), `sync_pantry.py` (shared `PANTRY_PATH`, callable `sync_pantry()`), `railway.toml`, and `data/mobile-instructions.md`. What remains is deployment, in this order:

1. **Commit and push** the working tree. Railway builds from the repo, and `list_recipes`/`get_instructions` read `recipes.md`/`mobile-instructions.md` live from GitHub — nothing works until this lands on `main`.
2. **Provisional Railway deploy** to obtain the stable `.railway.app` domain ("Railway Setup Steps" 1) — the server will crash-loop until env vars exist; that's expected, the goal is the URL.
3. **Create the GitHub OAuth App** using that domain ("GitHub OAuth App Setup"), and the fine-grained `GITHUB_PAT`.
4. **Mint the dedicated Kroger seed** without touching the Mac's chain — point the browser OAuth at a scratch token file:
   ```bash
   KROGER_TOKENS_PATH=/tmp/server-seed.json uv run kroger_cart.py "bananas"
   ```
   Complete the browser login and zip prompt (the dummy item is harmless — tokens are saved during auth, before any cart work; loose produce never reaches the cart anyway). Copy `refresh_token` and `location_id` from `/tmp/server-seed.json` into the `KROGER_REFRESH_TOKEN` / `KROGER_LOCATION_ID` Railway vars, then delete the file — once the server refreshes, that seed is dead and the file is just a stale secret. The Mac's `~/.kroger_tokens.json` is never touched.
5. **Set all Railway env vars and the `/data` volume** ("Railway Setup Steps" 2–3), including `MCP_BASE_URL` with the now-known domain, and redeploy.
6. **Verify the `login` claim** before trusting the allowlist (auth section, "Verify the `login` claim"): connect Betsy's account and call `list_recipes`. Success proves the claim is populated; a "GitHub account 'None' is not authorized" error means it isn't — fall back to the cached `GET /user` lookup described there.
7. ~~**Connector + Project setup on both claude.ai accounts.**~~ **Done** — Betsy's side: connector added, Project created with custom instructions, connector toggled on, confirmed working. Ishan's side: `ALLOWED_GITHUB_LOGINS` updated to include `ishansethi-home`, he completed browser-based connector setup (GitHub login, Project with same custom instructions, connector toggled on) — his setup is finished.
8. **Run the Verification list** at the bottom of this document end to end — in progress, see below.

## Approach

Build a single FastMCP Python server (`mcp_server.py`) that wraps the existing `paprika.py` and `kroger_cart.py` logic, then deploy it to Railway using **Streamable HTTP** transport, reachable at `https://<railway-url>/mcp`. Add it to Claude.ai as a custom connector with GitHub OAuth for auth.

The three blockers in `kroger_cart.py` (browser OAuth, stdin zip prompt, file-based token storage) are handled by:
1. Doing the Kroger OAuth flow once locally **in a session dedicated to the server**, extracting the refresh token, and storing it as a Railway env var (`KROGER_REFRESH_TOKEN`) — used only as a cold-start **seed**
2. Hardcoding location ID as a Railway env var (`KROGER_LOCATION_ID`)
3. Persisting updated tokens to a Railway volume mounted at `/data`

**Refresh-token rotation (important):** Kroger rotates the refresh token on every use and invalidates the old one. So the server must read the *latest* refresh token from the `/data` volume first and only fall back to the `KROGER_REFRESH_TOKEN` env seed on a true cold start (empty volume), persisting the rotated token back **before** returning. If the server kept replaying the env-var seed it would authenticate exactly once and then lock itself out. This needs a dedicated headless auth function (`get_kroger_access_token`, see below) — the existing `get_access_token_and_location` can't be reused because it also runs the interactive zip-code picker. Logic verified by `token_rotation_proto.py`.

**One refresh-token chain per authorization — don't share with the Mac.** A refresh token is single-use and tied to one authorization. The moment the server refreshes, Kroger invalidates the token that was extracted as the seed — so if that seed came from the Mac's `~/.kroger_tokens.json`, the Mac's local `kroger_cart.py` is now locked out (and vice versa). Two clients cannot run off one chain. Therefore: **run a separate, dedicated OAuth authorization for the server** and seed `KROGER_REFRESH_TOKEN` from that, leaving the Mac's own chain intact. (Alternatively, accept that Kroger ordering becomes mobile-only and the Mac stops using `kroger_cart.py` — but a dedicated authorization is cheaper and keeps both working.)

**Re-seeding after volume loss.** Because the env seed is consumed on first use, it is *not* a durable fallback — once the volume holds a rotated token, the env seed is dead. If the Railway volume is ever wiped, recovery means **re-running the local browser OAuth** to mint a fresh authorization and updating `KROGER_REFRESH_TOKEN`, not just redeploying. Document this in the runbook.

**Concurrency.** The rotating chain tolerates only one refresh in flight: two overlapping `add_to_kroger_cart` calls would both read the same refresh token, and the first to refresh invalidates the other, failing the second call. With two users on the server, overlapping calls will eventually happen — so guard `get_kroger_access_token` with a module-level `threading.Lock` in `kroger_cart.py` (see Files to Modify #3). Don't run multiple server replicas against one volume — the lock is per-process and they'd fight over the chain.

### Auth: GitHub OAuth via FastMCP's `GitHubProvider`, restricted to the household allowlist

FastMCP's `GitHubProvider` wraps a GitHub OAuth App as an `OAuthProxy`, handling the OAuth 2.1 + PKCE flow Claude.ai's connector UI requires. The OAuth App itself isn't restricted to specific accounts, so the server checks the authenticated GitHub login inside each tool and rejects anyone not in `ALLOWED_GITHUB_LOGINS` — a comma-separated env var holding Betsy's and Ishan's GitHub usernames. One OAuth App serves both users; each just logs in with their own GitHub account during connector setup.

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

ALLOWED_GITHUB_LOGINS = {
    login.strip() for login in os.environ["ALLOWED_GITHUB_LOGINS"].split(",")
}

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
    if login not in ALLOWED_GITHUB_LOGINS:
        raise PermissionError(f"GitHub account '{login}' is not authorized for this server")


@mcp.tool
def list_recipes() -> str:
    _require_authorized_user()
    ...


@mcp.tool
def get_instructions() -> str:
    """Workflow procedures + preferred-item keys. Call at the start of every
    meal-planning conversation (the Project prompt instructs this)."""
    _require_authorized_user()
    ...


# NB: every tool param needs a type annotation — FastMCP builds the MCP input
# schema from them; unannotated params break schema generation.

@mcp.tool
def create_recipe(name: str, ingredients: str, directions: str, servings: str,
                  notes: str, source_url: str, prep_time: str, cook_time: str,
                  total_time: str, manifest_row: str, format: str) -> str:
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

**Tool-boundary principle (important):** the consolidation, dedup, and preferred-key name-mapping that `generate-grocery-list/SKILL.md` performs today are **model reasoning, not Python** — `kroger_cart.py` already expects a finished, name-mapped flat list as argv. Don't reimplement that in the server (it's substantial, fuzzy, and would lose the model's semantic name→`preferred_items.json` key mapping, e.g. "lime"→"limes", regressing preferred-UPC hits). Keep that work in the model on mobile and keep the tools thin. Tools expose *data access and side effects*; the model does the planning judgment. This is why the cart tool takes a finished `items` list, not `recipe_names`. (See "Skill Procedures" under Connector Setup — those procedures reach mobile via the `get_instructions()` tool.)

Tool behavior:
- **`get_instructions()`** → returns `data/mobile-instructions.md` fetched **live from GitHub** (Contents API, same as `list_recipes`), with the current key list from `data/preferred_items.json` (deploy checkout — it's committed, so UPC edits redeploy) appended. This is how the skill procedures and standing memory constraints reach mobile without hand-maintained copies — see "Skill Procedures".
- **`list_recipes()`** → fetches `data/recipes.md` **live from GitHub** (Contents API `GET /repos/behmcke/meal-plan/contents/data/recipes.md`, decode the base64 body), returns full content. Claude uses this for all planning conversations. **Do not read the local checkout** — see "Recipe Manifest Source of Truth" for why the on-disk copy goes stale.
- **`get_recipe_ingredients(recipe_names: list[str])`** → looks up each UID in the live `recipes.md` and returns the raw per-recipe ingredient lists from Paprika. The **model** then consolidates/dedups and maps names to `preferred_items.json` keys (the skill's Steps 3–4), exactly as on the Mac. This replaces the skill's "fetch ingredients" step with a callable tool; the judgment stays in the model.
- **`create_recipe(...)`** → calls `paprika.create_recipe()` **with `categories=paprika.DINNER_MAIN_CATEGORIES`** so the recipe lands in the Dinner/Mains pool (without it, `categories` defaults to `[]` and the recipe is invisible to planning). Captures the returned UID, **then** appends the curated manifest row (`manifest_row`, built by the model during the `/suggest-recipe` flow — format/cuisine/notes) to `data/recipes.md`, updates the **"Last suggested format"** tracker from the `format` param (the Mac skill does this by hand; without it, mobile-added recipes would silently break the format-variety check), and **writes it back to GitHub via the Contents API**. Order matters: the write-back runs *after* the UID exists. Returns UID. See "Recipe Manifest Source of Truth".
- **`add_to_kroger_cart(items: list[str])`** → thin wrapper. `items` is the model's already-consolidated, preferred-key-mapped list (mirrors `kroger_cart.py` argv). It **refreshes the pantry from the live Paprika API into the configured pantry path first** (`process_items` reads the pantry file off disk via `load_pantry()`, it does *not* query Paprika, and that file is gitignored so it's absent on a fresh deploy; without this step the pantry filter silently no-ops and already-stocked items get ordered — **and both writer and reader must point at the same path, see Files to Modify**), then gets a Kroger access token via `kroger_cart.get_kroger_access_token()` (volume-first refresh, see auth section) and calls `kroger_cart.process_items()`. **`process_items` must be refactored to return** a summary dict `{added, buy_in_store, not_found}` — today it only prints to stdout and returns `None`, which is invisible over MCP. (`preferred_items.json` is committed to the repo, so `load_preferred_items()` reads it from the deploy checkout; a UPC edit on the Mac triggers a normal redeploy and is picked up.)
- **`sync_recipes()`** → runs the `sync_recipes.py` logic against the live Paprika API to refresh ratings/trash. This is a pure projection of Paprika and is **not persisted from the server** (the Mac's `uv run sync_recipes.py` regenerates it losslessly) — return the refreshed view for the session, but don't commit it. See "Recipe Manifest Source of Truth".

### `railway.toml` (new)
```toml
[build]
builder = "NIXPACKS"
# Don't redeploy when create_recipe writes a manifest-only commit back via the
# GitHub Contents API. Safe because the server reads recipes.md live from GitHub,
# not from the frozen deploy checkout. The "**" include is required — Railway
# negations only apply after a preceding inclusive rule. mobile-instructions.md
# is likewise read live via get_instructions, so its edits don't need a redeploy.
watchPatterns = ["**", "!data/recipes.md", "!data/mobile-instructions.md"]

[deploy]
# --group server pulls in fastmcp, which is deliberately excluded from core deps
# (its cryptography dependency can't install on the Intel Mac).
startCommand = "uv run --group server python mcp_server.py"
```

### `data/mobile-instructions.md` (new)

The single canonical copy of the workflow procedures mobile Claude follows — served live by `get_instructions()`, edited on the Mac, delivered by `git push` with no redeploy. Contents detailed under "Skill Procedures".

## Files to Modify

### `pyproject.toml`
Add `fastmcp>=3.4` in a dedicated `server` **dependency group**, not core dependencies: its `cryptography` dependency ships no Intel-macOS wheels, so putting it in core deps would break `uv run` for every script on the Mac. Only the Railway server installs it, via `startCommand = "uv run --group server python mcp_server.py"`. The pin matters — `GitHubProvider` and `OAuthProxy` are not present in early releases, so a bare `fastmcp` constraint can resolve to a build missing the imports at the top of `mcp_server.py`.

### `kroger_cart.py`
Four changes (the rest — `search_product`, `add_to_cart`, `load_preferred_items`, `brand_rank`, `resolve_item` — are imported as-is):

1. **Make `TOKENS_PATH` env-configurable** via `KROGER_TOKENS_PATH` (default `~/.kroger_tokens.json`) so the server can use the `/data` volume.
2. **Make `PANTRY_PATH` env-configurable** via `KROGER_PANTRY_PATH` (default `data/pantry.json`) so the server can write the freshly-synced pantry to a writable location and `load_pantry()` reads it back. **`sync_pantry.py` has its own duplicate hardcoded `PANTRY_PATH` constant** (`sync_pantry.py:17`) — it must read the same `KROGER_PANTRY_PATH` env var (import the constant from `kroger_cart`, or have both resolve the env var), or the writer and reader point at different files, the pantry filter silently no-ops, and already-stocked items get ordered — the exact failure the live-pantry-sync step is meant to prevent.
3. **Add `get_kroger_access_token(client_id, client_secret) -> (access_token, location_id)`** — the headless auth function. Reads the refresh token from `KROGER_TOKENS_PATH` (volume) first, falls back to the `KROGER_REFRESH_TOKEN` env seed only when the volume is empty, refreshes via the existing `refresh_access_token()`, persists the rotated refresh token back **before** returning, and takes `location_id` from `KROGER_LOCATION_ID` (no interactive picker). **Wrap the whole read-refresh-persist sequence in a module-level `threading.Lock`** so two concurrent tool calls (Betsy and Ishan ordering at the same time) can't both consume the same single-use refresh token. Reference implementation + tests: `token_rotation_proto.py`.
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
- **Skills / memory** — untouched on the Mac. Mobile pulls the procedures live from `data/mobile-instructions.md` via `get_instructions()` (see "Skill Procedures"). The Mac's `SKILL.md` files stay the reference; when a skill or memory changes, mirror it into `mobile-instructions.md` and push — one canonical mobile copy, no per-account drift.

**Two conditions that make coexistence real, not just intended:**
1. **Kroger needs its own authorization.** Seed `KROGER_REFRESH_TOKEN` from a *dedicated* server OAuth authorization, never from the Mac's live token — otherwise the first server refresh locks the Mac out (single-use rotating chain). The "mobile-only" alternative in the auth section is **not** an option for this goal.
2. **Keep `process_items`' prints** so the CLI still reports results.

## Two Users, One Household

Ishan uses the system exactly as Betsy does, from his own claude.ai account. What that requires:

- **A GitHub account for Ishan**, added to `ALLOWED_GITHUB_LOGINS` alongside Betsy's. The single GitHub OAuth App serves both — no second app, no server changes beyond the allowlist.
- **His own connector + Project.** Custom connectors and Projects are per-account on claude.ai, so Ishan adds the same connector URL under his account (which needs a plan that supports custom connectors) and creates his own meal-planning Project. Because the procedures are served by `get_instructions()`, his Project prompt is the same short bootstrap as Betsy's — there is no second hand-maintained procedure copy.
- **One Kroger cart, Betsy's account.** All `add_to_kroger_cart` calls flow through the server's single Kroger authorization, so items land in the shared household cart regardless of who orders — this is the desired behavior.
- **The token lock** (Files to Modify #3) is what makes concurrent use safe; it's part of the build, not an optional hardening step.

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
   - `ALLOWED_GITHUB_LOGINS` — comma-separated GitHub usernames (Betsy's and Ishan's)
   - `GITHUB_PAT` — fine-grained PAT scoped to `behmcke/meal-plan` with `contents: write` (used by `list_recipes`/`add_to_kroger_cart`/`get_instructions` to read repo files live and by `create_recipe` to write the manifest row back, all via the Contents API)
   - `MCP_BASE_URL` — `https://<railway-url>` (known only after first deploy; set once the URL exists, then redeploy)
3. Add a Railway volume mounted at `/data` (for persisting `kroger_tokens.json`)
4. Deploy — note the generated `.railway.app` URL, then set `MCP_BASE_URL` and redeploy

## Claude.ai Connector Setup

Custom connectors are added at the account level, then enabled per conversation/Project. **Betsy and Ishan each do these steps on their own claude.ai account** (see "Two Users, One Household"):

1. On claude.ai: **Settings → Connectors → Add custom connector**
2. Paste the remote MCP server URL: `https://<railway-url>/mcp`
3. Claude.ai redirects to GitHub for login/consent — log in with your own GitHub account (it must be in `ALLOWED_GITHUB_LOGINS`)
4. Open (or create) a meal-planning Project; in a conversation, use **"+" → Connectors** and toggle the new connector on
5. Add the bootstrap prompt to the Project's system prompt: the household context (`CLAUDE.md` + `.claude/household-preferences.md`, which change rarely) plus the standing rule *"At the start of any meal-planning conversation, call `get_instructions` and follow the returned procedures."* The procedures themselves are **not** pasted here — see "Skill Procedures" below.
6. (The Apify MCP can also be enabled alongside this one)

### Skill Procedures (served by `get_instructions()`, not pasted into prompts)

**An MCP connector exposes tools, not skills.** The Mac runs `.claude/skills/generate-grocery-list/SKILL.md` and `.claude/skills/suggest-recipe/SKILL.md`, plus the recall memories (recipe-search criteria, no-Moroccan, Paprika directions formatting, etc.). None of that exists on mobile — there are no skills and no memory over a connector. Without it, mobile Claude won't know to fetch→consolidate→name-map ingredients before calling `add_to_kroger_cart`, won't apply the recipe filter criteria (4.7★ / 50+ reviews, no eggs, no Moroccan, format variety) before `create_recipe`, and won't build a correct `manifest_row`.

Because both Betsy's and Ishan's Projects need the identical procedures, they live in **one canonical repo file, `data/mobile-instructions.md`**, served live by the `get_instructions()` tool (GitHub Contents API, same as `recipes.md` — a Mac-side edit reaches both phones with a `git push`, no redeploy). Each Project prompt carries only the one-line bootstrap rule from Connector Setup step 5. The file contains:
- The **grocery-list procedure**: fetch via `get_recipe_ingredients` → consolidate/dedup → map names to `preferred_items.json` keys (exact lowercase match) → call `add_to_kroger_cart(items)`. (`get_instructions` appends the current key list from the deploy checkout's `preferred_items.json`, so the file itself doesn't duplicate the keys.)
- The **suggest-recipe procedure**: the filter criteria and the "present options, get approval before adding" rule, ending in a `create_recipe` call with a curated `manifest_row`.
- The relevant **memory facts** that act as standing constraints (recipe-search bar, no-Moroccan, Paprika directions formatting, etc.).

When the skills or memories change on the Mac, mirror the change into `data/mobile-instructions.md` and push — that single edit updates both users.

## Verification

1. ~~In Claude.ai (browser or iOS app), with the connector enabled: ask "what recipes do we have?" → should return the recipe library~~ **Verified 2026-07-04.**
2. ~~Ask "add black bean soup to Kroger cart" → tool call should complete and cart should appear on kroger.com~~ **Verified 2026-07-04.**
3. ~~Ask to suggest a new recipe → web search → `create_recipe` tool call → recipe appears in Paprika app, and a manifest-row commit lands on `behmcke/meal-plan` (confirm `git pull` on the Mac brings in the new row, and Railway did **not** redeploy)~~ **Verified 2026-07-04** — Mushroom Risotto and Spring Veggie Stir-Fry commits.
4. Log in with a GitHub account not in `ALLOWED_GITHUB_LOGINS` and confirm tool calls raise the "not authorized" error; ~~confirm both Betsy's and Ishan's accounts work from their own claude.ai accounts~~ **Ishan's confirmed working 2026-07-04.** Rejected-login case **tabled 2026-07-05** — no spare GitHub account to test with, and accepted as low-risk to leave unverified live: code review confirms all six tools call `_require_authorized_user()` (no per-tool gap), reaching a tool call requires a real GitHub OAuth login against an unpublished URL, and worst-case exposure if the check somehow failed is low (recipe read access, cart additions with no checkout automation, reversible repo/Paprika writes) — no credentials or financial exposure.
5. **Live-read freshness:** ~~edit a tried-status in `recipes.md` on the Mac and `git push` (no Railway redeploy); then ask mobile "what recipes do we have?" → the edit should appear, proving `list_recipes` reads GitHub live and isn't serving the frozen checkout~~ **Verified 2026-07-04** (this was the #5 bug fix — recipes were missing from the header count, not from the live read itself). **Tabled 2026-07-05**: do the same for `data/mobile-instructions.md` → a new conversation's `get_instructions` call should return the edit. Same Contents-API read path as `list_recipes`, already proven live for `recipes.md`, so low risk to leave unverified.
6. ~~**Mac Kroger still works.**~~ **Verified 2026-07-04** — ran `uv run kroger_cart.py "bananas"` on the Mac; token refresh succeeded, confirming the Mac's chain still authenticates independently of the server's dedicated authorization. **Caveat:** the earlier assumption that a loose-produce word like "bananas" is a harmless no-op test doesn't always hold — the Kroger catalog search matched **Simple Truth® Freeze-Dried Bananas** (a real UPC, not a PLU) and it was actually added to the live cart. Brand-rank picks the top catalog match regardless of fresh-vs-packaged, so PLU-blocking isn't guaranteed for any given word. For future no-op auth tests, remove the item from the cart afterward rather than assuming it never lands.
7. ~~**`list_recipes` live-read bug**~~ **Root-caused and fixed 2026-07-04.** The read path was never stale: the second `create_recipe` commit (22:23) built on the first's row (21:57), proving the deployed server's Contents API reads are live, and a direct Contents API call for `data/recipes.md` returns both new recipes with the current blob sha. The stale artifact was *inside* the document itself: the `**Untried count: N** (names)` header. Nothing maintained it — `create_recipe` updates the table, UID list, and format tracker but not this header, and `sync_recipes.py`'s recount regex still targeted the retired `/ 3 cap` header format, so Mac syncs stopped updating it too. Both mobile-added recipes are untried, so the header's name list was missing exactly those two, and mobile answers built on that summary omit them even though the table rows are present in the tool result. Fix: `_refresh_untried_header()` in `mcp_server.py` rebuilds the header from the planning-pool table inside `create_recipe` and the `sync_recipes` tool; `sync_recipes.py`'s recount now matches the current header format and rebuilds the name list; the stale header in `data/recipes.md` corrected (true untried count is 9 — the old header also listed Sun-Dried Tomato Rigatoni, which has no planning-pool row). Unblocks verification item #5.
7. ~~Check Railway logs for any auth or import errors after the first few tool calls~~ **Verified 2026-07-05** — reviewed logs from the Spring Veggie Stir-Fry `create_recipe` call; only expected pre-auth `401 invalid_token` noise (favicon probes, token refresh before OAuth handshake completes), no stack traces or import errors, clean `200 OK`/`202 Accepted` stream after the token exchange.
