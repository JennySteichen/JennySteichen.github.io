"""
Tests for local recipe file deduplication (recipe_dedup.py), one or more per
rule in docs/LOCAL_RECIPE_FILE_DEDUPLICATION_POLICY.md.

Run from recipe_project/:  python -m pytest
"""

import json
from pathlib import Path

import pytest

from astras_recipe_app import recipe_dedup
from astras_recipe_app.formatting_utils import SectionRules
from astras_recipe_app.recipe_dedup import (
    ADAPTATION,
    AMBIGUOUS,
    DIFFERENT,
    RICHER,
    SPELLING,
    analyze,
    build_report,
    consolidate,
    find_adaptations,
    normalize_ingredient_line,
    normalize_title,
    number_same_name_recipes,
    review_list_markdown,
    run,
    write_consolidated,
)
from astras_recipe_app.recipe_ingest import parse_recipe_block
from astras_recipe_app.schema_validator import validate_recipe

OATS = ["1/2 cup oats", "1 Tbsp honey", "2 cups water", "1/4 tsp salt"]
OATS_STEPS = [
    "1) Mix the oats, honey and salt in a bowl.",
    "2) Stir in the water and bake for 20 minutes at 350.",
]


def make_recipe(title, ingredients, instructions, path="Recipes/a.txt", servings=None):
    block = [title, "Ingredients", *ingredients, "Instructions", *instructions]
    recipe = parse_recipe_block(block, "Breakfast", Path(path), path, None)
    recipe["servings"] = servings
    return recipe


def consolidated_with_contributor(analysis, **kwargs):
    return consolidate(analysis, contributor="User 1", **kwargs)


def pair_categories(analysis):
    return [result.category for _, _, result in analysis.pairs]


# -------------------------
# Normalization helpers
# -------------------------


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Title: Almond Flour Bread", "almond flour bread"),
        ("RECIPE: Kitchiri", "kitchiri"),
        ("﻿Kitchiri (Lentil Stew)", "kitchiri"),
        ("Category: Breakfast", ""),
        ("Main Preparation:", ""),
        ("---", ""),
        ("M(cid:603)(cid:565)(cid:724) Free", ""),
    ],
)
def test_normalize_title(title, expected):
    assert normalize_title(title) == expected


@pytest.mark.parametrize(
    "line, tag",
    [
        ("*For egg-free substitute, I recommend Ener-G egg replacer", "egg-free"),
        ("- Almond Butter (OR sunflower seed butter, to make this nut-free)", "nut-free"),
        ("VEGETARIANS: Skip the chicken and use two cans navy beans.", "vegetarian"),
        ("For a dairy free version: use coconut milk.", "dairy-free"),
    ],
)
def test_explicit_dietary_adaptation_is_found(line, tag):
    assert find_adaptations([line]) == [(tag, line)]


@pytest.mark.parametrize(
    "line",
    [
        "1 cup gluten-free crispy rice cereal",  # describes an ingredient
        "Cuisine: Gluten-free, Indian",  # a label, not an instruction
        "1 tsp gelatin, unflavored (or use vegan gelatin)",  # swaps one ingredient only
        "Use in place of whole milk on cereal.",  # no diet named
        "stands alone well as a vegetarian recipe",
    ],
)
def test_ambiguous_diet_mention_is_not_an_adaptation(line):
    assert find_adaptations([line]) == []


# -------------------------
# Exact duplicates
# -------------------------


def test_exact_duplicate_ignores_formatting_differences():
    odt = make_recipe("Oat Bake", OATS, OATS_STEPS, "Recipes/OatBake.odt")
    pdf = make_recipe(
        "Oat Bake",
        ["½ cup oats", "1 TBSP honey", "2 c water", "1/4 tsp salt"],
        [
            "1. Mix the oats, honey and salt in a",
            "bowl.",
            "The Art of Flavor June 30, 2010 Page 3 of 47",
            "2. Stir in the water and bake for 20 minutes at 350.",
        ],
        "Pamphlet/ArtofFlavor.pdf",
    )
    analysis = analyze([odt, pdf])

    assert analysis.exact_groups == [[0, 1]]
    merged = consolidated_with_contributor(analysis)
    assert len(merged) == 1
    assert [s["file_path"] for s in merged[0]["sources"]] == [
        "Recipes/OatBake.odt",
        "Pamphlet/ArtofFlavor.pdf",
    ]


