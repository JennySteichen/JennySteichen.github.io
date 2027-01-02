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
| 7 | Later | Phase 2 (after Christmas) and phase 3 (maybe never): features after the family is using the app (listed below) |

Step 4 is **phase 1**, everything due by December 24. Step 7 holds phase 2 and
phase 3.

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
`README.md`):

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
  gluten-free) gains egg-free and vegan. Tags are keyword guesses, so the owner
  can correct them.
- Keto (done Dec 27, asked by the tester): added by itself to a recipe with at most 5 g
  of net carbs per serving. A recipe whose net carbs aren't known gets it only when its
  owner types it.
- Search by category and by tag, keto included, and by the most net carbs and the most
  calories per serving (asked by the tester Dec 27). The two numbers go under "More
  filters", so the page stays simple. Recipes without those numbers are left out of such a
  search, and the results say how many: today that is nearly all of them.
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

**Share button.** The recipe page shows the setting in words ("Private: only
you can see this") with one button to change it ("Share with the family" /
"Make private"). User 1 should never need the edit form to share.

**Experience and stars.** Each person keeps their own marks on recipes, in the
database (the recipe's JSON doesn't carry them). A person has at most one mark
per recipe, with two parts:

- `experience`, how well they know the recipe, set from a dropdown with the
  stored values `made_often`, `made_once`, `recommended` and `to_try`. They show
  as "Made many times", "Made once", "Someone else made it"
  and "Want to try". Which of the first two to pick is the person's call; the
  help text says that a recipe made more than once without changes may be "made
  many times", and one that was changed each time may be either.
- `stars`, from 1 to 5.

Who sees them:

