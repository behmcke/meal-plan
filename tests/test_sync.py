"""Tests for sync_recipes.recipe_state and paprika.py payload helpers."""

import paprika
import sync_recipes

CATS = {"C-ASIAN": "Asian", "C-SOUP": "Soup", "C-TOFU": "Tofu", "C-SNACK": "Snack"}


def recipe(cookbook, categories=(), in_trash=False):
    return {
        "name": "Miso Soup",
        "total_time": "40 min",
        "cookbook_uid": cookbook,
        "categories": list(categories),
        "in_trash": in_trash,
    }


def test_sethi_house_cooks_is_tried_and_in_pool_regardless_of_rating():
    r = recipe(paprika.COOKBOOK_SETHI_HOUSE_COOKS, ["C-ASIAN", "C-SOUP", "C-TOFU"])
    s = sync_recipes.recipe_state("Miso Soup", r, CATS)
    assert s["in_pool"] and s["tried"]
    assert s["row"] == "| Miso Soup | tried | soup | Asian | 40 min | Protein: tofu |"


def test_test_kitchen_is_untried_and_in_pool():
    s = sync_recipes.recipe_state("Miso Soup", recipe(paprika.COOKBOOK_TEST_KITCHEN), CATS)
    assert s["in_pool"] and not s["tried"]
    assert s["row"] == "| Miso Soup | untried | ? | ? | 40 min |  |"


def test_my_cookbook_desserts_and_trash_are_out_of_pool():
    for r in (
        recipe(None, ["C-SNACK"]),
        recipe(paprika.COOKBOOK_JUST_DESSERTS),
        recipe(paprika.COOKBOOK_SETHI_HOUSE_COOKS, in_trash=True),
    ):
        assert not sync_recipes.recipe_state("Miso Soup", r, CATS)["in_pool"]


def test_parse_minutes():
    assert paprika.parse_minutes("15 min") == 15
    assert paprika.parse_minutes("1 hr 10 min") == 70
    assert paprika.parse_minutes("1h30m") == 90
    assert paprika.parse_minutes("1.5 hours") == 90
    assert paprika.parse_minutes("") is None
    assert paprika.parse_minutes("about an hour") is None


def test_parse_servings():
    assert paprika.parse_servings("4") == (4, 4)
    assert paprika.parse_servings("4-6") == (4, 6)
    assert paprika.parse_servings("8 servings (makes 3.5 qts)") == (8, 8)
    assert paprika.parse_servings("") == (None, None)


def test_create_recipe_payload_files_into_test_kitchen(monkeypatch):
    sent = {}
    monkeypatch.setattr(paprika, "api_post_recipe", lambda r, e, p: sent.update(r))
    paprika.create_recipe(
        name="X", ingredients="a", directions="b", servings="4",
        prep_time="15 min", cook_time="25 min", total_time="40 min",
        email="e", password="p",
    )
    assert sent["cookbook_uid"] == paprika.COOKBOOK_TEST_KITCHEN
    assert sent["categories"] == []
    assert sent["metadata_version"] == paprika.METADATA_VERSION
    assert (sent["prep_minutes"], sent["cook_minutes"], sent["total_minutes"]) == (15, 25, 40)
    assert (sent["servings_min"], sent["servings_max"]) == (4, 4)
    assert "photo_url" in sent and "nutrition" in sent