@pytest.mark.parametrize(
    "first, second",
    [
        ("1-2 tbsp oil", "1/2 tbsp oil"),
        ("1 (2 oz) can chilies", "1/2 oz can chilies"),
        ("1.5 cups milk", "1-5 cups milk"),
        (".5 tsp salt", "5 tsp salt"),
        ("1 T salt", "1 t salt"),
    ],
)
def test_different_amounts_stay_different(first, second):
    assert normalize_ingredient_line(first) != normalize_ingredient_line(second)


@pytest.mark.parametrize(
    "first, second",
    [
        ("½ cup oats", "1/2 cup oats"),
        ("1½ cups oats", "1 1/2 cups oats"),
        ("1-1/2 cups oats", "1 ½ cups oats"),
        ("2 – 3 cloves garlic", "2-3 cloves garlic"),
        (".5 tsp salt", "0.5 tsp salt"),
        ("2tbsp oil", "2 Tbsp oil"),
        ("2 T oil", "2 tbsp oil"),
        ("½T. oil", "1/2 Tbsp oil"),
    ],
)
def test_same_amount_written_differently_matches(first, second):
    assert normalize_ingredient_line(first) == normalize_ingredient_line(second)


def test_instructions_with_different_amounts_are_not_exact_duplicates():
    long = make_recipe("Oat Bake", OATS, ["1) Bake for 1-2 hours."], "a.txt")
    short = make_recipe("Oat Bake", OATS, ["1) Bake for 1/2 hours."], "b.txt")

    assert analyze([long, short]).exact_groups == []


def test_report_names_exact_group_by_a_real_title():
    junk = make_recipe("Main Preparation:", OATS, OATS_STEPS, "a.pdf")
    named = make_recipe("Oat Bake", OATS, OATS_STEPS, "b.odt")
    report = build_report(analyze([junk, named]), 2, [])

    assert report["exact_duplicate_groups"][0]["title"] == "Oat Bake"


def test_too_little_content_is_never_merged():
    a = make_recipe("Notes", [], [], "a.txt")
    b = make_recipe("Notes", [], [], "b.txt")
    analysis = analyze([a, b])

    assert analysis.exact_groups == []
    assert len(consolidated_with_contributor(analysis)) == 2


# -------------------------
# Spelling variants
# -------------------------

STIR = "3) Stir until it all comes together and serve with almond milk."


def test_spelling_variant_keeps_correctly_spelled_copy():
    typo = make_recipe(
        "Oat Bake", OATS, [*OATS_STEPS, STIR.replace("together", "togwther")], "a.txt"
    )
    right = make_recipe("Oat Bake", OATS, [*OATS_STEPS, STIR], "b.odt")
    analysis = analyze([typo, right])

    assert pair_categories(analysis) == [SPELLING]
    assert analysis.pairs[0][2].spelling_fixes == [("togwther", "together")]
    merged = consolidated_with_contributor(analysis)
    assert len(merged) == 1
    assert merged[0]["source"]["file_path"] == "b.odt"
    assert {s["file_path"] for s in merged[0]["sources"]} == {"a.txt", "b.odt"}


def test_misspelled_ingredient_is_corrected_not_treated_as_an_addition():
    typo = make_recipe("Chutney", [*OATS, "1 tsp corriander powder"], OATS_STEPS, "a.txt")
    right = make_recipe("Chutney", [*OATS, "1 tsp coriander powder"], OATS_STEPS, "b.odt")
    merged = consolidated_with_contributor(analyze([typo, right]))

    assert len(merged) == 1
    assert "1 tsp coriander powder" in [i["raw_text"] for i in merged[0]["ingredients"]]
    assert "variations" not in merged[0]


def test_misspelled_title_keeps_correct_title():
    typo = make_recipe("Zhuccini Lasagne", OATS, OATS_STEPS, "a.txt")
    right = make_recipe("Zucchini Lasagne", OATS, OATS_STEPS, "b.txt")
    merged = consolidated_with_contributor(analyze([typo, right]))

    assert [r["title"] for r in merged] == ["Zucchini Lasagne"]