- The contributor's `experience` on their own recipe is always public, shown on
  the recipe page, and they can change it as it changes ("to try", later "made
  once").
- Everyone else's `experience` and `stars` are **private by default**, so
  nobody feels judged. Each of the two has its own "Show to the family" switch,
  and when it is on, the person's name and the mark show on the recipe page.
  That is how User 1 learns that someone made or loved her recipe.
- The contributor can star their own recipe too (changed Dec 21 after the first tester asked, so
  the "5 stars" filter works for them). Those stars are private unless they switch them on.

Where they show: a "Your rating" box at the top of the recipe page (the
dropdown and the stars, saved with a Save button), and filters in search for **my
5 stars**, **made often** and **want to try**, which combine with the diet,
quick and fridge filters. The recipe edit form shows the same `experience`
dropdown for the contributor. Existing recipes have no experience until their
contributor sets one. The name `experience` (not `confidence`) avoids a clash
with the nutrition record's `confidence` ("high" or "low").

**Contributor name.** In the command-line tools, the contributor name is saved
to `config.yaml` the first time it is asked for, so it is never asked again. In
the app, the contributor is the signed-in person.

**Print.** One button, "Print or save as PDF", opens the browser's print dialog,
which prints the recipe or saves it as a PDF file. A print layout leaves out the
menus, buttons and ratings. There is no separate download button: a file of the
recipe's data (JSON) means nothing to most people. A one-click PDF made on the
server is in step 7.

**Copyright disclaimer.** One line in the footer of every page, including the upload
page: "These recipes may be protected by copyright. Please don't share them outside
the family." Kept to one line so the pages stay uncluttered. User 3 still has to approve the wording.

**Missing or unclear parts.** The edit form won't save a recipe without a title
and at least one ingredient, and it highlights empty or suspicious fields (a
title that looks like a page header, no steps, no servings) with a plain
message saying what to fix.

**Unknown ingredients (minimal).** When a saved recipe has an ingredient that
isn't in the nutrition data, the edit form says "not recognized, check the
spelling" and the recipe shows "nutrition incomplete". The ingredient is
added to a list that goes by email to the two admins whether
or not the contributor does anything. Until email is set up, the list is
written to a file the admins can open. The "did you mean…" suggestions and
entering nutrition values are phase 2.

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

**Fixes from the first tester** (agreed Dec 21; details in Plan_Log.md). Done in this order,
before search, except the spelling list (5) and the meal-plan recipes (6), which were moved to
after search on Dec 27. Fractions were moved ahead (Dec 21), since photos read almost none of
them.

1. **Ranges** (done Dec 21). "2-4 Tbsp" stays as written on the recipe page. Nutrition uses the
   middle (3 Tbsp), menus scale both ends, and the grocery list buys the middle.
2. **Stray characters** (done Dec 21). Symbols that are never in a recipe, such as arrows, are left out when a
   photo is read. Bullets and fractions stay.
3. **Cancel a new draft** (done Dec 21). Until its first Save, a draft's Cancel deletes it and
   its photo at once.
4. **Stars on your own recipe** (done Dec 21). Contributors can star their own recipes. Like everyone else's,
   the stars are private unless "Show my stars to the family" is on.
5. **Spelling.** Under each box of the edit form, a list of words to check: those that are in
   neither a dictionary nor the list of known ingredients. Nothing is changed automatically.
6. **Recipes in meal plans.** The 155 recipes found only inside weekly meal plans are imported as
   private recipes of the collection's owner, under "Other", to be checked and shared one at a
   time.
7. **Grocery totals in one unit** (asked Dec 21; done). Teaspoons, tablespoons and cups of
   the same ingredient add up on the grocery list (1 tbsp + 1 tsp = 1 1/3 tbsp), and so do
   liters and milliliters, ounces and pounds, and grams and kilograms. Cups are never turned
   into grams.
8. **Liters written out** (asked Dec 21; done). Menus say "2 liters", not "2 l".
9. **Fractions in photos** (done Dec 21). Each amount Tesseract couldn't make out is cut out of
   the page and read again, digit by digit (`fraction_reader.py`): 19 of 22 printed fractions
   on 8 test photos, against 4 before, and no wrong amounts. Reading the full-size photo and
   Tesseract's larger model made it worse; Amazon Textract was left for handwriting, which
   is still not read. Still possible later: fill an unread amount from the metric one beside
   it ("? cup (60 ml)" → ¼ cup), and try the new reader on more cookbooks.
10. **Reading whole recipes with an AI model through OpenAI's API** (experiment, asked Dec 22).
    The tester finds ingredients missing or garbled. Tesseract and Amazon Textract were
    compared on 5 hand-checked photos (Plan_Log.md, Dec 22 to 23); Textract was not clearly
    better. AI models that read the photo as a whole did far better (Plan_Log.md, Dec 26):
    GPT-6.1 Terra and GPT-6.3 Astra each read 48 of 50 ingredient lines exactly, with no wrong
    amounts, and all 5 titles. **Chosen Dec 27: GPT-6.1 Terra**, at about a sixth of Astra's
    cost. Still to do: try it on a few harder photos.

    Bedrock was the first choice but refuses every model on this AWS account: its daily token
    limits are 0 and only AWS support can raise them (Plan_Log.md, Dec 23 to 26; a support
    case is open). The app can move to Bedrock later if they are lifted.

    **Budget: under $20 a month.** Terra costs about 0.6 cents a photo, so about $18 a month
    even at 100 photos a day.

    **Safety nets, to build before the app uses a model** (not needed for the experiment):
    - A monthly budget of $20 on the OpenAI project, with an email alert at $15, to both
      admins.
    - A hard monthly photo limit in the app, set so the bill stays under $20 even if the
      estimate per photo is wrong; past it, photos are read with Tesseract as today, or the
      recipe is typed in. Plus a daily limit per person.
    - A maximum reply length on each request (about 8,000 tokens), and the model's lowest
      effort setting that still reads recipes well, to cut the expensive output tokens.
    - The server's own OpenAI project and API key, separate from the experiment's key and
      limited to the one chosen model where OpenAI allows it. The key goes in the root-only env
      file like the backup key, never in the repo, and is replaced every few months.
    - When the model declines or fails on a photo, fall back to Tesseract instead of an error.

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

The domain and AWS access are still pending, so the schedule is worked in two
tracks: everything that doesn't need AWS is built and tested locally first
(sign-in is a stand-in that the Cognito sign-in replaces later), and the
Cognito, Lightsail, Nginx and HTTPS steps follow as soon as the access arrives.

**If it slips**, drop these first, in this order: the admin email for unknown
ingredients (keep the file); the Quick filter; Google sign-in (email only);
storing photos in S3 (keep them on the server's disk); ranking in fridge search
(a plain ingredient match).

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

### Phase 2 (after Christmas)

- **Two-page recipes.** Done Dec 20 (a second photo on the upload page).
- **Recipes from a PDF file** (asked for by the first tester). For now, open the PDF, copy the
  recipe and paste it.
- **Adding a recipe by voice** (asked Dec 27). Someone says a recipe aloud and gets a private
  draft to correct, as with a photo. Two stages:
  - **Dictating with the phone's own keyboard** into the "from text" page. This needs the AI
    model from step 4, item 10 to also sort plain text, because dictated text has no line breaks
    and today's sorting works line by line. No audio reaches the app.
  - **A Record button in the app**, only if dictating isn't enough. A separate speech-to-text
    model writes out the words and the same AI model sorts them. OpenAI's `gpt-transcribe` was
    listed at $0.0045 a minute (check before building), so about 2 cents for 5 minutes, within
    the same $20 a month. It also needs recording in the browser, limits on length and size, and
    a line on the privacy page.

  So the photo model doesn't need to understand audio, but the code that calls it should accept
  text as well as photos.
- **Nutrition for almost all recipes.** Most recipes still show "not
  available" (631 of 669 on 2026-12-15). Phase 1 shows what is stated or
  calculable; phase 2 closes the gaps (portion weights, ingredient matches).
- **Errors for ingredients with no nutrition data.** A clear message on the
  recipe and in reports for which ingredient blocks the calculation, instead of
  only "not available".
- **Helping with unknown ingredients.** When someone enters an ingredient that
  isn't in the database: "did you mean…" suggestions, a spelling check, and a
  form to enter its nutrition values. Both the suggestion and the values go to
  the admins for review, whether or not the person fills them in.
- **Conversational prompts for unclear recipes**, going beyond the edit form's
  checks: asking about an unclear title, a missing ingredient list, and so on.
- **Notes and comments on recipes.** A personal note on a recipe ("I used less
  salt"), and notes the family can read. Phase 1 has no notes.
- **Telling a contributor about feedback.** An email or a "feedback on your
  recipes" page when someone shares their stars or experience (phase 1 only
  shows them on the recipe page).
- **Family rating.** An average of the public stars on a recipe.
- **Pantry editing.** An easier way to add and remove the usual pantry items
  (phase 1 has the list in the profile).

### Phase 3 (maybe never)

- **Nested recipes.** A recipe that lists another recipe as an ingredient (an
  eclair's batter, filling and topping).
- **Recipes from a web link.**

### Not scheduled

- Sharing with chosen people only (a third sharing setting).
- Save a copy of someone else's recipe as your own.
- Dish photos shown with recipes.
- A one-click "Download as PDF" button (a PDF made on the server), and ZIP exports.
- Install on the phone's home screen (a PWA).
- Menu suggestions from tags and nutrition, and nutrition for a whole plan.
- Automatic checks on every push (CI).
