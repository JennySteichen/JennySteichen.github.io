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
`recipe_ingest.py`) -- see [Plan_Log.md](Plan_Log.md) for current status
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
- Create .venv with "python -m venv .venv" in the project dir
- Activate the virtual environment ".venv\Scripts\activate"
- Intall requirements "pip install -r requirements.txt"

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