def test_real_word_difference_stays_in_review():
    # "will" and "with" are both real words: can't tell which is right.
    a = make_recipe("Oat Bake", OATS, [*OATS_STEPS, STIR.replace("with", "will")], "a.txt")
    b = make_recipe("Oat Bake", OATS, [*OATS_STEPS, STIR], "b.odt")
    analysis = analyze([a, b])

    assert pair_categories(analysis) == [AMBIGUOUS]
    assert len(consolidated_with_contributor(analysis)) == 2


def test_typos_in_both_copies_stay_in_review():
    a = make_recipe("Oat Bake", OATS, [*OATS_STEPS, STIR.replace("together", "togwther")], "a")
    b = make_recipe("Oat Bake", OATS, [*OATS_STEPS, STIR.replace("almond", "almnd")], "b")
    analysis = analyze([a, b])

    assert pair_categories(analysis) == [AMBIGUOUS]
    assert len(consolidated_with_contributor(analysis)) == 2


# -------------------------
# Compatible, richer copies
# -------------------------


def test_richer_copy_with_extra_note_becomes_canonical():
    base = make_recipe("Oat Bake", OATS, OATS_STEPS, "base.odt")
    rich = make_recipe("Oat Bake", OATS, [*OATS_STEPS, "Serve warm."], "rich.docx")
    analysis = analyze([base, rich])

    assert pair_categories(analysis) == [RICHER]
    merged = consolidated_with_contributor(analysis)
    assert len(merged) == 1
    assert merged[0]["source"]["file_path"] == "rich.docx"
    assert merged[0]["instructions"][-1] == "Serve warm."
    assert {s["file_path"] for s in merged[0]["sources"]} == {"base.odt", "rich.docx"}
    assert "variations" not in merged[0]


def test_richer_copy_unclear_ingredient_becomes_labeled_variation():
    base = make_recipe("Oat Bake", OATS, OATS_STEPS, "base.odt")
    rich = make_recipe("Oat Bake", [*OATS, "1/2 cup raisins"], OATS_STEPS, "rich.docx")
    merged = consolidated_with_contributor(analyze([base, rich]))

    assert len(merged) == 1
    names = [ing["raw_text"] for ing in merged[0]["ingredients"]]
    assert "1/2 cup raisins" not in names
    assert merged[0]["variations"] == [
        {
            "label": "Additions in rich.docx",
            "source_file": "rich.docx",
            "ingredients": ["1/2 cup raisins"],
        }
    ]


def test_richer_copy_optional_ingredient_stays_in_ingredients():
    base = make_recipe("Oat Bake", OATS, OATS_STEPS, "base.odt")
    rich = make_recipe("Oat Bake", [*OATS, "1/2 cup raisins (optional)"], OATS_STEPS, "rich.docx")
    merged = consolidated_with_contributor(analyze([base, rich]))

    names = [ing["raw_text"] for ing in merged[0]["ingredients"]]
    assert "1/2 cup raisins (optional)" in names
    assert "variations" not in merged[0]


def test_copy_with_much_more_text_is_not_treated_as_richer():
    # Another recipe running into the block is not an improvement.
    base = make_recipe("Oat Bake", OATS, OATS_STEPS, "base.odt")
    extra = ["Cream Of Vegetable Soup: simmer broth, onions and vegetables, then blend."] * 4
    bloated = make_recipe("Oat Bake", OATS, [*OATS_STEPS, *extra], "bloated.docx")
    analysis = analyze([base, bloated])

    assert pair_categories(analysis) == [AMBIGUOUS]
    assert len(consolidated_with_contributor(analysis)) == 2


def test_conflicting_quantities_are_flagged_not_merged():
    a = make_recipe("Oat Bake", OATS, OATS_STEPS, "a.odt")
    b = make_recipe(
        "Oat Bake", ["1 cup oats", "1 Tbsp honey", "2 cups water", "1/4 tsp salt"], OATS_STEPS
    )
    analysis = analyze([a, b])

    assert pair_categories(analysis) == [AMBIGUOUS]
    assert analysis.pairs[0][2].near_identical is False  # 3 of 5 distinct lines shared
    assert len(consolidated_with_contributor(analysis)) == 2


