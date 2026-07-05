"""Shared logic for rewriting the data/recipes.md manifest from Paprika data.

Used by sync_recipes.py (which persists the result to disk) and mcp_server.py's
sync_recipes tool (which returns an ephemeral view). Any change to how manifest
rows are parsed or rewritten belongs here, covered by tests/test_manifest.py.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Iterable

UID_ROW_RE = re.compile(r"\| (.+?) \| ([A-F0-9-]{36}) \|")
# Loose UID marker used to keep rating rewrites away from UID-table rows.
UID_MARKER_RE = re.compile(r"[A-F0-9]{8}-[A-F0-9]{4}-")
POOL_RE = re.compile(
    r"## Dinner / Mains \(planning pool\)(.*?)## Not for Planning", re.DOTALL
)
UNTRIED_ROW_RE = re.compile(r"^\| \*\*(.+?)\*\* \| \*\*untried\*\* \|", re.MULTILINE)


def stars(n: int) -> str | None:
    return "⭐" * n if n > 0 else None


def parse_uid_table(content: str) -> dict[str, str]:
    """Return {recipe_name: uid} from the UID table in recipes.md."""
    return {
        name.strip(): uid.strip() for name, uid in UID_ROW_RE.findall(content)
    }


def apply_sync(
    content: str,
    paprika_data: dict[str, dict],
    deleted: Iterable[str] = (),
) -> tuple[str, list[str]]:
    """Rewrite manifest rows to match current Paprika state.

    paprika_data maps recipe name -> {"rating": int, "in_trash": bool} for
    recipes that fetched successfully. Trashed recipes lose their manifest row
    (the UID row stays so a later un-trash or trash-empty is still seen).

    deleted lists recipes that 404ed in Paprika (trash emptied) — both their
    manifest row and UID-table row are removed. Names in neither dict (e.g.
    network errors) keep their rows untouched.

    Returns (new_content, changes).
    """
    deleted = set(deleted)
    new_lines = []
    changes = []

    for line in content.splitlines(keepends=True):
        if UID_MARKER_RE.search(line):
            # UID-table row: never treat the UID column as a rating cell.
            m = UID_ROW_RE.search(line)
            if m and m.group(1).strip() in deleted:
                changes.append(f"Removed UID row (deleted in Paprika): {m.group(1).strip()}")
                continue
            new_lines.append(line)
            continue

        matched = False
        for name in deleted:
            if re.match(rf"^\| \*{{0,2}}{re.escape(name)}\*{{0,2}} \|", line):
                changes.append(f"Removed (deleted in Paprika): {name}")
                matched = True
                break
        if matched:
            continue

        for name, data in paprika_data.items():
            escaped = re.escape(name)
            if not re.match(rf"^\| \*{{0,2}}{escaped}\*{{0,2}} \|", line):
                continue

            matched = True
            if data["in_trash"]:
                changes.append(f"Removed (trashed): {name}")
                # Drop the line entirely
            elif stars(data["rating"]) is None:
                # No rating — mark as untried (bold name and cell)
                new_line = re.sub(
                    rf"(\| )\*{{0,2}}({escaped})\*{{0,2}}( \| )\*{{0,2}}[^|]+?\*{{0,2}}( \|)",
                    rf"\1**\2**\3**untried**\4",
                    line,
                )
                if new_line != line:
                    changes.append(f"Marked untried: {name}")
                new_lines.append(new_line)
            else:
                # Has rating — update stars, strip bold from name if present
                new_line = re.sub(
                    rf"(\| )\*{{0,2}}({escaped})\*{{0,2}}( \| )\*{{0,2}}[^|]+?\*{{0,2}}( \|)",
                    rf"\1\2\3{stars(data['rating'])}\4",
                    line,
                )
                if new_line != line:
                    changes.append(f"Updated rating: {name}")
                new_lines.append(new_line)
            break

        if not matched:
            new_lines.append(line)

    return "".join(new_lines), changes


def untried_names(content: str) -> list[str]:
    """Return untried recipe names from the planning-pool table only."""
    pool = POOL_RE.search(content)
    return UNTRIED_ROW_RE.findall(pool.group(1)) if pool else []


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
    """Insert a row at the end of the Dinner/Mains planning-pool table."""
    marker = "\n## Not for Planning"
    if marker not in content:
        raise ValueError("Could not find '## Not for Planning' section in recipes.md")
    idx = content.index(marker)
    return content[:idx].rstrip("\n") + "\n" + row + "\n" + content[idx:]


def append_not_for_planning_row(content: str, row: str) -> str:
    """Insert a row at the end of the Not for Planning table."""
    m = re.search(r"\n(?:---\n+)?## Paprika UIDs", content)
    if not m:
        raise ValueError("Could not find '## Paprika UIDs' section in recipes.md")
    idx = m.start()
    return content[:idx].rstrip("\n") + "\n" + row + "\n" + content[idx:]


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


def update_last_synced(content: str, suffix: str = "") -> str:
    """Stamp the '_Last synced: ..._' line with today's date plus an optional suffix."""
    return re.sub(
        r"_Last synced: [^_\n]+_",
        f"_Last synced: {date.today()}{suffix}_",
        content,
    )
