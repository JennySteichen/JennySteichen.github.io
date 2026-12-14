# Fix the review feedback from the first PR

**Draft:** this is the plan for the branch. Turn it into the PR description when the work is
done.

- **Branch:** `fix/pr-feedback`
- **Base:** `feat/meal-plan-document-generator`
- **Followed by:** `feat/code-standards`, branched from this one

## The review feedback

Copilot raised 14 issues on the first PR.

| Group | Issues |
|---|---|
| Fixed on this branch | 1, 5, 6, 14 |
| Gone with the manual decisions feature | 2, 7 |
| Fixed later, recorded on this branch | 3, 8, 12, 13 (step 4); 9, 10 (step 6); 11 (README note) |
| No change | 4 (already fixed by the nutrition PR) |

## Phases, one commit each

Each code phase ends with pytest, ruff check, ruff format --check and ty passing.

### 1. Path test works on Linux too (#14)

- `tests/config_utils_test.py`: build the expected tool path from the temporary folder instead
  of `C:/Tools/tool.exe`.

### 2. Amounts keep their meaning when recipes are compared (#1)

- `code/recipe_dedup.py`: comparison splits on punctuation, so "1-2" and "1/2" both become
  "1 2". Keep fractions, ranges and decimals whole in ingredient lines and instructions.
- Tests: "1-2 tbsp" differs from "1/2 tbsp"; "1 (2 oz) can" differs from "1/2 oz can";
  "½" still matches "1/2".

### 3. Remove the manual decisions feature (#2, #7)

Merging is automatic only. To change a result, edit the source files.

- `code/recipe_dedup.py`: remove the decisions file, the `--decisions` option and the
  decision boxes in `review_list.md`.
- `tests/recipe_dedup_test.py`: remove the decision tests.
- `config/config.example.yaml`: remove `dedup_decisions`. Dedup policy: say there is no
  override.
- Effect on the current collection: 687 recipes instead of 674. Old versions, some junk and
  poor titles come back until the source files are cleaned up.

### 4. Count recipes per source file (#6)

- `code/recipe_dedup.py`, `find_candidate_pairs()`: count recipes per file path, not per
  filename.
- Test: two one-recipe files with the same name are compared.

### 5. Check only the paths a script needs (#5)

- `code/config_utils.py`: each script states which paths it needs, and loading a config creates
  no folders. Check every `load_config` caller first.
- Tests: loading works without the recipe folder when it isn't needed; a needed, missing path
  is still an error.

### 6. Documentation

- `docs/Project_Plan.md`:
  - Step 4:
    - #3 and #13: old content hashes stay after a recipe is updated, in ingest and in the
      database import.
    - #8: consolidation gives every recipe a new id on each run.
    - #12: a SQLite connection can be used from a different thread.
  - Step 6:
    - #9: side-by-side table columns in Word files are read interleaved.
    - #10: a recipe with no headings before a "Title:" line is merged into the next recipe.
- `code/README.md`: rebuild into an empty folder to refresh calculated nutrition (#11) and to
  avoid old hashes (#3, #13).
- `docs/Plan_Log.md`: session entry. Remove the to-do items that use the decisions file.
- This file: replace the plan with the change table, test count and coverage.

## Verification

- `pytest` (coverage at least 80%), `ruff check`, `ruff format --check`, `ty check`.
- `git diff --check`.
- Run `recipe_dedup.py` report-only on the real collection before and after phases 2 to 4, and
  compare the counts of exact groups, merged groups and groups sent to review.