def test_richer_copies_that_conflict_with_each_other_go_to_review():
    base = make_recipe("Oat Bake", OATS, OATS_STEPS, "base.odt")
    nuts = make_recipe("Oat Bake", OATS, [*OATS_STEPS, "Top with walnuts."], "nuts.odt")
    fruit = make_recipe("Oat Bake", OATS, [*OATS_STEPS, "Top with berries."], "fruit.odt")
    analysis = analyze([base, nuts, fruit])

    assert analysis.clusters == []
    assert analysis.review_clusters == [[0, 1, 2]]
    assert len(consolidated_with_contributor(analysis)) == 3


def test_junk_canonical_title_borrows_a_real_title():
    base = make_recipe("Oat Bake", OATS, OATS_STEPS, "base.odt")
    rich = make_recipe("Main Preparation:", OATS, [*OATS_STEPS, "Serve warm."], "rich.pdf")
    merged = consolidated_with_contributor(analyze([base, rich]))

    assert len(merged) == 1
    assert merged[0]["title"] == "Oat Bake"


# -------------------------
# Dietary adaptations
# -------------------------


def test_dietary_adaptation_is_kept_separate_and_searchable():
    plain = make_recipe("Muffins", ["2 eggs", *OATS], OATS_STEPS, "plain.odt")
    adapted = make_recipe(
        "Muffins",
        ["2 eggs", *OATS],
        [*OATS_STEPS, "For egg-free version: use 2 flax eggs instead of the eggs."],
        "adapted.odt",
    )
    analysis = analyze([plain, adapted])

    assert pair_categories(analysis) == [ADAPTATION]
    merged = {r["source"]["file_path"]: r for r in consolidated_with_contributor(analysis)}
    assert len(merged) == 2
    assert "egg-free" in merged["adapted.odt"]["tags"]
    assert merged["adapted.odt"]["adaptations"][0]["tag"] == "egg-free"
    assert "egg-free" not in merged["plain.odt"]["tags"]


# -------------------------
# Materially different and ambiguous
# -------------------------


def test_same_name_different_recipe_is_kept_separate():
    a = make_recipe(
        "Granola",
        ["3 cups rolled oats", "1/2 cup maple syrup", "1/2 cup pecans"],
        [
            "Toss the oats with maple syrup and pecans, spread on a tray and bake for 40 minutes.",
            "Stir every ten minutes so the edges do not burn.",
        ],
        "a.odt",
    )
    b = make_recipe(
        "Granola",
        ["2 cups puffed amaranth", "1 cup coconut flakes", "3 Tbsp coconut oil", "1 banana"],
        [
            "Melt the coconut oil, mash in the banana, fold through amaranth and coconut.",
            "Press into a lined pan and chill overnight before cutting into clusters.",
        ],
        "b.odt",
    )
    analysis = analyze([a, b])

    assert pair_categories(analysis) == [DIFFERENT]
    assert len(consolidated_with_contributor(analysis)) == 2


def _numbered(*recipes):
    for recipe in recipes:
        recipe["title"] = "Tortilla Soup"
    number_same_name_recipes(list(recipes))
    return [recipe["title"] for recipe in recipes]


def _soup(file_path, steps):
    return {
        "title": "Tortilla Soup",
        "meal_type": "Main Dishes",
        "ingredients": [{"name": "beans"}],
        "instructions": ["Cook."] * steps,
        "source": {"file_path": file_path},
    }


def test_same_name_recipes_are_numbered_by_source_file_not_size():
    canned = _soup("Main Dishes/TortillaSoup.odt", steps=5)
    dried = _soup("Main Dishes/TortillaSoup2.odt", steps=9)

    # Regression: the fuller copy used to keep the plain name, so trimming a
    # recipe swapped the names and a menu silently got the other soup.
    assert _numbered(dried, canned) == ["Tortilla Soup 2", "Tortilla Soup"]
    canned["instructions"] = ["Cook."] * 20
    assert _numbered(dried, canned) == ["Tortilla Soup 2", "Tortilla Soup"]


def test_same_name_recipes_from_one_file_keep_reading_order():
    first, second = _soup("Soups.odt", steps=1), _soup("Soups.odt", steps=9)

    assert _numbered(first, second) == ["Tortilla Soup", "Tortilla Soup 2"]


