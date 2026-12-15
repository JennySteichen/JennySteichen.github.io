import pytest

from astras_recipe_app.grocery_sections import (
    OTHER,
    GrocerySectionsError,
    grocery_name,
    load_grocery_sections,
    sort_key,
)


@pytest.mark.parametrize(
    "name, notes, base, details, package, optional",
    [
        ("sliced avocado (optional)", "sliced", "avocado", ("sliced",), None, True),
        ("chopped pecans", "chopped", "pecans", ("chopped",), None, False),
        ("butter (softened)", None, "butter", ("softened",), None, False),
        ("whole corn kernels, frozen", None, "whole corn kernels", ("frozen",), None, False),
        (
            "canned black soybeans (rinse and drain)",
            None,
            "black soybeans",
            ("canned", "rinse and drain"),
            None,
            False,
        ),
        (
            "(15 ounce) can black beans, rinsed and drained",
            None,
            "black beans",
            ("rinsed and drained",),
            "(15 ounce) can",
            False,
        ),
        ("salt to taste", None, "salt", (), None, False),
        ("pinch of salt", None, "salt", (), None, False),
        ("garlic, minced", "minced", "garlic", ("minced",), None, False),
    ],
)
def test_grocery_name_puts_the_base_first(name, notes, base, details, package, optional):
    result = grocery_name(name, notes)

    assert (result.base, result.details, result.package, result.optional) == (
        base,
        details,
        package,
        optional,
    )


def test_the_key_is_singular_so_plural_and_singular_lines_match():
    assert grocery_name("avocados").key == grocery_name("avocado").key == "avocado"
    assert grocery_name("whole corn kernels, frozen").form == {"frozen"}


@pytest.mark.parametrize(
    "name, section",
    [
        ("sliced avocado (optional)", "Produce"),
        ("raspberries", "Produce"),
        ("garlic", "Produce"),
        ("garlic powder", "Spices"),  # the longest word wins
        ("milk", "Refrigerated & Dairy"),
        ("coconut milk", "Canned & Jarred"),
        ("unsweetened cocoa powder", "Baking"),
        ("butter (softened)", "Refrigerated & Dairy"),
        ("canned black soybeans (rinse and drain)", "Canned & Jarred"),  # 'canned' first
        ("(15 ounce) can black beans, rinsed and drained", "Canned & Jarred"),
        ("whole corn kernels, frozen", "Frozen"),
        ("salt to taste", "Spices"),
        ("chopped pecans", "Nuts & Seeds"),
        ("olive oil", "Oils & Condiments"),
        ("plastic drink bottle", OTHER),
    ],
)
def test_default_sections(name, section):
    assert load_grocery_sections().section_for(grocery_name(name)) == section


def test_a_personal_file_moves_and_adds_words(tmp_path):
    personal = tmp_path / "mine.yaml"
    personal.write_text("Farmers Market:\n  - avocado\nProduce:\n  - plantain\n", encoding="utf-8")

    sections = load_grocery_sections(personal)

    assert sections.section_for(grocery_name("avocados")) == "Farmers Market"
    assert sections.section_for(grocery_name("plantains")) == "Produce"
    assert sections.section_for(grocery_name("garlic")) == "Produce"  # default kept
    assert sections.order[0] == "Produce"
    assert sections.order[-2:] == ("Farmers Market", OTHER)


@pytest.mark.parametrize(
    "text, message",
    [
        ("Produce:\n  - avocado\nPantry:\n  - avocados\n", "under both"),
        ("- avocado\n", "must map"),
        ("Produce: avocado\n", "list of ingredient words"),
        ("Produce: [", "Could not read"),
    ],
)
def test_a_bad_sections_file_is_reported(tmp_path, text, message):
    path = tmp_path / "bad.yaml"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(GrocerySectionsError, match=message):
        load_grocery_sections(default_path=path)


def test_the_default_file_lists_no_word_twice():
    load_grocery_sections()  # raises GrocerySectionsError if it did


def test_descriptions_are_not_repeated_and_adverbs_stay_with_their_word():
    assert grocery_name("mcintosh apples, sliced thinly", "sliced, thinly").details == (
        "sliced thinly",
    )
    assert grocery_name("grated zucchini", "finely, grated").details == ("finely grated",)
    assert grocery_name("zucchini", "finely, grated").details == ("finely grated",)


def test_sorting_skips_words_like_unsweetened():
    assert sort_key("unsweetened cocoa powder") == "cocoa powder"
    assert sort_key("sugar-free chocolate chip") == "chocolate chip"
    assert sort_key("raw") == "raw"
