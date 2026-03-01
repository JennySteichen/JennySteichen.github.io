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
❌ No nutrition inference
❌ No LLM dependency
❌ No assumption that formatting is consistent

These are Phase-2 enhancements, once you validate that ingestion is reliable

## Recommended next upgrades (in order)

- Ingredient normalization layer
- Parse quantity/unit using regex + unit maps
- LLM-assisted section detection
- Especially for PDFs and messy docs
- Recipe confidence scoring
- Flag “low-confidence” parses for manual review
- Deduplication
- Detect same recipe across files
- Nutrition enrichment
- External DB or estimation engine

## Directory Structure
recipe_dir/
  Breakfast/
    omelette.docx
  Dinner/
    chicken_curry.odt
  Mixed/
    family_recipes.pdf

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
    chicken-curry-91f4a2c1.json
  Breakfast/
    omelette-3e9a7d12.json

## Pipeline

parse ingredients
→ normalize ingredients
→ infer heuristic tags
→ calculate nutrition
→ infer nutrition-based tags
→ render HTML
