# README

The parent directory name is used as the meal category.

PDFs may contain multiple recipes.

DOCX/ODT may contain multiple recipes separated by headings.

Schema
This implements the schema I previously proposed, verbatim.

Extraction philosophy

Preserve raw text always

Use heuristics for section detection

Ingredient parsing is conservative (no guessing quantities if unclear)


## Future Enhancements
What this program deliberately does NOT yet do

This is intentional, not a limitation.

❌ No aggressive ingredient parsing
❌ No LLM dependency
❌ No assumption that formatting is consistent

These are Phase-2 enhancements, once you validate that ingestion is reliable

Nutrition inference and cross-file deduplication *are* now implemented
(`calculate_nutrition.py`, `resolve_recipe_identity()` in
`recipe_ingest.py`) -- see [Plan_Log.md](../docs/Plan_Log.md) for current status
and design notes on both.

## Recommended next upgrades (in order)

- Ingredient normalization layer
- Parse quantity/unit using regex + unit maps
- LLM-assisted section detection
- Especially for PDFs and messy docs
- Recipe confidence scoring
- Flag “low-confidence” parses for manual review

## Directory Structure
recipe_dir/
  Breakfast/
    omelette.docx
  Dinner/
    daal.odt
  Menus/
    Feb2026Menus.pdf

## Preliminaries
From `recipe_project/` (the project root, one level above this folder):
- Create the venv: `python -m venv .venv`
- Activate it: `.venv\Scripts\activate`
- Install runtime + dev tools: `pip install -r requirements-dev.txt`
  (runtime only: `pip install -r code/requirements.txt`)

## Local configuration
`code/config.yaml` contains local paths and is not committed. Start with
`code/config.example.yaml`, copy it to `code/config.yaml`, then set the
`RECIPE_DIR` and `JSON_RECIPE_DIR` values in `recipe_project/.env` (copy
`.env.example` first). Set `LIBREOFFICE_PATH` and `TESSERACT_PATH` there too
if those tools are installed. Never commit `.env` or `code/config.yaml`.

## Tests and checks
Run from `recipe_project/`. Standards: [docs/CODE_STANDARDS.md](../docs/CODE_STANDARDS.md).
- Tests + coverage: `python -m pytest`
- Lint: `python -m ruff check code tests`
- Format: `python -m ruff format code tests`
- Types: `python -m ty check`
- Pre-commit hook (trial): `pre-commit install` to turn on, `pre-commit uninstall` to turn off

## Run
python recipe_ingest.py \
  --recipe_dir ~/recipes \
  --json_recipe_dir ~/recipes_json

## Example Output
recipes_json/
  Dinner/
    daal-91f4a2c1.json
  Breakfast/
    omelette-3e9a7d12.json

## Pipeline

parse ingredients
→ normalize ingredients
→ infer heuristic tags
→ calculate nutrition
→ infer nutrition-based tags
→ render HTML
