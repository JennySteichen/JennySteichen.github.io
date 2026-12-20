# Recipe Project

Local tools for ingesting recipe files, reviewing and consolidating duplicate
recipes, and browsing the resulting collection.

## Current capabilities

- Read recipe formats enabled in `config/config.yaml`.
- Parse one or more recipes per source file, normalize ingredients, infer
  dietary tags, and validate recipe JSON against `src/astras_recipe_app/recipe_schema.json`.
- Show nutrition only when it is stated in the recipe or can be calculated
  from the local USDA FoodData Central index for every counted ingredient;
  otherwise the recipe says nutrition information is not available.
- Compare recipes across supported local files, report likely duplicates, and
  merge the confident matches automatically while preserving source references.
- Import recipe JSON into SQLite and browse recipe lists and details with a
  read-only local FastAPI application.
- Export a menu, or a single recipe, to ODT: scaled recipes and a two-column
  grocery list sorted by store section.

See [Project_Plan.md](docs/Project_Plan.md) for the roadmap and
[Plan_Log.md](docs/Plan_Log.md) for implementation status and known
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

Run from `recipe_project/`, with Python 3.14 or newer:

- Create the environment: `python -m venv .venv`
- Install the project and its development tools:
  `.venv\Scripts\python -m pip install -e ".[dev]"`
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

Scripts find `config/config.yaml` on their own; `--config` chooses another file. Where the program
writes is set under `paths` in `config.yaml`, not in the code: `log_file` (leave it out to log to
the console only), `meal_plan_dir`, `nutrition_review_file`, `html_dir` and `webapp_db`, each
relative to the `config/` folder. `config.example.yaml` has all of them.

Nutrition uses two settings together. `paths.nutritional_db_dir` is the USDA FoodData Central
download (the original data, a few GB), and `paths.nutrition_index_cache` is where the program
stores the small index it builds from it, so the slow build happens once. If you set the folder,
you must set the cache too, and every command stops with a message if you don't. With neither set,
nutrition is skipped with a warning. With only the cache set, an index that was already built is
used.

Set `contributor` in `config.yaml` to the name credited on the recipes you ingest or consolidate.
If it is missing, the command asks for a name and uses it for that run only; with no terminal to
ask on, it stops with an error. A recipe that is already ingested and unchanged keeps its old
contributor.

The only location the code works out for itself is where `config.yaml` is: the file named by the
environment variable `ASTRAS_RECIPE_CONFIG` when it is set, otherwise `config/config.yaml` next to
`src/`. The default is right for the editable install above. If you install the project another
way (a regular `pip install`), set `ASTRAS_RECIPE_CONFIG` to the full path of your `config.yaml`;
every other folder comes from that file. Two things are found by fixed name instead:

- **The reviewed data files** `food_aliases.yaml`, `food_addendum.yaml` and
  `grocery_sections.yaml` are expected in the same folder as `config.yaml`, under exactly those
  names (they rarely change, so they are not settings). A command that needs one that is missing
  stops with a message naming it, instead of quietly losing every reviewed match. If your
  `config.yaml` is somewhere else, copy the three files beside it.
- **`.env`** is read from the folder that holds the `config/` folder, next to it. For a config file
  kept elsewhere, put `config.yaml` in a folder and `.env` beside that folder, or set real
  environment variables, which `.env` only supplements.

## Ingest recipes

From `recipe_project/`, read the recipe files in `RECIPE_DIR` into recipe JSON in
`JSON_RECIPE_DIR`:

```powershell
.venv\Scripts\python -m astras_recipe_app.recipe_ingest
```

`--recipe_dir` and `--json_recipe_dir` override the two folders, and `--config` chooses another
config file. Source files are only read. Running it again updates, moves or skips recipes it has
already written instead of duplicating them. To clean up a whole collection of copies, use the
next section.

## Duplicates and rebuilding

From `recipe_project/`:

