import pytest

from astras_recipe_app.dietary_rules import is_keto, shown_tags


def with_net_carbs(net_carbs, basis="serving", servings=None, tags=()):
    return {
        "servings": servings,
        "tags": list(tags),
        "nutrition": {
            "status": "calculated",
            "basis": basis,
            "amounts": {"calories_kcal": 200.0, "net_carbs_g": net_carbs},
        },
    }


@pytest.mark.parametrize(
    ("recipe", "expected"),
    [
        pytest.param(with_net_carbs(5), True, id="exactly the limit"),
        pytest.param(with_net_carbs(5.1), False, id="just over"),
        pytest.param(with_net_carbs(0), True, id="none at all"),
        pytest.param(with_net_carbs(None), False, id="net carbs missing"),
        pytest.param(with_net_carbs(20, "recipe", 4), True, id="whole recipe, 5 a serving"),
        pytest.param(with_net_carbs(24, "recipe", 4), False, id="whole recipe, 6 a serving"),
        pytest.param(with_net_carbs(20, "recipe"), False, id="whole recipe, servings unknown"),
        pytest.param(with_net_carbs(4, "recipe"), True, id="the whole recipe is under the limit"),
        pytest.param(with_net_carbs(3, None), False, id="not said for how much"),
        pytest.param({"tags": [], "nutrition": None}, False, id="no nutrition"),
        pytest.param({"nutrition": {"amounts": None}}, False, id="nutrition unavailable"),
    ],
)
def test_keto_is_at_most_5_net_carbs_a_serving(recipe, expected):
    assert is_keto(recipe) is expected


def test_the_keto_tag_is_added_after_the_owners_tags_and_the_recipe_is_not_changed():
    recipe = with_net_carbs(3, tags=["vegetarian"])

    assert shown_tags(recipe) == ["vegetarian", "keto"]
    assert recipe["tags"] == ["vegetarian"]


@pytest.mark.parametrize("typed", ["keto", "Keto"])
def test_a_keto_tag_someone_typed_is_kept_whatever_the_carbs_and_not_repeated(typed):
    assert shown_tags(with_net_carbs(3, tags=[typed])) == [typed]
    assert shown_tags(with_net_carbs(40, tags=[typed])) == [typed]


def test_a_recipe_without_tags_or_nutrition_shows_none():
    assert shown_tags({}) == []