def test_different_titles_with_same_ingredients_are_flagged():
    a = make_recipe("Oat Bake", OATS, OATS_STEPS, "a.odt")
    b = make_recipe("Breakfast Squares", OATS, ["Combine everything and bake."], "b.odt")
    analysis = analyze([a, b])

    assert pair_categories(analysis) == [AMBIGUOUS]
    assert len(consolidated_with_contributor(analysis)) == 2


# -------------------------
# Numbering, sections and review list
# -------------------------


def test_different_recipes_with_one_name_are_numbered():
    # From the 2026-12-09 review: "Kitchiri, Kitchiri 2, ... Kitchiri (Lentil Stew) 4".
    full = make_recipe("Kitchiri", OATS, [*OATS_STEPS, "Serve."], "a.txt")
    short = make_recipe("Kitchiri", ["2 cups rice", "1 cup mung dal"], ["Cook."], "b.txt")
    stew = make_recipe("Kitchiri (Lentil Stew)", ["1 cup lentils", "4 cups water"], [], "c.txt")
    taken = make_recipe("Kitchiri 2", ["1 cup quinoa", "2 cups water"], ["Simmer."], "d.txt")
    hidden = make_recipe("Kitchiri", ["1 cup barley", "3 cups water"], ["Boil."], "e.txt")
    hidden["meal_type"] = "Testing"
    elsewhere = make_recipe("Kitchiri", ["1 cup millet", "5 cups water"], ["Stew."], "f.txt")
    elsewhere["meal_type"] = "Recipe Book 3"
    recipes = [full, short, stew, taken, hidden, elsewhere]
    titles = [
        r["title"]
        for r in consolidated_with_contributor(analyze(recipes), hidden=frozenset({"Testing"}))
    ]

    assert sorted(titles) == [
        "Kitchiri",
        "Kitchiri",  # the hidden one: not listed, so not numbered
        "Kitchiri",  # another section: numbers count within a section
        "Kitchiri (Lentil Stew) 4",
        "Kitchiri 2",
        "Kitchiri 3",
    ]


def test_record_from_a_hidden_folder_takes_a_listed_section():
    backup = make_recipe("Oat Bake", OATS, OATS_STEPS, "Recipes/Backups/a.txt")
    backup["meal_type"] = "Backups"
    listed = make_recipe("Oat Bake", OATS, OATS_STEPS, "Recipes/Breakfasts/a.txt")
    listed["meal_type"] = "Breakfasts"

    merged = consolidated_with_contributor(analyze([backup, listed]), hidden=frozenset({"Backups"}))

    assert [r["meal_type"] for r in merged] == ["Breakfasts"]


def test_review_list_names_pairs_kept_separate():
    a = make_recipe("Oat Bake", OATS, OATS_STEPS, "a.txt")
    b = make_recipe("Oat Bake", ["1 cup oats", *OATS[1:]], OATS_STEPS, "b.txt")

    text = review_list_markdown(build_report(analyze([a, b]), 2, []))

    assert "### 1. Oat Bake" in text
    assert "Decision" not in text


def test_one_recipe_files_with_the_same_name_are_compared():
    a = make_recipe("Pot Roast", ["2 lb beef", "1 onion"], ["Roast it."], "Meals/PotRoast.txt")
    b = make_recipe("Sunday Dinner", ["3 lb pork", "2 carrots"], ["Braise."], "Old/PotRoast.txt")

    assert len(analyze([a, b]).pairs) == 1


def test_filename_is_ignored_for_a_file_with_several_recipes():
    soup = ["1 cup lentils", "4 cups water"]
    # One of the two recipes in Book/dinner.txt is also copied elsewhere, so
    # only the other one is compared from that file.
    copy = make_recipe("Soup", soup, ["Simmer."], "Meals/soup.txt")
    first = make_recipe("Soup", soup, ["Simmer."], "Book/dinner.txt")
    second = make_recipe("Rice", ["1 cup rice", "2 cups water"], ["Boil."], "Book/dinner.txt")
    other = make_recipe("Pie", ["3 apples", "1 crust"], ["Bake."], "Old/dinner.txt")

    assert analyze([copy, first, second, other]).pairs == []


