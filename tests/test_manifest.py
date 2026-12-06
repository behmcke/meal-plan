"""Tests for manifest.py — the shared recipes.md rewriting logic."""

from datetime import date

import pytest

import manifest

SAMPLE = """\
# Recipe Manifest

Claude's index of the Paprika library.

**Untried count: 1** (Vegan Pho)
_Last synced: 2026-01-01_

**Last suggested format: soup** _(tracker)_

---

## Dinner / Mains (planning pool)

| Recipe | Status | Format | Cuisine | Cook Time | Notes |
|--------|--------|--------|---------|-----------|-------|
| Chili | tried | stew | American | |
| Pav Bhaji | tried | mash | Indian | |
| Vegan Pho | untried | soup | Vietnamese | ~1 hr | Broth can be made ahead |
| Tofu Triangles w/Peanut Noodles | tried | noodles | East Asian | |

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


def state(in_pool=True, tried=True, row=""):
    return {"in_pool": in_pool, "tried": tried, "row": row}


def pool(content):
    return content.split("## Dinner / Mains (planning pool)")[1].split("## Paprika UIDs")[0]


def test_parse_uid_table():
    uid_map = manifest.parse_uid_table(SAMPLE)
    assert len(uid_map) == 5
    assert uid_map["Chili"] == "0F70CA4E-F771-4625-BBFB-F5FE6EF2155C"
    assert uid_map["Tofu Triangles w/Peanut Noodles"] == "555EF3E7-A409-467D-A7CD-EC59A90348A0"


def test_moved_to_sethi_house_cooks_becomes_tried():
    new, changes = manifest.apply_sync(SAMPLE, {"Vegan Pho": state(tried=True)})
    assert "| Vegan Pho | tried | soup |" in new
    assert changes == ["Now tried: Vegan Pho"]


def test_moved_to_test_kitchen_becomes_untried():
    new, changes = manifest.apply_sync(SAMPLE, {"Chili": state(tried=False)})
    assert "| Chili | untried | stew |" in new
    assert changes == ["Now untried: Chili"]


def test_unchanged_status_reports_no_change():
    new, changes = manifest.apply_sync(SAMPLE, {"Chili": state(), "Vegan Pho": state(tried=False)})
    assert new == SAMPLE
    assert changes == []


def test_unfetched_recipes_left_untouched():
    new, changes = manifest.apply_sync(SAMPLE, {})
    assert new == SAMPLE
    assert changes == []


def test_leaving_planning_cookbooks_removes_pool_row_but_keeps_uid_row():
    new, changes = manifest.apply_sync(SAMPLE, {"Pav Bhaji": state(in_pool=False)})
    assert "| Pav Bhaji | tried |" not in new
    assert "| Pav Bhaji | 2150BA77-CA99-4116-84D1-363124920154 |" in new
    assert len(changes) == 1 and changes[0].startswith("Removed from planning pool")


def test_entering_planning_cookbooks_adds_pool_row():
    row = "| Meatballs | tried | ? | Italian |  |  |"
    new, changes = manifest.apply_sync(SAMPLE, {"Meatballs": state(row=row)})
    assert row in pool(new)
    assert pool(new).index("Tofu Triangles") < pool(new).index(row)
    assert changes == ["Added to planning pool: Meatballs"]


def test_deleted_removes_pool_and_uid_rows():
    new, changes = manifest.apply_sync(SAMPLE, {}, deleted=["Vegan Pho"])
    assert "Vegan Pho" not in new.replace("**Untried count: 1** (Vegan Pho)", "")
    assert sorted(changes) == [
        "Removed (deleted in Paprika): Vegan Pho",
        "Removed UID row (deleted in Paprika): Vegan Pho",
    ]


def test_name_with_regex_special_chars():
    new, changes = manifest.apply_sync(
        SAMPLE, {"Tofu Triangles w/Peanut Noodles": state(tried=False)}
    )
    assert "| Tofu Triangles w/Peanut Noodles | untried | noodles |" in new
    assert changes == ["Now untried: Tofu Triangles w/Peanut Noodles"]


def test_refresh_untried_header_rebuilds_count_and_names():
    new, _ = manifest.apply_sync(SAMPLE, {"Chili": state(tried=False)})
    new = manifest.refresh_untried_header(new)
    assert "**Untried count: 2** (Chili, Vegan Pho)  " in new


def test_refresh_untried_header_empty_pool():
    new, _ = manifest.apply_sync(SAMPLE, {"Vegan Pho": state()})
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
    row = "| New Curry | untried | curry | Indian | ~30 min | |"
    new = manifest.append_pool_row(SAMPLE, row)
    assert new.index("Tofu Triangles") < new.index(row) < new.index("## Paprika UIDs")
    assert f"{row}\n\n---\n" in new


def test_append_pool_row_missing_section():
    with pytest.raises(ValueError):
        manifest.append_pool_row("# Empty file\n", "| row |")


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
    # Pool row untouched
    assert "| Vegan Pho | untried | soup |" in new


def test_untried_names():
    assert manifest.untried_names(SAMPLE) == ["Vegan Pho"]


def test_rename_recipe_updates_pool_and_uid_rows():
    new = manifest.rename_recipe(SAMPLE, "Vegan Pho", "Pho")
    assert "| Pho | untried | soup |" in new
    assert manifest.parse_uid_table(new)["Pho"] == "91DD0036-19A9-4797-B368-42D71535589F"
    assert "Vegan Pho" not in manifest.parse_uid_table(new)


def test_rename_recipe_only_touches_first_cell():
    content = SAMPLE.replace("| Pav Bhaji | tried | mash | Indian | |",
                             "| Pav Bhaji | tried | mash | Indian | | Good with Chili |")
    new = manifest.rename_recipe(content, "Chili", "Vegetarian Chili")
    assert "| Vegetarian Chili | tried | stew |" in new
    assert "Good with Chili |" in new


def test_apply_renames_skips_collisions():
    new, applied, changes = manifest.apply_renames(
        SAMPLE, {"Vegan Pho": "Chili", "Pav Bhaji": "Pav Bhaji Masala"}
    )
    assert applied == {"Pav Bhaji": "Pav Bhaji Masala"}
    assert "| Vegan Pho | untried |" in new
    assert "| Pav Bhaji Masala | tried |" in new
    assert any("Skipped" in c for c in changes)


def test_describe_from_categories():
    assert manifest.describe_from_categories(["Asian", "Soup", "Tofu"]) == (
        "soup", "Asian", "Protein: tofu")
    assert manifest.describe_from_categories(["Italian", "No Protein"]) == (
        "?", "Italian", manifest.NO_PROTEIN_NOTE)
    assert manifest.describe_from_categories([]) == ("?", "?", "")


def test_pool_row():
    assert manifest.pool_row("Miso Soup", False, ["Asian", "Soup", "Tofu"], "40 min") == (
        "| Miso Soup | untried | soup | Asian | 40 min | Protein: tofu |")
