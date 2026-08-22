# Recipe Project — Plan Log

A running record of progress against [`Project_Plan.md`](Project_Plan.md): what's
done, what's partial, what's not started, and every bug caught along the way
(with the fix and how it was verified). New entries go at the top of the
"Session Log" section; the "Progress Snapshot" table is updated in place.

---

## Progress Snapshot

_Last updated: 2026-08-22_

| Phase | Status | Notes |
|---|---|---|
| 1. Standardize file formats | 🟡 Partial | `.doc` → text conversion works (`read_file_utils.py`, LibreOffice headless). Not verified: `.odt`, `.docx`, OCR via `tesseract` for images, original preservation in `input_files/originals/`. |
| 2. Preprocess recipes | 🟡 Partial | Ingredient parsing (`ingredient_parsing.py`) and dietary auto-tagging (`dietary_rules.py`) work and are wired into `recipe_ingest.py`. Nutrition calculation is **not implemented** (`calculate_nutrition.py` is a non-functional stub). Duplicate/versioning handling (re-ingest same source → same recipe) is **not implemented** — see bug log. |
| 3. Nutrition and validation | 🔴 Not started | Blocked on Phase 2 nutrition calc. |
| 4. Menu creation workflow | 🔴 Not started | |
| 5. Output document generation | 🟡 Partial | Per-recipe HTML rendering exists (`render_recipe_html.py`, `recipe_html_template.html`). No menu overview, grocery list, bulk-cook plan, or PDF export yet. |
| 6. Automation, UI, integration | 🟡 Partial | `ingest` CLI entry point works (and its `--recipe_dir`/`--json_recipe_dir` overrides now actually work — see bug log). No `preprocess`/`generate-menu`/`export-menu` subcommands. No GUI. |
| 7. Testing, QA, CI | 🔴 Not started | No test suite, no CI pipeline. |

**JSON schema & validation** (called out separately in the plan's "Immediate
next steps"): ✅ Done — `recipe_schema.json` + `schema_validator.py`, wired
into `recipe_ingest.py` (validates every recipe on save).

**Immediate next steps from `Project_Plan.md`:**
1. End-to-end ingest test on 5 sample recipes — ❌ not done (repo's `input_files/` has 1 sample recipe; see also the unplanned full run against the real collection, logged below).
2. JSON schema files + validators — ✅ done.
3. Menu generation CLI prototype — ❌ not started.

---

## Session Log

### 2026-08-22

**Reviewed:** ingredient normalization step, ahead of building real nutrition
calculation on top of it.

**Bug #1 — synonym lookup unreachable for identity-changing prep words**
- **File:** `ingredient_parsing.py`, `normalize_ingredient_name()`
- **Problem:** All preparation words (`chopped`, `minced`, `diced`, `sliced`,
  `dehydrated`, `dried`, `fresh`, `ground`) were stripped into `notes`
  *before* the ingredient-name synonym table was checked. But synonym keys
  like `"dehydrated apples"` / `"dried apples"` → `"dried apple"` include
  those exact words, so they could never match. `"chopped dehydrated
  apples"` silently normalized to plain `"apple"`, losing the
  dried/dehydrated distinction — which matters for nutrition lookup, since
  dried fruit has very different nutrition per cup than fresh.
- **Fix:** Split `PREPARATION_WORDS` into `COSMETIC_PREP_WORDS` (never part
  of a food's identity — always safe to strip first) and
  `IDENTITY_PREP_WORDS` (can change which food it is — stay eligible for a
  synonym match before stripping). Synonym lookup now tries progressively
  more-stripped candidate forms before falling back to plain
  singularization.
- **Verified:** Ran `normalize_ingredient_name()` directly against 8 cases —
  the original bug case, the same case without the cosmetic word, plain
  synonym cases, plain singularization, and a no-synonym prep-word case.
  All matched expected output, including previously-working cases (no
  regressions). See commit for the exact cases.

**Bug #2 — `--recipe_dir`/`--json_recipe_dir` CLI flags silently ignored**
- **File:** `recipe_ingest.py`, `__main__` block
- **Problem:** The argparse setup for `--recipe_dir`/`--json_recipe_dir`
  overrides was entirely commented out. The script always read paths from
  `config.yaml` regardless of CLI flags passed — but the README documents
  those flags as the way to point ingest at a given directory.
- **Impact:** While re-verifying Bug #1's fix, running the documented
  command (`recipe_ingest.py --recipe_dir ../input_files --json_recipe_dir
  ../json_files`) actually ran against `config.yaml`'s paths instead —
  which point at the real personal recipe collection at
  `${RECIPE_DIR}`. This produced a real (unintended)
  ingest run over that entire collection, writing new JSON files to
  `${RECIPE_DIR}\JSONRecipes\processed_files\`, outside
  the repo. Confirmed no data loss: there is no `os.remove`/`shutil.move`/
  `rename` anywhere in the codebase, so the run was read-only against
  source `.doc` files and only added new output files. User reviewed and
  chose to keep that output rather than delete it.
- **Fix:** Restored the argparse block (`--config`, `--recipe_dir`,
  `--json_recipe_dir`), applying overrides on top of the loaded config, so
  the documented CLI usage now works as described in `README.md`.
- **Verified:** Re-ran the same command; printed `Recipe Dir` / `JSON
  Recipe Dir` now correctly show the repo's `input_files`/`json_files`
  paths, and output landed there.

**Also regenerated:** the repo's one sample recipe JSON
(`amaranth-granola`), which had gone stale (predated both the dietary-tag
wiring and today's normalization fix — its old copy had `tags: []` and the
un-fixed `"dried apple"` normalization). Deleted the stale duplicate;
confirmed the fresh copy has `"normalized_name": "dried apple"`, `"notes":
"chopped"`, and populated tags (`vegetarian`, `dairy-free`, `gluten-free`).
Note: `json_files/` is gitignored, so none of this touched tracked files.

**Open gaps noted, not yet fixed:**
- `calculate_nutrition.py` is a non-functional stub (undefined variables,
  no function wrapper, 3-entry hardcoded unit table) — real nutrition
  calculation against `nutritional_dbs/FoodData_Central_csv_*/` is the next
  planned piece of work.
- `UNIT_MAP` in `ingredient_parsing.py` covers only ~12 unit spellings
  (cup/tbsp/tsp/lb/oz families). No metric units (`g`, `ml`, `kg`, `l`) or
  count-ish units (`clove`, `pinch`, `can`, `package`). Anything outside
  that set parses with `unit: None`, which will block gram-conversion in
  nutrition calc.
- Duplicate/versioning handling (plan Phase 2: "if a recipe already exists,
  increment a `version` field...") is not implemented — re-ingesting the
  same source file mints a fresh ID rather than recognizing it as the same
  recipe, so repeated runs accumulate duplicates instead of updating in
  place. Observed directly when regenerating the amaranth-granola sample.