# -------------------------
# Files on disk
# -------------------------


def write_txt(path: Path, title: str, ingredients: list[str], steps: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [title, "Ingredients", *ingredients, "Instructions", *steps]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_consolidated_recipes_are_credited_to_the_contributor(tmp_path):
    first = make_recipe("Oat Bake", OATS, OATS_STEPS, "Recipes/a.txt")
    second = make_recipe("Granola", OATS, [*OATS_STEPS, "Cool."], "Recipes/b.txt")
    analysis = analyze([first, second])

    credited = consolidate(analysis, contributor="User 2")

    assert {r["contributor"] for r in credited} == {"User 2"}


def test_a_consolidated_recipe_id_comes_from_its_source_and_title():
    first = make_recipe("Oat Bake", OATS, OATS_STEPS, "Recipes/a.txt")
    same_name = make_recipe("Oat Bake", ["1 cup rice"], ["1) Boil."], "Recipes/b.txt")

    ids = [r["id"] for r in consolidate(analyze([first, same_name]), contributor="User 1")]

    assert len(set(ids)) == 2
    assert all(i.startswith("oat-bake-") for i in ids)
    assert ids == [r["id"] for r in consolidate(analyze([first, same_name]), contributor="User 1")]


def test_two_recipes_with_one_source_and_title_still_get_different_ids():
    first = make_recipe("Notes", OATS, OATS_STEPS, "Recipes/a.txt")
    second = make_recipe("Notes", ["1 cup rice"], ["1) Boil."], "Recipes/a.txt")

    ids = [r["id"] for r in consolidate(analyze([first, second]), contributor="User 1")]

    assert len(set(ids)) == 2


def test_consolidating_twice_gives_every_recipe_the_same_id(tmp_path):
    src = tmp_path / "Recipes"
    write_txt(src / "Breakfasts" / "OatBake.txt", "Oat Bake", OATS, OATS_STEPS)
    write_txt(src / "Breakfasts" / "Granola.txt", "Granola", OATS, [*OATS_STEPS, "Cool."])

    def ids(out):
        run(src, tmp_path / "report", {".txt"}, out, contributor="User 1")
        return sorted(json.loads(p.read_text(encoding="utf-8"))["id"] for p in out.rglob("*.json"))

    assert ids(tmp_path / "out1") == ids(tmp_path / "out2")


def test_run_writes_the_contributor_on_consolidated_recipes(tmp_path):
    src = tmp_path / "Recipes"
    write_txt(src / "Breakfasts" / "OatBake.txt", "Oat Bake", OATS, OATS_STEPS)

    run(src, tmp_path / "report", {".txt"}, tmp_path / "out", contributor="User 1")

    written = [
        json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "out").rglob("*.json")
    ]
    assert [r["contributor"] for r in written] == ["User 1"]


def test_run_reports_consolidates_and_leaves_sources_untouched(tmp_path):
    src = tmp_path / "Recipes"
    write_txt(src / "Breakfasts" / "OatBake.txt", "Oat Bake", OATS, OATS_STEPS)
    write_txt(src / "Backups" / "OatBake.txt", "Oat Bake", OATS, OATS_STEPS)
    write_txt(src / "Breakfasts" / "OatBakeNotes.txt", "Oat Bake", OATS, [*OATS_STEPS, "Serve."])
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in src.rglob("*.txt")}

    report = run(src, tmp_path / "report", {".txt"}, tmp_path / "out", contributor="User 1")

    summary = report["summary"]
    assert summary["files_read"] == 3
    assert summary["exact_duplicate_groups"] == 1
    assert summary["exact_duplicate_extra_copies"] == 1
    assert summary["compatible_richer_pairs"] == 1
    assert summary["recipes_after_consolidation"] == 1
    assert (tmp_path / "report" / "dedup_report.md").exists()
    saved = json.loads((tmp_path / "report" / "dedup_report.json").read_text(encoding="utf-8"))
    assert saved["summary"]["candidate_pairs"] == 1

    written = [
        json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "out").rglob("*.json")
    ]
    assert len(written) == 1
    assert validate_recipe(written[0]) == []
    assert len(written[0]["sources"]) == 3

    after = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in src.rglob("*.txt")}
    assert after == before


