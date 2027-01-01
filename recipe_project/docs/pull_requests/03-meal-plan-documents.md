# Draft pull request: Menu documents

Base branch: `feat/nutrition-info` (this PR is stacked on the nutrition PR, which
is stacked on the foundation PR; merge them in that order).

This PR turns a menu, or a single recipe, into a printable ODT document
(roadmap step 3 in [`Project_Plan.md`](../Project_Plan.md)):

- **A menu** gives three parts: the menu on page one, the recipes scaled to
  the planned servings from page two, and a two-column grocery list on a new
  page.
- **One recipe** (`--recipe "Title" --servings N`) gives the scaled recipe and
  its grocery list, with no menu page.
- **The grocery list** is sorted by store section from one global file,
  `config/grocery_sections.yaml`, then by ingredient, so every line for the
  same food is together.

## What changed

| Area | What | Commits |
|---|---|---|
| Menu export | Menu file input, recipe scaling with yield overrides, ODT export with menu links, layout | 81dca8c, 5c6fd52, 7d72e9d, 763dde1, 9a2ea00 |
| Simpler document | Batch-prep and daily-assembly sections dropped: the program can't plan them | 9c25b7c |
| Recipes by title | Menus name recipes by title, not by id, so they survive a rebuild of the recipe folder; warnings for titles found more than once and for numbered versions ("Tortilla Soup 2"); `"Title [Section]"` chooses a copy | 47602af, 5972e65, 741e860 |
| Recipe titles | PDF page headers and run-together sentences are no longer read as recipe titles; same-name recipes are numbered by source file, so edits don't renumber them | 60ef554, c1bd9d1, 5972e65 |
| Menu lines | `(already have)` adds nothing (a recipe linked only from such lines gets no page); any other line that isn't a recipe is a grocery item, per serving or bought once | abc4a89 |
| One recipe | `--recipe`, `--servings`, `--recipe-yield`; a recipe without servings is printed as written | acb11df |
| Store sections | Global section file with an optional personal file; sorting by ingredient; a line without an amount is never added into one with an amount; ingredient first, then preparation (`pecans, chopped`) | 2fb5876, 8042eab |
| Configuration | All config files moved to `config/`; every script finds `config/config.yaml` from any folder | e4d178c |
| Docs | README section on menu and recipe documents; project plan moved to `docs/` with a seven-step roadmap; Plan_Log entries | e6ea1b4, fb17c50, f8aaa20 |

## Changes for existing menu files and setups

- `recipe_ids`, `additional_groceries` and `grocery_sections` are refused in
  a menu, each with a message saying what to do instead (recipes by title,
  extra groceries as menu lines, sections in `config/grocery_sections.yaml`).
- The local `config.yaml` now lives in `config/`: move it from `code/` after
  pulling. Its relative paths keep working.

## Checked on real data

- The 2026-12-11 menu, rewritten without `additional_groceries`, gave a
  word-for-word identical document before the store-section change; after
  it, the same items sorted into sections. Raspberries, almond milk, avocado
  and pumpkin seeds come from menu lines; the dishes marked "already have"
  add nothing.
- Single-recipe documents: Black Soybean Fudge Brownies scaled ×2; Tortilla
  Soup 2 as written and scaled to 4 servings with `--recipe-yield 6`.
- About 86% of all ingredient lines in the collection get a store section;
  most of the rest is non-ingredient text from imperfect splitting (roadmap
  step 6).

## Not included

- Menus by day and meal with their own servings (roadmap step 5).
- Menus in the web app (step 5); PDF export (step 7).
- Instant coffee and a few other items have no section yet; the exporter
  names them so they can be added to the section file.
- Most recipes have no serving count, so a menu needs `serving_overrides` for
  them (data cleanup, step 6).

## Code standards

All checks in [`docs/CODE_STANDARDS.md`](../CODE_STANDARDS.md) hold: 567
tests pass with 88.17% coverage (80% floor), and ruff, `ty` and
`git diff --check` are clean.
