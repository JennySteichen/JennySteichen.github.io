# Draft pull request: Fixes from the review of the foundation PR

Base branch: `feat/meal-plan-document-generator` (this PR is stacked on the menu
documents PR; merge the earlier PRs first). `feat/code-standards` will be
branched from this one.

Copilot raised 14 issues on the foundation PR. This PR fixes the ones that could
give wrong results or block a script today, removes the manual deduplication
decisions, and records the rest in the roadmap.

## What changed

| Area | What | Commits |
|---|---|---|
| Comparing recipes | Fractions, ranges and decimals are compared as whole amounts, so "1-2" and "1/2" differ; "1½" still matches "1 1/2"; "T" (tablespoon) differs from "t" (teaspoon) | 969fee2, 10d20a5 |
| Manual decisions | Removed: the decisions file, the `--decisions` option and the decision boxes in `review_list.md`. Merging is automatic only | 41ab64e |
| Matching by filename | Recipes are counted per source file, so two one-recipe files with the same name are compared | 9f394da |
| Configuration | Loading the config checks and creates nothing; each script asks for the folders it uses | 4e18ffe |
| Tests | A path test no longer assumes Windows | 0c5d467 |
| Docs | README section on duplicates and rebuilding; deferred issues in the roadmap; Plan_Log entry | (this commit) |

## Changes for existing setups

- **A rebuild gives a different collection.** Without the manual decisions the
  current recipes come to 687 instead of 674: older versions return as numbered
  copies, along with some junk entries and poor titles, and six recipes move to
  "Other". No source file changes and no content is lost. Menus name recipes by
  title, so check menus that use an affected title.
- `paths.dedup_decisions` in a local `config.yaml` is now ignored and can be
  deleted.
- Only ingest creates the recipe JSON folder. Other scripts report it as
  missing.

## Checked on real data

- Keeping amounts distinct joined two groups of identical Tamarind Chutney
  copies ("1/2c" now matches "1/2 cup") and merged the two copies of a meal
  plan. No group of identical copies was split.
- Counting per source file added three pairs to the review list (Amaranth
  Balls, Dosa Crepes, Noodle Casserole). Nothing new is merged.
- With the recipe folders missing, the web app starts, and the menu generator
  and deduplication name the missing folder.

## Review comments and resolutions

Each of the 14 comments, in the order and wording of the review.

| # | Severity | Review comment | Resolution | What was done, or where it is recorded |
|---|---|---|---|---|
| 1 | High | Preserve numeric meaning when normalizing ingredient quantities | Fixed here | Amounts are compared whole, and "T" differs from "t" (969fee2, 10d20a5) |
| 2 | High | Check separation constraints across entire duplicate clusters | Feature removed | "Separate" decisions no longer exist (41ab64e) |
| 3 | High | Invalidate obsolete hashes and aliases after updating a recipe | Postponed to step 4; documented | Ingest keeps the old hash. Project_Plan step 4; README says to rebuild into an empty folder |
| 4 | Medium | Exclude generic-density estimates from medium confidence | Already fixed | The nutrition PR removed the estimate and the confidence field |
| 5 | Medium | Validate only the paths each operation needs | Fixed here | Each script asks for its own folders (4e18ffe) |
| 6 | Medium | Count source files, not stems, when matching filenames | Fixed here | Recipes are counted per source file (9f394da) |
| 7 | Medium | Resolve keep and separate decisions before collapsing exact copies | Feature removed | Keep and separate decisions no longer exist (41ab64e) |
| 8 | Medium | Preserve recipe IDs across consolidation runs | Postponed to step 4 | Project_Plan step 4 |
| 9 | Medium | Preserve ingredient and instruction columns when parsing DOCX tables | Postponed to step 6 | Project_Plan step 6 |
| 10 | Medium | Split completed heading-free recipes at the next labeled title | Postponed to step 6 | Project_Plan step 6 |
| 11 | Medium | Refresh derived nutrition fields without changing the recipe ID | Documentation change | README: rebuild to refresh calculated nutrition. The program is unchanged |
| 12 | Medium | SQLite connections can be used or closed from the wrong thread | Postponed to step 4 | Project_Plan step 4 |
| 13 | Medium | Refresh duplicate hashes after updating a recipe | Postponed to step 4; documented | The database import keeps the old hash. Project_Plan step 4; README |
| 14 | Medium | Use a platform-native absolute path in the environment-expansion test | Fixed here | The test builds its path from a temporary folder (0c5d467) |

| Resolution | Comments | Count |
|---|---|---|
| Fixed here | 1, 5, 6, 14 | 4 |
| Feature removed | 2, 7 | 2 |
| Postponed to step 4 | 3, 8, 12, 13 | 4 |
| Postponed to step 6 | 9, 10 | 2 |
| Documentation change only | 11 | 1 |
| Already fixed | 4 | 1 |

Project_Plan means [`Project_Plan.md`](../Project_Plan.md); README means
[`code/README.md`](../../code/README.md).

## Code standards

All checks in [`docs/CODE_STANDARDS.md`](../CODE_STANDARDS.md) hold: 581 tests
pass with 88.89% coverage (80% floor), and ruff, `ty` and `git diff --check` are
clean.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