```powershell
.venv\Scripts\python -m astras_recipe_app.recipe_dedup --report_dir <dir> --consolidated_dir <new empty dir>
```

Identical copies, richer copies and spelling variants are merged automatically
([the policy](docs/LOCAL_RECIPE_FILE_DEDUPLICATION_POLICY.md)). Everything
else is kept apart and listed in `review_list.md`. There is no override: to
change a result, edit the source files and run again.

After changing source files, food aliases or researched foods, rebuild into a
new empty folder and load it with `import_recipes_to_db.py --reset`. Updating an
existing folder or database in place can keep old calculated nutrition and old
content hashes.

## Menu and recipe documents (ODT)

`generate_meal_plan.py` makes a printable document from a menu file or from one
recipe. Run it from `recipe_project/` with `config/config.yaml` configured.

### One recipe

```powershell
.venv\Scripts\python -m astras_recipe_app.generate_meal_plan --recipe "Black Soybean Fudge Brownies" --servings 24
```

The document is the scaled recipe, then its grocery list on a new page. There
is no menu page.

- `--servings N` scales the recipe to N servings. Without it, the recipe's own
  yield is used.
- A recipe that doesn't say how many servings it makes is printed as written
  ("Amounts as written"). To scale it, also give `--recipe-yield N`, the
  number of servings it makes.
- `"Title [Section]"` chooses between recipes with the same title (see below).

### A menu

Write the menu as a JSON file:

```json
{
  "duration_days": 7,
  "target_servings": 10,
  "menu": {
    "Breakfast": [
      "Seedy granola (already have)",
      "1/3 cup raspberries per serving",
      "1 cup unsweetened almond milk per serving"
    ],
    "Lunch": ["Four small zucchini chickpea crepes", "Cilantro Chutney 2"],
    "Dinner": ["Tortilla soup", "2 limes"]
  },
  "recipes": ["Chickpea Crepes 2", "Cilantro Chutney 2", "Tortilla Soup 2"],
  "recipe_links": {
    "Four small zucchini chickpea crepes": "Chickpea Crepes 2",
    "Tortilla soup": "Tortilla Soup 2"
  },
  "serving_overrides": {"Tortilla Soup 2": 6},
  "yield_override_notes": {"Tortilla Soup 2": "estimated from the recipe's nutrition note"}
}
```

- `menu`: the text printed on page one, by meal. Every line is one of:
  - **already have**: a line marked `(already have)` or `(have)` is printed on
    the menu and adds nothing to the grocery list. If it is linked to a
    recipe, that recipe gets no page, and it need not be listed under
    `recipes`.
  - **a recipe**: a line linked under `recipe_links`, or a line that is a
    title listed under `recipes` ("Cilantro Chutney 2" above), gets a recipe
    page, and its ingredients go on the grocery list. On the menu page it
    links to the recipe.
  - **a grocery item**: any other line. `1/3 cup raspberries per serving`
    (or `per person`) is multiplied by `target_servings`; `2 limes` is bought
    once, as written. A line without an amount is listed as written, with a
    warning in case it was meant to be a recipe.
- `recipes`: the recipes to look up, by title.
- `recipe_links`: menu line → recipe, for lines worded differently from the
  title.
- `target_servings`: every recipe is scaled to this many servings.
  `duration_days` is optional and is printed on page one when given.
- `serving_overrides`: how many servings a recipe makes, for one that doesn't
  say; `yield_override_notes` explains the number, printed beside the scale
  factor.

`additional_groceries` and `grocery_sections` are no longer used in a menu: a
menu that has them is refused with a message. Write extra groceries as menu
lines, and set store sections in `config/grocery_sections.yaml`.

```powershell
.venv\Scripts\python -m astras_recipe_app.generate_meal_plan --manifest path\to\menu.json
```

