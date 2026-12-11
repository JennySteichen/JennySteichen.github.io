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
| 5 | Reviewed aliases, strict matching, review report, researched addendum | 3fa294a, d596408, _next commit_ |
| 6 | Real run: re-ingest, USDA cache rebuild, app database re-import, spot-checks, docs | _in progress_ |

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

## Known limits

- Most recipes will still show "not available" (in the latest review, 23
  of 681 calculate). The largest remaining gaps are portion weights for
  foods that already match (almond flour, cashews and shredded coconut by
  the cup, chia by the tablespoon), and a follow-up PR can close them the
  same way.
- Recipe-splitting issues noted in `docs/Plan_Log.md` are not part of this PR.

## Verification

Latest local checks on `feat/nutrition-info`:

- `.venv\Scripts\python -m pytest`: 444 passed; 86.42% coverage (75% floor).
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
- [ ] Phase 6 real run done and spot-checked in the app.
- [ ] `docs/Plan_Log.md` and `code/Project_Plan.md` updated.
- [ ] `git diff --check` passes.
