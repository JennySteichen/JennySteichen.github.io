# Recipe Project

Local tools for ingesting recipe files, reviewing and consolidating duplicate
recipes, and browsing the resulting collection.

## Current capabilities

- Read recipe formats enabled in `code/config.yaml`.
- Parse one or more recipes per source file, normalize ingredients, infer
  dietary tags, and validate recipe JSON against `code/recipe_schema.json`.
- Calculate preliminary per-serving nutrition estimates from the local USDA
  FoodData Central index. Ingredient matching and quantity conversion are
  incomplete, so the results are not yet reliable enough for menu planning.
- Compare recipes across supported local files, report likely duplicates, and
  consolidate approved matches while preserving source references.
- Import recipe JSON into SQLite and browse recipe lists and details with a
  read-only local FastAPI application.
- Export a user-selected menu manifest to ODT with a shared serving target,
  scaled recipes, supplied prep notes, and a two-column aggregated grocery list.

See [Plan_Log.md](../docs/Plan_Log.md) for implementation status and known
limitations.

## Not included yet

- HTML/RTF ingestion, automatic menu creation or recommendations, automated
  batch-prep scheduling, PDF export, or a family-facing release.
- Authentication, recipe editing, uploads, or sharing in the web app.
- Public hosting. The unauthenticated web app is local-only; keep it bound to
  `127.0.0.1`.
- Reliable nutrition totals for all recipes. Ingredient matching, quantities,
  units, and serving counts still need quality improvements.

## Setup

Run from `recipe_project/`:

- Create the environment: `python -m venv .venv`
- Install runtime and development tools:
  `.venv\Scripts\python -m pip install -r requirements-dev.txt`
- Copy `config/config.example.yaml` to `config/config.yaml`.
- Copy `.env.example` to `.env`, then set `RECIPE_DIR` and `JSON_RECIPE_DIR`
  to local directories. Set `LIBREOFFICE_PATH` and `TESSERACT_PATH` if those
  programs are installed.

`config/config.yaml` and `.env` are local-only and must not be committed.

All configuration is in `recipe_project/config/`:

| File | What it holds |
|---|---|
| `config.yaml` | your local settings: folders, hidden sections (copy of `config.example.yaml`) |
| `grocery_sections.yaml` | ingredient words for each store section on grocery lists |
| `food_aliases.yaml` | reviewed matches of ingredient names to USDA foods |
| `food_addendum.yaml` | nutrition for foods USDA doesn't have, with sources |

Scripts find `config/config.yaml` on their own; `--config` chooses another file.

## Export a selected menu as ODT

Create a JSON manifest for a menu selected outside this program. `duration_days`
and `target_servings` are independent; the target applies to every recipe in
the manifest. Each menu section is display text for the first page. `recipes`
lists the recipes by title, as they appear in the configured JSON collection.
Titles match ignoring capital letters and extra spaces, so a menu keeps working
after the recipe folder is rebuilt (recipe IDs change then; titles don't).

```json
{
  "duration_days": 7,
  "target_servings": 10,
  "menu": {
    "Breakfast": ["Morning Glory Breakfast"],
    "Lunch": ["Open-Faced Smoky Tempeh BLT", "Mediterranean Vegetable Kabobs"],
    "Snack": ["Choose one: Granny Smith apple or Keto Coconut Macaroon"],
    "Dinner": ["Lentil Cheelas"]
  },
  "recipes": ["Morning Glory Muffins", "Smoky Tempeh [Menus]"],
  "recipe_links": {
    "Morning Glory Breakfast": "Morning Glory Muffins"
  },
  "serving_overrides": {},
  "additional_groceries": [
    {
      "name": "raspberries",
      "quantity_per_serving": 0.3333333333,
      "unit": "cup",
      "category": "Produce"
    },
    {
      "name": "unsweetened almond milk",
      "quantity_per_serving": 1,
      "unit": "cup",
      "category": "Refrigerated"
    }
  ],
  "grocery_sections": {
    "Produce": ["apple", "spinach"],
    "Refrigerated": ["tempeh"]
  }
}
```

When a title matches more than one recipe, the exporter warns, lists the
sections it found, and uses the copy in a section the app shows (hidden sections
such as Testing or Menus come last). To choose a copy, add its section in square
brackets: `"Chickpea Crepes [Breakfasts]"`. Different recipes with the same
name in one section are numbered by source file ("Tortilla Soup", "Tortilla
Soup 2"), so the numbers don't change when a recipe is edited; the exporter
warns when a chosen recipe has numbered siblings, so you can check the version. `recipe_links`, `serving_overrides`
and `yield_override_notes` name recipes the same way they are written under
`recipes`.

If a selected recipe has
no usable yield, either add its original yield under `serving_overrides` (for
example, `"serving_overrides": {"Smoky Tempeh [Menus]": 8}`) or correct the recipe data
before exporting. Explain any inferred yield in `yield_override_notes` so its
assumption is printed beside the recipe scale factor. `recipe_links` maps
visible menu bullets to selected recipes;
the generated ODT links those bullets to their recipe sections. Items marked
already on hand should not be added as recipes or `additional_groceries`.
`additional_groceries` quantities are per serving and are multiplied by the
target serving count before they are combined with recipe ingredients. The
document prints the local generation date, plan duration, and shared target
servings on page one. Each recipe shows its source yield,
planned yield, scale factor, and any practical rounding or quantities left as
written. Cooking times are not scaled.

Grocery quantities combine only when normalized ingredient names and units
match; the exporter does not infer unit conversions. Assign store sections
using normalized ingredient names in `grocery_sections`; unassigned items go
under `Other`. The document has three parts: the menu on page one, the scaled
recipes from page two, and the two-column grocery list on a new page. There is
no batch-prep or daily-assembly section, since this program can't plan them.

Run from `recipe_project/` with `config/config.yaml` configured:

```powershell
.venv\Scripts\python code\generate_meal_plan.py --manifest path\to\menu.json
```

By default the ODT is written to `data/meal_plans/YYYYMMDDMealPlan.odt`. Use
`--output path\to\meal-plan.odt` to choose another path. Existing output files
are never overwritten.

The export uses indented menu and recipe lists with 12 pt or larger text.
Weekend batch prep and the grocery list each begin on a new page. Recipe
sections such as cooking notes, serving suggestions, and dietary options are
shown as unnumbered notes rather than direction steps.

## Logging

Operational messages use Python's standard `logging` module. The configured
`logging.level` controls the minimum severity; messages are written to the
console and to a rotating local log at `data/logs/recipe_project.log` (5 MiB
per file, with three backups). The `data/` directory is gitignored. Logs can
include local file paths, so keep them local and do not commit them.

## Tests and checks

Run from `recipe_project/`. Standards:
[docs/CODE_STANDARDS.md](../docs/CODE_STANDARDS.md).

```powershell
.venv\Scripts\python -m pytest
.venv\Scripts\python -m ruff check code tests
.venv\Scripts\python -m ruff format --check code tests
.venv\Scripts\python -m ty check
```

## Run locally

From `recipe_project/code/`, with the project environment and local config set:

```powershell
..\.venv\Scripts\python.exe -m uvicorn webapp:app --reload --host 127.0.0.1
```

Open `http://127.0.0.1:8000/`. The web app is read-only and unauthenticated;
do not expose it to a network or deploy it publicly.
