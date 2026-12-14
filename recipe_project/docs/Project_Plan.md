# Recipe Project — Plan

The plan for the family recipe project: what each step delivers, in order.
Progress, decisions and bugs are recorded in [Plan_Log.md](Plan_Log.md); hosting
and security details are in [recipe_app_aws_hosting_plan.md](recipe_app_aws_hosting_plan.md);
how code is written and checked is in [CODE_STANDARDS.md](CODE_STANDARDS.md).
Each step is usually one pull request.

## Roadmap

| Step | Name | What it delivers |
|---|---|---|
| 1 | Recipe import and browsing | Recipe files (Word, ODT, PDF, text, photos of recipe text) read into one cleaned, de-duplicated collection of recipe JSON; a local web app to browse it |
| 2 | Ingredients and nutrition | Ingredient amounts and units understood; nutrition shown only when stated in the recipe or calculable for every ingredient, otherwise "not available" |
| 3 | Menu documents | A printable document from a menu file (menu, scaled recipes, grocery list by store section) or from one recipe (recipe and its grocery list) |
| 4 | Family app online | The app hosted for the family by Christmas 2026: personal sign-in, private or family sharing, adding recipes from a phone photo, editing, diet filters and fridge search |
| 5 | Menus in the app | Choosing a menu's recipes in the app and downloading its document; menus by day and meal |
| 6 | Recipe data cleanup | User 3's collection made consistent: serving counts, one recipe per dish, no junk titles or ingredients |
| 7 | Later | Features after the family is using the app (listed below) |

## 1. Recipe import and browsing

`recipe_ingest.py` reads the source folder (`.doc`, `.docx`, `.odt`, `.pdf`,
`.txt`, and photos of recipe text through OCR) without changing it, splits files
into recipes and writes one JSON file per recipe, validated against
`recipe_schema.json`. `recipe_dedup.py` finds copies of the same recipe and
builds one consolidated folder; `import_recipes_to_db.py` loads it into SQLite,
and `webapp.py` browses it locally (read-only). Not read yet: `.htm`/`.html`
and `.rtf` files.

## 2. Ingredients and nutrition

Ingredient lines are parsed into amount, unit, name and preparation notes.
Each recipe has a nutrition record: stated in the recipe, calculated from USDA
FoodData Central when every counted ingredient is known (per serving, or per
recipe when servings are missing), or unavailable. `nutrition_review.py` lists
the ingredients that block a calculation; reviewed matches live in
`config/food_aliases.yaml` and researched foods in `config/food_addendum.yaml`.

## 3. Menu documents

`generate_meal_plan.py` makes an ODT from a menu file or from one recipe (see
`code/README.md`):

- Menu lines are read: "(already have)" adds nothing, a recipe adds its page
  and ingredients, anything else is a grocery item (per serving, or bought
  once).
- Recipes are found by title and scaled to the servings asked for.
- The grocery list is sorted by store section from `config/grocery_sections.yaml`
  (one global map, with an optional personal file), then by ingredient.

Not planned: batch-prep or daily-assembly schedules, which need judgment the
program doesn't have.

## 4. Family app online (Christmas 2026)

The family should be able to use the app on their phones and laptops by
December 24. Two users define what "working" means (User 3 owns the existing
collection):

- **User 1** takes a photo of a recipe on their phone (or picks one they
  took), uploads it, corrects it, and shares it.
- **User 2** searches the shared recipes for something to make with what's in
  the fridge, quick and vegetarian. Their profile says they only want
  vegetarian food, so recipes with meat or fish never appear for them.

**Sign-in.** Each person has their own account, through Amazon Cognito (Google
sign-in plus email), with an approved-user list, as in the hosting plan.
Sharing and profiles need to know who each person is, so a shared family
password isn't enough.

**Sharing.** Every recipe has an owner and a sharing setting the owner changes
in the app:

- `private`: only the owner sees it.
- `family`: everyone signed in sees it.

A new upload starts `private`, as a draft, so its owner can correct it and add
notes before anyone sees it. User 3's imported collection also starts
`private`; they share recipes one at a time or in bulk. Sharing with chosen people only is
in step 7.

