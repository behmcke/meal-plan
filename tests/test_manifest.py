"""Tests for manifest.py — the shared recipes.md rewriting logic."""

from datetime import date

import pytest

import manifest

SAMPLE = """\
# Recipe Manifest

Synced from Paprika via the v1 API.

**Untried count: 1** (Vegan Pho)
_Last synced: 2026-01-01_

**Last suggested format: soup** _(tracker)_

---

## Dinner / Mains (planning pool)

| Recipe | Rating | Format | Cuisine | Cook Time | Notes |
|--------|--------|--------|---------|-----------|-------|
| Chili | ⭐⭐⭐⭐⭐ | stew | American | |
| Pav Bhaji | ⭐⭐⭐⭐ | mash | Indian | |
| **Vegan Pho** | **untried** | soup | Vietnamese | ~1 hr | Broth can be made ahead |
| Tofu Triangles w/Peanut Noodles | ⭐⭐⭐⭐⭐ | noodles | East Asian | |

## Not for Planning

These are excluded from meal suggestions.

| Recipe | Rating | Reason |
|--------|--------|--------|
| Meatballs | ⭐⭐⭐⭐⭐ | Not vegetarian |

---

## Paprika UIDs (for API updates)

| Recipe | UID |
|--------|-----|
| Chili | 0F70CA4E-F771-4625-BBFB-F5FE6EF2155C |
| Pav Bhaji | 2150BA77-CA99-4116-84D1-363124920154 |
| Vegan Pho | 91DD0036-19A9-4797-B368-42D71535589F |
| Tofu Triangles w/Peanut Noodles | 555EF3E7-A409-467D-A7CD-EC59A90348A0 |
| Meatballs | FDF3E84D-6A58-45CB-AA0A-82D0DCE6BF76 |
"""


def data(rating=0, in_trash=False):
    return {"rating": rating, "in_trash": in_trash}


def test_parse_uid_table():
    uid_map = manifest.parse_uid_table(SAMPLE)
    assert len(uid_map) == 5
    assert uid_map["Chili"] == "0F70CA4E-F771-4625-BBFB-F5FE6EF2155C"
    assert uid_map["Tofu Triangles w/Peanut Noodles"] == "555EF3E7-A409-467D-A7CD-EC59A90348A0"


def test_rating_update():
    new, changes = manifest.apply_sync(SAMPLE, {"Pav Bhaji": data(5)})
    assert "| Pav Bhaji | ⭐⭐⭐⭐⭐ | mash |" in new
    assert changes == ["Updated rating: Pav Bhaji"]


def test_rated_recipe_marked_untried_when_rating_cleared():
    new, changes = manifest.apply_sync(SAMPLE, {"Chili": data(0)})
    assert "| **Chili** | **untried** | stew |" in new
    assert changes == ["Marked untried: Chili"]


def test_untried_recipe_gets_rating_and_loses_bold():
    new, changes = manifest.apply_sync(SAMPLE, {"Vegan Pho": data(4)})
    assert "| Vegan Pho | ⭐⭐⭐⭐ | soup |" in new
    assert "**Vegan Pho**" not in new.replace(
        "**Untried count", ""
    )  # header not rebuilt here; only the row matters
    assert changes == ["Updated rating: Vegan Pho"]


def test_unchanged_rating_reports_no_change():
    new, changes = manifest.apply_sync(SAMPLE, {"Chili": data(5)})
    assert new == SAMPLE
    assert changes == []


def test_unfetched_recipes_left_untouched():
    new, changes = manifest.apply_sync(SAMPLE, {})
    assert new == SAMPLE
    assert changes == []


def test_trashed_removes_manifest_row_but_keeps_uid_row():
    new, changes = manifest.apply_sync(SAMPLE, {"Pav Bhaji": data(4, in_trash=True)})
    assert "| Pav Bhaji | ⭐⭐⭐⭐ | mash |" not in new
    assert "| Pav Bhaji | 2150BA77-CA99-4116-84D1-363124920154 |" in new
    assert changes == ["Removed (trashed): Pav Bhaji"]


