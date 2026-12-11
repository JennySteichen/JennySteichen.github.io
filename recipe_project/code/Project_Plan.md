# Recipe Project — Recommended Project Plan

Summary
-------
This document describes an actionable plan to standardize recipe inputs, preprocess and enrich recipes (nutrition, tags), generate menus, and produce output documents with recipes, grocery lists, and bulk-cooking plans.

Phases and Steps
----------------

1) Standardize file formats
- Detect file types: `.odt`, `.doc`, `.docx`, `.txt`, `.md`, `.png`, `.jpeg`, etc.
- Choose canonical formats: suggest `Markdown`/`HTML` for text and `JPEG/PNG` for images.
- Convert documents to canonical format using tools like `pandoc` or LibreOffice headless (for `.docx`/`.odt`), and `tesseract` OCR for images containing text.
- Verify conversions and preserve original metadata; store originals in `input_files/originals/`.

2) Preprocess recipes (per recipe)
- Parse the recipe text with `ingredient_parsing.py` and `recipe_ingest.py`.
- Normalize ingredient names and units; use `measure_unit.csv` and local mappings.
- Calculate nutrition for each recipe using `calculate_nutrition.py` and the FoodData Central DB in `nutritional_dbs/`.
- Auto-tag recipes using `dietary_rules.py` and tag heuristics (e.g., vegetarian, dairy-free, gluten-free, quick, breakfast).
- Save each recipe as a JSON file (one recipe per JSON) in `json_files/<Category>/` with unique IDs.
- Handle duplicates/versioning: if a recipe already exists, increment a `version` field or save as `<id>_v2.json`; keep provenance fields (`source_file`, `ingest_date`).
- If input is a menu file (multiple recipes grouped), save as a `menu` JSON in `json_files/menus/`.

3) Nutrition and validation
- Validate nutrient totals and unit conversions. Flag any missing ingredient matches for manual review.
- Add `nutrition_summary` to each recipe JSON (calories, protein, carbs, fat, fiber, sodium, key vitamins/minerals as available).
- Status (2026-12-11): each recipe has a `nutrition` record: stated in the recipe, calculated (only when every counted ingredient is known; per serving or per recipe), or unavailable. Shown nutrients: calories, carbohydrates, protein, fat, fiber, sugar alcohols, net carbs, saturated fat, sodium. Unmatched ingredients are listed for review by `nutrition_review.py`; reviewed aliases live in `food_aliases.yaml` and researched foods in `food_addendum.yaml`.

4) Menu creation workflow
- Inputs: menu type (`weekly`, `special occasion`, `single-day`), required tags (e.g., `high-protein`, `low-sugar`), constraints (allergies, servings, prep time).
- Suggestion engine: filter recipe JSONs by tags/constraints, then randomly sample or score by diversity and nutrition balance.
- Produce a candidate menu JSON listing meals (by day and meal slot) and cumulative nutrition for the menu.
- Interactive approval loop: present the candidate menu, allow swaps or constraints adjustments, recompute nutrition, repeat until user approves.
- Save final menu JSON to `json_files/menus/` with `approved: true` and provenance metadata.

5) Output document generation
- Produce a multi-section document (PDF or HTML):
  - Page 1: Menu overview (calendar-like layout) and summary nutrition for the entire plan.
  - Page 2+: Associated recipes, each on its own section with ingredient list, steps, and nutrition summary.
  - Bulk-cooking plan: aggregated tasks across recipes (requires an LLM to synthesize steps and schedule prep tasks).
  - Grocery list: aggregated ingredient quantities, grouped by store sections, with unit normalization and scaling for servings.
- Provide options to export as printable PDF and as downloadable ZIP with JSONs and HTML.

6) Automation, UI and integration
- CLI endpoints: `ingest`, `preprocess`, `generate-menu`, `export-menu`.
- Optional GUI/web UI for interactive menu approval (could be lightweight Flask/Streamlit app).
- Logging and provenance: every JSON should include `source_file`, `ingest_date`, `tool_versions`.

7) Testing, QA, and CI
- Unit tests for parsers, nutrition calculations, and JSON schema validation.
- Sample end-to-end test: ingest one folder of recipes, produce a menu, and export PDF.
- Add CI pipeline that runs tests on push and lints code.

Deliverables & Acceptance Criteria
---------------------------------
- Canonical ingestion pipeline that converts mixed input formats into parsed recipe JSONs.
- Accurate nutrition calculation against FoodData Central for parsed ingredients (within reasonable mapping limits).
- Interactive menu generator that produces an approved menu JSON and an exportable PDF including recipes, grocery list, and bulk-cook plan.
- Clear provenance and versioning for recipes and menus.

Immediate next steps (recommended)
---------------------------------
- 1. Implement a small end-to-end ingest test: pick 5 sample recipes, convert, parse, calculate nutrition, and save JSONs.
- 2. Add JSON schema files for `recipe` and `menu` and write validators.
- 3. Implement the menu generation CLI prototype and an approval loop (CLI first).

Notes and tool suggestions
-------------------------
- Document conversion: `pandoc`, `libreoffice --headless`.
- OCR for images: `tesseract`.
- Nutrition lookups: existing `nutritional_dbs/FoodData_Central_csv_*/` already in repository.
- LLM tasks (bulk-cook plan, natural-language summarization): use a controlled LLM integration with prompt templates and guardrails.

If you prefer, I can also update `code/README.md` to reference this plan and add CLI examples.
