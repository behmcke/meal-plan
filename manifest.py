"""Shared logic for rewriting the data/recipes.md manifest from Paprika data.

The manifest is Claude's index of the Paprika library: the planning pool
(recipes in the Sethi House Cooks and Test Kitchen cookbooks) plus a name -> UID
table for every recipe. Used by sync_recipes.py and mcp_server.py, covered by
tests/test_manifest.py.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Iterable

UID_ROW_RE = re.compile(r"\| (.+?) \| ([A-F0-9-]{36}) \|")
# The pool body runs from its heading to the next section break or heading.
POOL_RE = re.compile(
    r"## Dinner / Mains \(planning pool\)\n(.*?)(?=\n---\n|\n## |\Z)", re.DOTALL
)
POOL_ROW_RE = re.compile(r"^\| (.+?) \| (tried|untried) \|", re.MULTILINE)


def parse_uid_table(content: str) -> dict[str, str]:
    """Return {recipe_name: uid} from the UID table in recipes.md."""
    return {
        name.strip(): uid.strip() for name, uid in UID_ROW_RE.findall(content)
    }


def _pool_span(content: str) -> tuple[int, int]:
    m = POOL_RE.search(content)
    if not m:
        raise ValueError("Could not find the '## Dinner / Mains (planning pool)' section")
    return m.start(1), m.end(1)


def _append_to_table(body: str, row: str) -> str:
    stripped = body.rstrip("\n")
    return stripped + "\n" + row + body[len(stripped):]


# Sethi House Cooks category names, grouped by which manifest column they fill.
# Matched by name, not UID, so recreating a category in the app doesn't break this.
CUISINE_CATEGORIES = {"Asian", "Mexican", "Indian", "Italian", "Mediterranean", "American"}
FORMAT_CATEGORIES = {"Soup": "soup", "Pasta": "pasta", "Casserole": "casserole", "Grill": "grilled"}
PROTEIN_CATEGORIES = {"Tofu", "Beans", "Dairy", "Chorizo"}
NO_PROTEIN_CATEGORY = "No Protein"
NO_PROTEIN_NOTE = "No protein — pair with a protein side"


def describe_from_categories(category_names: Iterable[str]) -> tuple[str, str, str]:
    """Return (format, cuisine, protein_note) for a planning-pool row from Paprika categories.

    Columns with no matching category come back as "?" for Claude to fill in.
    """
    names = list(category_names)
    fmt = " / ".join(FORMAT_CATEGORIES[n] for n in names if n in FORMAT_CATEGORIES) or "?"
    cuisine = " / ".join(n for n in names if n in CUISINE_CATEGORIES) or "?"
    proteins = [n.lower() for n in names if n in PROTEIN_CATEGORIES]
    if proteins:
        protein = f"Protein: {', '.join(proteins)}"
    elif NO_PROTEIN_CATEGORY in names:
        protein = NO_PROTEIN_NOTE
    else:
        protein = ""
    return fmt, cuisine, protein


def pool_row(name: str, tried: bool, category_names: Iterable[str], cook_time: str) -> str:
    """Build a planning-pool row, filling Format/Cuisine/protein from Paprika categories."""
    fmt, cuisine, protein = describe_from_categories(category_names)
    status = "tried" if tried else "untried"
    return f"| {name} | {status} | {fmt} | {cuisine} | {cook_time} | {protein} |"


def apply_sync(
    content: str,
    paprika_data: dict[str, dict],
    deleted: Iterable[str] = (),
) -> tuple[str, list[str]]:
    """Rewrite the planning pool and UID table to match current Paprika state.

    paprika_data maps recipe name -> {"in_pool": bool, "tried": bool, "row": str}
    for recipes that fetched successfully. in_pool means "in a planning
    cookbook and not trashed"; row is the pool row to add if the recipe isn't
    in the pool yet. Pool rows of recipes no longer in_pool are removed; their
    UID rows stay so a later move back is still seen.

    deleted lists recipes gone from Paprika — both their pool and UID rows are
    removed. Names in neither (e.g. network errors) keep their rows untouched.

    Returns (new_content, changes).
    """
    deleted = set(deleted)
    changes = []

    start, end = _pool_span(content)
    lines, present = [], set()
    for line in content[start:end].splitlines(keepends=True):
        m = POOL_ROW_RE.match(line)
        if not m:
            lines.append(line)
            continue
        name, status = m.group(1), m.group(2)
        data = paprika_data.get(name)
        if name in deleted:
            changes.append(f"Removed (deleted in Paprika): {name}")
            continue
        if data is not None and not data["in_pool"]:
            changes.append(f"Removed from planning pool (trashed or moved out of planning cookbooks): {name}")
            continue
        if data is not None:
            new_status = "tried" if data["tried"] else "untried"
            if new_status != status:
                line = line.replace(f"| {status} |", f"| {new_status} |", 1)
                changes.append(f"Now {new_status}: {name}")
        present.add(name)
        lines.append(line)
    body = "".join(lines)
    for name, data in paprika_data.items():
        if data["in_pool"] and name not in present:
            body = _append_to_table(body, data["row"])
            changes.append(f"Added to planning pool: {name}")
    content = content[:start] + body + content[end:]

    kept = []
    for line in content.splitlines(keepends=True):
        m = UID_ROW_RE.search(line)
        if m and m.group(1).strip() in deleted:
            changes.append(f"Removed UID row (deleted in Paprika): {m.group(1).strip()}")
            continue
        kept.append(line)
    return "".join(kept), changes


def untried_names(content: str) -> list[str]:
    """Return untried recipe names from the planning pool."""
    m = POOL_RE.search(content)
    if not m:
        return []
    return [name for name, status in POOL_ROW_RE.findall(m.group(1)) if status == "untried"]


def refresh_untried_header(content: str) -> str:
    """Rebuild the '**Untried count: N** (names)' header from the planning-pool table.

    The header is a derived summary — any change to which rows are untried must
    rebuild it, or the document contradicts its own table and readers answering
    from the header enumeration silently drop recipes.
    """
    if not POOL_RE.search(content):
        return content
    names = untried_names(content)
    header = f"**Untried count: {len(names)}** ({', '.join(names)})  "
    return re.sub(
        r"^\*\*Untried count: \d+\*\*.*$", lambda _: header, content, count=1, flags=re.MULTILINE
    )


def append_pool_row(content: str, row: str) -> str:
    """Insert a row at the end of the planning-pool table."""
    start, end = _pool_span(content)
    return content[:start] + _append_to_table(content[start:end], row) + content[end:]


def append_uid_row(content: str, name: str, uid: str) -> str:
    """Append a row to the Paprika UID table, anchored to the table itself."""
    rows = list(UID_ROW_RE.finditer(content))
    if rows:
        end = content.find("\n", rows[-1].end())
        if end == -1:
            return content.rstrip("\n") + f"\n| {name} | {uid} |\n"
        return content[:end] + f"\n| {name} | {uid} |" + content[end:]
    header = re.search(r"## Paprika UIDs.*?\n\|[-| ]+\|\n", content, re.DOTALL)
    if not header:
        raise ValueError("Could not find the Paprika UID table in recipes.md")
    return content[: header.end()] + f"| {name} | {uid} |\n" + content[header.end():]


def replace_uid(content: str, name: str, new_uid: str) -> str:
    """Point an existing UID-table row at a new UID (recipe re-added in Paprika)."""
    pattern = re.compile(rf"^(\| {re.escape(name)} \| )[A-F0-9-]{{36}}( \|)$", re.MULTILINE)
    return pattern.sub(rf"\g<1>{new_uid}\g<2>", content, count=1)


def rename_recipe(content: str, old: str, new: str) -> str:
    """Rename a recipe everywhere it's a row's first cell: its pool row and UID row."""
    pattern = re.compile(rf"^\| {re.escape(old)} \|", re.MULTILINE)
    return pattern.sub(lambda _: f"| {new} |", content)


def apply_renames(
    content: str, renames: dict[str, str]
) -> tuple[str, dict[str, str], list[str]]:
    """Rename recipes whose Paprika name no longer matches the manifest.

    renames maps manifest name -> current Paprika name. A rename whose new name
    is already in the UID table is skipped (it would merge two recipes' rows).

    Returns (new_content, applied_renames, changes).
    """
    existing = set(parse_uid_table(content))
    applied, changes = {}, []
    for old, new in renames.items():
        if new in existing:
            changes.append(f"Skipped rename '{old}' → '{new}': name already in manifest")
            continue
        content = rename_recipe(content, old, new)
        existing.discard(old)
        existing.add(new)
        applied[old] = new
        changes.append(f"Renamed to match Paprika: '{old}' → '{new}'")
    return content, applied, changes


def update_last_synced(content: str, suffix: str = "") -> str:
    """Stamp the '_Last synced: ..._' line with today's date plus an optional suffix."""
    return re.sub(
        r"_Last synced: [^_\n]+_",
        f"_Last synced: {date.today()}{suffix}_",
        content,
    )
