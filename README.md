# Remy

A conversational meal-planning assistant for my household. Remy turns a curated 
recipe library into planned meals and a ready-to-checkout Kroger delivery cart 
— driven entirely through natural-language conversation with Claude.

Remy stitches together three third-party systems that weren't designed to work 
together — a recipe manager, a grocery retailer, and an LLM — behind a single 
conversational interface that also works from my phone.

## How it works

Three layers, each owning one job:

- **Recipe store — Paprika.** All recipes live in [Paprika](https://paprikaapp.com),
  synced through its **unofficial v1 API**: HTTP Basic auth, gzipped-multipart writes
  (a plain JSON POST silently no-ops), and cookbook-aware syncing. A local
  `data/recipes.md` manifest mirrors Paprika and is the source of truth for planning.
- **Planning interface — Claude.** Meal selection, variety checks, and grocery-list
  generation run as Claude Code skills over the manifest. A hosted MCP server exposes
  the same tools to the Claude mobile app.
- **Ordering — Kroger.** A consolidated ingredient list is filtered against the pantry,
  matched to preferred products, and added to a Kroger delivery cart via the Kroger
  Public API.

## Technical highlights

- **Kroger OAuth 2.0 (Authorization Code) automation** — spins up a local HTTP server to
  capture the callback, handles token refresh, resolves a store by ZIP, and searches the
  product catalog with concurrent lookups (`ThreadPoolExecutor`). Everything is added to
  the cart.
- **LLM-based pantry filtering** — before ordering, Claude classifies each ingredient as
  already-stocked vs. need-to-order in a single call, with the pantry pinned in a
  `cache_control` system prompt so repeat runs hit the prompt cache.
- **Hosted MCP server** — a [FastMCP](https://github.com/jlowin/fastmcp) server deployed
  on Railway, gated by **GitHub OAuth** with a login allowlist, that wraps the Paprika and
  Kroger tooling for use from the Claude mobile app. It reads the recipe manifest live via
  the GitHub Contents API and commits manifest updates back — with Railway redeploys
  suppressed for those manifest-only commits.
- **Reverse-engineered Paprika sync API** — documented endpoints, auth, and the
  gzipped-multipart write format that the official docs don't cover.

## Repository layout

| Path | Purpose |
|------|---------|
| `mcp_server.py` | Hosted MCP server (FastMCP + GitHub OAuth) for mobile use |
| `kroger_cart.py` | Kroger OAuth, catalog search, and cart automation |
| `pantry_filter.py` | Claude-based ingredient/pantry classification |
| `paprika.py` | Shared Paprika v1 API helpers (auth, gzip writes, reads) |
| `sync_recipes.py` / `sync_pantry.py` | Refresh local manifests from Paprika |
| `data/recipes.md` | Recipe manifest and planning pool |
| `data/preferred_items.json` | Preferred Kroger search terms / UPCs by ingredient |
| `.claude/skills/` | Claude Code skills for planning and grocery-list generation |

## Tech stack

Python 3.12+ · [uv](https://github.com/astral-sh/uv) · `requests` · Anthropic SDK ·
FastMCP · Kroger Public API · Paprika v1 API · Railway

## Setup

Remy is a personal project, but you can swap my accounts for your own. If you keep 
your recipes in Paprika and shop at Kroger, you can clone this and have your own 
meal assistant in about 20 minutes. Here's the full path.

### What you'll need

- **[Claude Code](https://claude.com/claude-code)** — the conversational interface. Meal
  selection and grocery-list generation are Claude Code skills, so this is how you'll
  actually *use* Remy day to day.
- **[uv](https://github.com/astral-sh/uv)** — runs the Python scripts and manages the
  virtualenv for you (`uv run …` installs dependencies on first use).
- **A [Paprika](https://paprikaapp.com) account** with some recipes in it — the recipe
  library Remy plans from.
- **A [Kroger](https://kroger.com) account** and free
  **[developer.kroger.com](https://developer.kroger.com)** app credentials — only if you
  want the automated cart. You can skip this and still use the planning and grocery-list
  features.
- **An [Anthropic API key](https://console.anthropic.com)** — used by the pantry filter
  (a small Claude Haiku call). Also optional; only the Kroger cart step uses it.

### 1. Clone and configure credentials

```bash
git clone <this-repo> remy && cd remy
cp .env.example .env
```

Fill in `.env` with whatever you have. Everything is optional except the piece you want
to use — Paprika alone is enough to start planning:

- `PAPRIKA_EMAIL`, `PAPRIKA_PASSWORD` — your Paprika login
- `KROGER_CLIENT_ID`, `KROGER_CLIENT_SECRET` — from a Kroger developer app (Product
  Catalog + Cart scopes)
- `ANTHROPIC_API_KEY` — from console.anthropic.com

### 2. Build your recipe manifest

`data/recipes.md` is the manifest Remy plans from — a Markdown table of your dinners plus
a UID table at the bottom mapping each recipe to its Paprika ID. It's the source of truth
for meal selection and variety checks. The repo ships with **my** manifest, so start by
replacing its rows with your own.

You don't have to hand-write it all: ask Claude to use the Paprika MCP to bring in your 
existing recipes.

Two sync helpers keep things current once recipes are listed:

```bash
uv run sync_recipes.py    # mirror cookbooks, names and new/trashed recipes into the manifest
uv run sync_pantry.py     # (optional) mirror your Paprika pantry into data/pantry.json
```

The planning pool mirrors the planning cookbooks in `paprika.py`: a recipe's cookbook
decides whether it's in the pool and whether it's tried. Recipes that join the pool get
Format, Cuisine and protein filled in from their Paprika categories.

### 3. Make it yours

`CLAUDE.md` describes *my* household. Edit it to describe yours: dietary rules, kitchen 
tools, cuisines you're tired of. The tone and quality of Remy's suggestions come almost 
entirely from this file. (My private dietary details live in an un-checked-in 
`.claude/household-preferences.md`; you can create your own or fold everything into 
`CLAUDE.md`.)

`data/preferred_items.json` maps ingredient names to the exact Kroger products you want
ordered (by search term or UPC). Seed it with your staples over time — it's what makes the
cart pick *your* brand of tofu instead of a random match.

## Using it

Day to day, you talk to Remy in Claude Code — open this repo and just describe what you
want:

> "We've got about 45 minutes tonight and haven't had anything Asian in a while — what
> should we make?"

> "Plan three dinners for this week, nothing too similar."

To find and add brand-new recipes, ask conversationally or run `suggest-recipe`.

Remy pulls from your `data/recipes.md`, respects the preferences in `CLAUDE.md`, and
proposes options. Once you've picked meals, ask to add them to your cart — that runs
`generate-grocery-list` skill, which fetches ingredients from Paprika and consolidates
them across recipes and then runs `kroger_cart.py`. The script will filter out pantry 
items, match to preferred products, and add everything to a delivery cart.

Your first run of `kroger_cart.py` opens a browser for Kroger OAuth login and asks for 
your ZIP to pick a store; tokens and location are cached to `~/.kroger_tokens.json` for 
later runs. Loose produce (PLU items) is flagged "buy in store"; everything else lands 
in the cart, ready to check out on kroger.com.

### Optional: use it from your phone

`mcp_server.py` is a [FastMCP](https://github.com/jlowin/fastmcp) server that exposes the
same planning tools to the Claude mobile app, so you can plan from the grocery store. It's
built to deploy on [Railway](https://railway.app) and gate access with GitHub OAuth. This
one's more involved — it needs its own hosting and OAuth app — so treat it as a bonus
rather than part of the core setup. `fastmcp` lives in a separate dependency group; run
the server with `uv run --group server python mcp_server.py`.