The document has three parts: the menu on page one, the scaled recipes from
page two, and the grocery list on a new page. A menu with a single line that
is a recipe gets the one-recipe layout instead. Each recipe shows its original
yield, planned yield and scale factor, and notes amounts left as written. Recipes
keep exact amounts (1/4 onion); the grocery list adds each count up and rounds
the total up to whole items. Cooking times
are not scaled. Recipe sections such as cooking notes and serving suggestions
are shown as notes, not numbered steps.

### Recipe titles

Titles match ignoring capital letters and extra spaces, so a menu keeps working
after the recipe folder is rebuilt (recipe IDs change then; titles don't).
When a title matches more than one recipe, the exporter warns, lists the
sections it found, and uses the copy in a section the app shows (hidden
sections such as Testing or Menus come last). To choose a copy, add its section
in square brackets: `"Chickpea Crepes [Breakfasts]"`. Different recipes with
the same name in one section are numbered by source file ("Tortilla Soup",
"Tortilla Soup 2"), so the numbers don't change when a recipe is edited; the
exporter warns when a chosen recipe has numbered siblings, so you can check the
version.

### The grocery list

- Items are grouped by store section, in the order of
  `config/grocery_sections.yaml`: Produce, Refrigerated & Dairy, Frozen,
  Grains & Dried Beans, Canned & Jarred, Baking, Spices, Nuts & Seeds,
  Oils & Condiments, then Other.
- That file lists ingredient words for each section. The longest word found in
  an ingredient decides ("garlic powder" is Spices, "garlic" is Produce);
  "canned", "frozen" and can or jar sizes decide first. To change sections for
  yourself, make your own file with only the words you want to move or add,
  and set `paths.grocery_sections` in `config/config.yaml` to it. The exporter
  names the ingredients that matched no word; they are listed under Other.
- Within a section, items are sorted by ingredient, so every line for the same
  food is together. Words such as "unsweetened" are skipped for sorting.
- The ingredient comes first, then how it is prepared: `pecans, chopped`.
- Amounts in the same unit are added up. Units are never converted, and a line
  without an amount is never added into one with an amount: `avocado, sliced
  (optional, to taste)` is listed next to `2 1/2 avocados`. Tap water is left
  out.
- The list is printed in two columns that read top to bottom, then left to
  right.

Output goes to `paths.meal_plan_dir` (`data/meal_plans/` in the example config): `YYYYMMDDMealPlan.odt` for a menu, or the
date and recipe title for one recipe (`20261213BlackSoybeanFudgeBrownies.odt`).
Use `--output path\to\file.odt` to choose another path. Existing files are
never overwritten. Text is 12 pt or larger.

## Logging

Operational messages use Python's standard `logging` module. The configured
`logging.level` controls the minimum severity; messages are written to the
console and, when `paths.log_file` is set (`data/logs/recipe_project.log` in the example
config), to a rotating local log (5 MiB per file, with three backups). The `data/` directory
is gitignored. Logs can
include local file paths, so keep them local and do not commit them.

## Tests and checks

Run from `recipe_project/`. Standards:
[docs/CODE_STANDARDS.md](docs/CODE_STANDARDS.md). How to work on the project:
[CONTRIBUTING.md](docs/CONTRIBUTING.md).

```powershell
.venv\Scripts\python -m pytest
.venv\Scripts\python -m ruff check code tests
.venv\Scripts\python -m ruff format --check code tests
.venv\Scripts\python -m ty check
```

## Run locally

From `recipe_project/`, with the project environment and local config set:

```powershell
.venv\Scripts\python -m uvicorn astras_recipe_app.webapp:app --reload --host 127.0.0.1
```

Open `http://localhost:8000/`. `auth.mode` in `config.yaml` says how people sign in, and the
app doesn't start without it:

- `dev`: pick a user from a list, with no password. Only for your own computer; the app refuses
  to start with it when `APP_BASE_URL` or `TRUSTED_CLIENT_IP_HEADER` is a server's.
- `cognito`: the real sign-in. It needs the Cognito settings in `.env` (see `.env.example`). A
  new person waits until an admin runs `manage_users approve`; someone who already has recipes
  here gets them with `manage_users link`.
