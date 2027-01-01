# Draft pull request: Fixes from the first family tester

Base branch: `feat/add-recipes` (this PR is stacked on the adding-recipes PR; merge that first).

The first family member to try the live site reported that photos lose fractions and pick up
stray symbols, that "2-4 Tbsp" became 2, that Cancel kept unwanted drafts, and that they couldn't
star their own recipes. They also found the home page hard to use on a phone. This PR fixes those,
adds up units on the grocery list, and works out the keto tag.

## What changed

| Area | What |
|---|---|
| Fractions in photos | `fraction_reader.py` cuts out each amount Tesseract couldn't make out and reads it again, digit by digit. An amount is used only when every digit is read and it is a fraction recipes use; otherwise the edit form asks for it, as before |
| Stray symbols | Arrows, play buttons, emoji and lone `<` `>` marks are left out when a photo is read, and so is a line that was only a website button. Fractions, the degree sign and bullets stay. Pasted text is kept as written |
| Ranges | The recipe page shows each ingredient as written ("2-4 Tbsp"). Nutrition and the grocery list use the middle (3 Tbsp), and menus scale both ends. No stored recipe is changed |
| Grocery list | Amounts of one ingredient add up within a family of units: spoons and cups, liters and milliliters, ounces and pounds, grams and kilograms. Cups are never turned into grams. Romaine, pickles and fakin' bacon get a store section |
| Units in menus | Liters are written out ("2 liters", not "2 l"), and units on recipe lines are plural where needed |
| Cancel on a new draft | Until a draft's first save, Cancel deletes it and its photo, and a note by the buttons says so. After that, Cancel only goes back |
| Stars on your own recipe | Contributors can star their own recipes. The stars are private unless they switch on "Show my stars to the family" |
| Home page | The ways to add a recipe are buttons, full width on a phone. Each category is a closed drop-down with its count, open when a filter is on |
| Keto tag | `dietary_rules.shown_tags` adds "keto" to a recipe with at most 5 g of net carbs per serving. It is worked out when the recipe is shown and never saved; a tag someone typed stays |

## Reviewing

- **What Cancel may delete.** Only a draft from a photo, pasted text or a text file that was never
  saved. Recipes from the imported collection must never be deleted this way.
- **A wrong amount is worse than a missing one.** `fraction_reader.read_fraction` returns nothing
  when any part is unclear, so 1½ with an unreadable 1 is left as a gap, not read as ½.
- **Time.** The closer read stops when less than 3 seconds of the photo's 25 are left and keeps
  what it has, so it can't make a photo time out.

## Behavior that changes

- Nutrition for a recipe with a range changes the next time it is calculated.
- Contributors could not star their own recipes before; that was an earlier decision, changed
  after the tester asked.

## Testing

- 1,370 tests pass, including those with the real Tesseract, with 94% coverage (80% floor). ruff
  and ty are clean.
- On 8 test photos, 19 of the 22 printed fractions were read, against 4 before, with no wrong
  amounts. The reader was tuned on these photos, so other cookbooks will likely do somewhat worse.
- The home page was checked at phone width in headless Edge, on a copy of the 425 recipes. The keto
  tag appears on 3 of them, because few have net carbs per serving.
- The closer read adds about 2 to 6 seconds, on a laptop, for a page with many fractions.

## Not in this PR

- Handwriting, which Tesseract can't read. Reading whole recipes with an AI model is planned next.
- Search, including by tag, net carbs and calories.
- The spelling list and the recipes found only inside weekly meal plans, which come after search.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