def test_deleted_removes_manifest_and_uid_rows():
    new, changes = manifest.apply_sync(SAMPLE, {}, deleted=["Vegan Pho"])
    assert "Vegan Pho" not in new.replace("**Untried count: 1** (Vegan Pho)", "")
    assert sorted(changes) == [
        "Removed (deleted in Paprika): Vegan Pho",
        "Removed UID row (deleted in Paprika): Vegan Pho",
    ]


def test_uid_column_never_treated_as_rating_cell():
    new, _ = manifest.apply_sync(SAMPLE, {"Chili": data(3)})
    assert "| Chili | 0F70CA4E-F771-4625-BBFB-F5FE6EF2155C |" in new
    assert "| Chili | ⭐⭐⭐ | stew |" in new


def test_name_with_regex_special_chars():
    new, changes = manifest.apply_sync(SAMPLE, {"Tofu Triangles w/Peanut Noodles": data(3)})
    assert "| Tofu Triangles w/Peanut Noodles | ⭐⭐⭐ | noodles |" in new
    assert changes == ["Updated rating: Tofu Triangles w/Peanut Noodles"]


def test_refresh_untried_header_rebuilds_count_and_names():
    new, _ = manifest.apply_sync(SAMPLE, {"Chili": data(0)})
    new = manifest.refresh_untried_header(new)
    assert "**Untried count: 2** (Chili, Vegan Pho)  " in new


def test_refresh_untried_header_empty_pool():
    new, _ = manifest.apply_sync(SAMPLE, {"Vegan Pho": data(4)})
    new = manifest.refresh_untried_header(new)
    assert "**Untried count: 0** ()  " in new


def test_update_last_synced():
    new = manifest.update_last_synced(SAMPLE)
    assert f"_Last synced: {date.today()}_" in new
    assert "_Last synced: 2026-01-01_" not in new


def test_update_last_synced_with_suffix_and_restamp():
    new = manifest.update_last_synced(SAMPLE, " (ephemeral)")
    assert f"_Last synced: {date.today()} (ephemeral)_" in new
    # A suffixed stamp must still match on the next sync
    again = manifest.update_last_synced(new)
    assert f"_Last synced: {date.today()}_" in again
    assert "(ephemeral)" not in again


def test_append_pool_row():
    row = "| **New Curry** | **untried** | curry | Indian | ~30 min | |"
    new = manifest.append_pool_row(SAMPLE, row)
    assert new.index("Tofu Triangles") < new.index(row) < new.index("## Not for Planning")


def test_append_pool_row_missing_section():
    with pytest.raises(ValueError):
        manifest.append_pool_row("# Empty file\n", "| row |")


def test_append_not_for_planning_row():
    row = "| Brownies | untried | Dessert |"
    new = manifest.append_not_for_planning_row(SAMPLE, row)
    assert new.index("Meatballs | ⭐") < new.index(row) < new.index("## Paprika UIDs")


def test_append_uid_row():
    new = manifest.append_uid_row(SAMPLE, "New Curry", "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE")
    assert "| New Curry | AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE |" in new
    assert manifest.parse_uid_table(new)["New Curry"] == "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"


def test_append_uid_row_anchors_to_table_not_end_of_file():
    content = SAMPLE + "\n## Appendix\n\nSome trailing notes.\n"
    new = manifest.append_uid_row(content, "New Curry", "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE")
    assert new.index("| New Curry |") < new.index("## Appendix")


def test_replace_uid():
    new = manifest.replace_uid(SAMPLE, "Vegan Pho", "8EC4F57A-24B5-461A-9FC3-6670A3154DA9")
    assert manifest.parse_uid_table(new)["Vegan Pho"] == "8EC4F57A-24B5-461A-9FC3-6670A3154DA9"
    assert "91DD0036-19A9-4797-B368-42D71535589F" not in new
    # Manifest row untouched
    assert "| **Vegan Pho** | **untried** | soup |" in new


def test_untried_names_ignores_not_for_planning():
    content = SAMPLE.replace(
        "| Meatballs | ⭐⭐⭐⭐⭐ | Not vegetarian |",
        "| Meatballs | ⭐⭐⭐⭐⭐ | Not vegetarian |\n| **Fattoush Salad** | **untried** | Side dish |",
    )
    assert manifest.untried_names(content) == ["Vegan Pho"]