def test_nutrition_is_calculated_on_the_final_record(monkeypatch):
    seen = []

    def fake_nutrition(recipe, index):
        seen.append([i["raw_text"] for i in recipe["ingredients"]])
        return {
            "status": "calculated",
            "basis": "recipe",
            "basis_label": None,
            "servings": None,
            "amounts": {},
            "method": "test",
            "excluded_ingredients": [],
            "unmatched_ingredients": [],
        }

    monkeypatch.setattr(recipe_dedup, "calculate_recipe_nutrition", fake_nutrition)
    base = make_recipe("Oat Bake", OATS, OATS_STEPS, "base.odt")
    rich = make_recipe("Oat Bake", [*OATS, "1/2 cup raisins"], OATS_STEPS, "rich.docx")
    merged = consolidated_with_contributor(analyze([base, rich]), nutrition_index={"foods": {}})

    assert merged[0]["nutrition"]["method"] == "test"
    assert seen == [OATS]  # raisins moved to a variation before nutrition ran
    assert validate_recipe(merged[0]) == []


def test_stated_nutrition_from_any_copy_is_kept_not_recalculated(monkeypatch):
    def fail(recipe, index):
        raise AssertionError("stated nutrition must not be recalculated")

    monkeypatch.setattr(recipe_dedup, "calculate_recipe_nutrition", fail)
    base = make_recipe("Oat Bake", OATS, OATS_STEPS, "base.odt")
    stated_steps = [*OATS_STEPS, "Per serving: 150 calories, 3g fat, 5g protein"]
    rich = make_recipe("Oat Bake", [*OATS, "1/2 cup raisins"], stated_steps, "rich.docx")
    assert rich["nutrition"]["status"] == "stated"

    merged = consolidated_with_contributor(analyze([base, rich]), nutrition_index={"foods": {}})

    assert merged[0]["nutrition"]["amounts"]["calories_kcal"] == 150
    assert validate_recipe(merged[0]) == []


def test_consolidated_dir_must_be_new_or_empty(tmp_path):
    (tmp_path / "existing.json").write_text("{}", encoding="utf-8")
    with pytest.raises(FileExistsError):
        write_consolidated([], tmp_path)


def test_recipe_book_recipes_take_their_category_section(tmp_path):
    src = tmp_path / "Recipes"
    book = src / "Collections" / "Recipe Book 3" / "recipes.txt"
    book.parent.mkdir(parents=True)
    book.write_text(
        "Title: Oat Bake\nCategory: Breakfast\nIngredients\n"
        + "\n".join(OATS)
        + "\nInstructions\n"
        + "\n".join(OATS_STEPS)
        + "\nTitle: Thanksgiving Menu\nCategory: Menu\nIngredients\n1 turkey\n"
        + "Instructions\nRoast it.\n",
        encoding="utf-8",
    )
    sections = SectionRules.from_config(
        {"sections": {"collections": ["Collections"], "categories": {"Breakfast": "Breakfasts"}}}
    )

    run(
        src,
        tmp_path / "report",
        {".txt"},
        tmp_path / "out",
        sections=sections,
        contributor="User 1",
    )

    written = [
        json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "out").rglob("*.json")
    ]
    assert sorted((r["title"], r["meal_type"]) for r in written) == [
        ("Oat Bake", "Breakfasts"),
        ("Thanksgiving Menu", "Collections"),  # Menu isn't mapped: not listed
    ]


def test_consolidating_without_a_contributor_is_refused(tmp_path):
    src = tmp_path / "Recipes"
    write_txt(src / "Breakfasts" / "OatBake.txt", "Oat Bake", OATS, OATS_STEPS)

    with pytest.raises(ValueError, match="contributor"):
        run(src, tmp_path / "report", {".txt"}, tmp_path / "out")

    assert not (tmp_path / "out").exists()


def test_a_report_alone_needs_no_contributor(tmp_path):
    src = tmp_path / "Recipes"
    write_txt(src / "Breakfasts" / "OatBake.txt", "Oat Bake", OATS, OATS_STEPS)

    report = run(src, tmp_path / "report", {".txt"})

    assert report["summary"]["files_read"] == 1