**Adding a recipe from a photo.** Upload from the phone's browser → OCR (the
existing Tesseract reader in `recipe_ingest.py`) → parsed into a private draft
→ edit form (title, ingredients, steps, notes, servings, tags) → share. OCR of
phone photos can be rough; the edit form is the fallback, so a bad read never
blocks anyone. A one-page "How to add and share a recipe" help page in the app.

**Tags, filters and search.**

- Diet tags: `dietary_rules.infer_dietary_tags` (today vegetarian, dairy-free,
  gluten-free) gains egg-free, vegan and keto (from a stated tag, or net carbs
  per serving when nutrition is known). Tags are keyword guesses, so the owner
  can correct them.
- Profile: each person saves diet filters (User 2: vegetarian). Recipes that
  don't match are hidden from them everywhere.
- Quick: a filter on total time. Most recipes have no time yet, so they don't
  show up under Quick until one is added in the edit form.
- Usual pantry: each person keeps a `usual_pantry` list in their profile (salt,
  oil, onions…).
- Fridge search: enter what's in the fridge; the usual pantry is added
  automatically. Recipes are ranked by how few ingredients are missing; "I have
  everything" shows only recipes with none missing. To-taste and optional
  items and water never count as missing.

**Fix first: the database must be safe to build on.** These are harmless while
the database is rebuilt from the recipe files, and stop being harmless once it
holds edits and uploads:

- A SQLite connection can be opened on one thread and used or closed on
  another (`webapp.get_db`).
- Consolidation gives every recipe a new random id on each run, so a record
  can't be followed from one rebuild to the next.
- After a recipe is updated, its old content hash stays in use and, in the
  database import, its new one isn't recorded. A different recipe can then be
  skipped or overwrite it (`import_json_recipes`, `process_recipe_dir`).

**Schedule** (tight):

| Dates | Work |
|---|---|
| Dec 13–14 | Finish step 3; open the nutrition and menu PRs; register the domain and start the Cognito and Lightsail setup (they take time to become active) |
| Dec 15–16 | Users, ownership, sign-in, approved-user list |
| Dec 17 | Sharing settings and the edit form |
| Dec 18–19 | Photo upload → OCR → draft; help page |
| Dec 20 | Diet tags, profile (diet filters, usual pantry), fridge search, Quick |
| Dec 21 | Deploy: Nginx, HTTPS, backups, the hosting plan's security checklist |
| Dec 22 | User 1 tests it; fixes |
| Dec 23–24 | Invite the family |

**If it slips**, drop these first, in this order: the Quick filter; Google
sign-in (email only); storing photos in S3 (keep them on the server's disk);
ranking in fridge search (a plain ingredient match).

## 5. Menus in the app

- Choose a menu's recipes and lines in the app, and download its document,
  instead of writing a JSON menu file.
- Menus by day and meal ("Monday Breakfast", "Monday Lunch", …), each meal with
  its own servings, so the grocery list adds up correctly; a recipe used in
  several meals printed once, scaled to the total.
- Meal plans as their own kind of page (a week of meals linking to recipes), so
  the `Menus` folder can be shown.

## 6. Recipe data cleanup

Mostly User 3's work on their own collection, with tools where they help (details
in the Plan_Log follow-up lists):

- Serving counts for the recipes that have none (most of them), so they can be
  scaled without an override.
- One recipe per dish: merge numbered versions such as "Tortilla Soup" and
  "Tortilla Soup 2" by hand, with the differences as variations.
- Junk titles and ingredients (page headers, comment-form text, plan headings),
  recipe-book recipes without a section.
- Duplicates the tool can't decide (listed in `review_list.md`): fixed by editing
  the source files; there is no manual override.
- Word tables with ingredients and steps side by side are read row by row, so
  the two columns come out mixed.
- A recipe with no headings that is followed by a "Title:" line is merged into
  that next recipe.
- Reading `.htm`/`.html` and `.rtf` files.

## 7. Later

- Sharing with chosen people only (a third sharing setting).
- Save a copy of someone else's recipe as your own.
- Dish photos shown with recipes.
- PDF and ZIP exports.
- Install on the phone's home screen (a PWA).
- Menu suggestions from tags and nutrition, and nutrition for a whole plan.
- Automatic checks on every push (CI).
