# Draft pull request: Honest nutrition information

This PR makes recipe pages show nutrition only when it can be trusted:

- Nutrition **stated in the original recipe** (including photographed/OCR'd
  recipes) is read, kept as given, and shown with the recipe's own label
  ("per serving (2 pancakes)").
- Otherwise nutrition is **calculated** from USDA FoodData Central, only when
  every counted ingredient is known, and labeled per serving, or per recipe
  when the recipe gives no servings.
- Otherwise the page says **"Nutrition information not available."** An
  unknown amount or food is never counted as zero, and partial totals are
  never shown.

A side effect is clearer parsing of ingredient amounts and units.

## What changed, by phase

| Phase | What | Commits |
|---|---|---|
| 1 | Nutrition stated in the recipe is read and shown, labeled as given | 0269802, 326d772 |
| 2 | Calculated nutrition is all-or-nothing, labeled per serving or per recipe; "Nutrition information not available" otherwise | 0269802 |
| 3 | Ingredient parsing fixed: mixed numbers, units, headings, debris | f5fd419, df6b3a0 |
| 4 | Units converted to grams from USDA portions, "to taste" handled | 3ccf058 |
| 5 | Reviewed aliases, strict matching, review report, researched addendum | 3fa294a, d596408, 93b2743 |
| 6 | Real run: re-ingest, USDA cache rebuild, app database re-import, spot-checks, docs; fixes found by the run (two ingredients on one line split apart, flaxseed labels, piece sizes like "cut into 1-inch cubes") | 999b154, bd94963, _next two commits_ |

## Nutrients shown

Calories, carbohydrates, protein, fat, fiber, sugar alcohols, net carbs
(carbohydrates − fiber − sugar alcohols), saturated fat and sodium.

## How a food is found

1. A reviewed alias in `code/food_aliases.yaml` (pinned to one USDA or
   addendum food), else
2. an exact name match against USDA SR Legacy and Foundation foods.

Anything else is unknown and listed in the review report
(`code/nutrition_review.py` → `data/nutrition_review.md`, gitignored).
There is no closest-sounding match and no water-density guess for volumes.

`code/food_addendum.yaml` holds foods that USDA SR Legacy/Foundation lacks
or that the recipes use by brand (Bragg nutritional yeast and liquid aminos,
Stubb's liquid smoke, MTR sambar powder, Swad tamarind, Tempt hemp milk, dals,
ghee, paneer and others). Every entry names its source; a nutrient the source doesn't report
is `null`, never a guess, and a recipe using that food shows that nutrient as
unknown.

## Results on the real collection (2026-12-11)

| Nutrition | All 669 recipes | Shown in the app (423) |
|---|---|---|
| Stated in the recipe | 15 | 7 |
| Calculated per serving | 3 | 0 |
| Calculated per recipe (no servings given) | 20 | 15 |
| Not available | 631 | 401 |

The 246 recipes not in the app are in hidden sections (Menus, Collections,
To Try, Testing and others), as before. All three calculated recipes
with servings are in Menus (Simple Roasted Potatoes, Smoky Tempeh, a meal
plan), so the per-serving label is covered by tests rather than by a
visible page.

Spot-checked pages: Keto Chocolate Eclairs and Apple Cinnamon Pancakes
(stated, with the recipe's serving label), Yogurt (stated, no serving size),
Tamarind Chutney (calculated per recipe, optional chili and garam masala
listed as not included), Apple Pie Moonshine (not available).

## Known limits

- Most recipes still show "not available". 83 are missing only one
  ingredient. The largest remaining gaps are portion weights for foods
  that already match (almond flour, cashews and shredded coconut by the
  cup, chia by the tablespoon); a follow-up PR can close them the same way.
- Keto Chocolate Eclairs: a PDF page footer interrupts the fiber line, so
  fiber isn't read (nothing wrong is shown).
- Recipe-splitting issues noted in `docs/Plan_Log.md` are not part of this
  PR; some of them put meal-plan or other-recipe nutrition on the wrong page
  in hidden sections (Menus "Salt", "Lasagna" in To Try).

## Verification

Latest local checks on `feat/nutrition-info`:

- `.venv\Scripts\python -m pytest`: 481 passed; 86.72% coverage (75% floor).
- `.venv\Scripts\python -m ruff check code tests`: passed.
- `.venv\Scripts\python -m ruff format --check code tests`: passed.
- `.venv\Scripts\python -m ty check`: passed.

## Pre-PR checklist

- [x] Ruff check passes.
- [x] Ruff formatting check passes.
- [x] `ty` check passes.
- [x] Test coverage is above 75%.
- [x] No real recipe collection files, USDA data files or credentials are
  included.
- [x] No local paths in committed code or config.
- [x] Phase 6 real run done and spot-checked in the app.
- [x] `docs/Plan_Log.md` and `code/Project_Plan.md` updated.
- [x] `git diff --check` passes.
