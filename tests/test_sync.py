"""Tests for sync_recipes.recipe_state."""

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
