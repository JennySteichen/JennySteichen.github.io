# Recipe Project — Plan Log

A running record of progress against [`Project_Plan.md`](Project_Plan.md): what's
done, what's partial, what's not started, and every bug caught along the way
(with the fix and how it was verified). New entries go at the top of the
"Session Log" section; the "Progress Snapshot" table is updated in place.

---

## Progress Snapshot

_Last updated: 2026-12-20. Steps as in the [roadmap](Project_Plan.md#roadmap); the
plan's earlier seven phases were replaced by it on 2026-12-13._

| Step | Status | Notes |
|---|---|---|
| 1. Recipe import and browsing | 🟢 Done, PR not merged | Branch `feat/recipe_project` (foundation PR). Readers for `.doc`/`.docx`/`.odt`/`.pdf`/`.txt` and OCR for photos of recipe text; deduplication into one consolidated folder (676 recipes, 2026-12-12); read-only local web app (425 recipes shown). `.htm`/`.html` and `.rtf` aren't read (step 6). |
| 2. Ingredients and nutrition | 🟢 Done, PR waiting on review | Branch `feat/nutrition-info`. Nutrition stated, calculated (every counted ingredient known) or unavailable; most recipes (631 of 669) are still unavailable, mainly missing portion weights and unreviewed ingredient names. |
| 3. Menu documents | 🟢 Done, PR waiting on review | Branch `feat/meal-plan-document-generator` (on top of step 2); description in `docs/pull_requests/03-meal-plan-documents.md`. Menu lines read (already have, recipe, grocery item), recipes by title, single-recipe documents, grocery list by store section from `config/grocery_sections.yaml`. |
| 4. Family app online | 🟡 In progress | The parts that need no AWS are built on branch `feat/user-features` (description in `docs/pull_requests/06-user-features.md`): owners and sharing, a stand-in sign-in, experience and stars, print, edit, photo upload, categories, delete and merge. Still to do without AWS: help page, diet tags and profile, fridge search, Quick filter, unknown-ingredient list. Hosting on branch `feat/hosting` (description in `docs/pull_requests/07-hosting.md`): the sign-in prototype is live over HTTPS with Cognito sign-in, test users only (2026-12-18). Google sign-in works, and the recipe app has the Cognito sign-in but is not on the server yet (2026-12-19). Still to do: backups to S3, the recipe app's server files, Admin B's access (put off). |
| 5. Menus in the app | 🔴 Not started | Includes menus by day and meal, deferred 2026-12-13. |
| 6. Recipe data cleanup | 🟡 Ongoing | See the follow-up lists below. |
| 7. Later | — | |

**Testing and standards:** `docs/CODE_STANDARDS.md`; pytest in `tests/`
(`*_test.py`), 1,174 tests, coverage 93% (floor 80%); ruff and ty clean. Docstrings
required on public names (ruff). CI runs the four checks on pull requests (GitHub Actions, added 2026-12-15).

---

## To do

- **PR reviews.** Waiting on a colleague: a reply to the comments on the
  foundation PR, and reviews of the nutrition and menu PRs. No work on the open
  PRs until those reviews are in. Then fix each issue on the branch it was
  raised on, merge it up through the later branches, and merge the PRs in order.
- **Code standards** (branch `feat/code-standards`, from `fix/pr-feedback`;
  description in `docs/pull_requests/05-code-standards.md`): done and committed
  2026-12-15: contributor from the config, docstring checks and the 43 missing
  docstrings, the extended `CODE_STANDARDS.md`, `CONTRIBUTING.md`, the CI
  workflow, and the move into the `src/astras_recipe_app/` layout. Left: the
  PR itself.
- **User features** (branch `feat/user-features`, from `feat/code-standards`;
  description in `docs/pull_requests/06-user-features.md`): built and committed
  2026-12-16, see the plan below. Left: push, open the PR, try the photo upload
  with a real phone photo and the newest pages (delete, merge) in a browser.
  The PR stacks on the earlier ones, which still wait for review.
- **Hosting** (branch `feat/hosting`, from `feat/user-features`; description
  in `docs/pull_requests/07-hosting.md`): the sign-in prototype is live with test
  users (2026-12-18). The recipe app has the Cognito sign-in, the S3
  backups run and a restore drill passed (2026-12-20). The recipe
  app and all 425 recipes are live (2026-12-20), and the server's copy is
  now the real one. Left: open the PR; photo upload
  on the server (built on `feat/add-recipes`); search; Admin B's SSH key and console
  access, put off for now. The protection layers and backups the plan asks
  for before real recipes are in place; photo upload and search come before
  the family is invited.

---

## Plan for 2026-12-16 — phase 1 work that doesn't need AWS

Decisions today (2026-12-16), after talking with User 2: the feature list is in
`Project_Plan.md` step 4 (phase 1) and step 7 (phases 2 and 3). Phase 1 gained
the experience and stars marks, the share button, print and download, the copyright
disclaimer, saving the contributor name, minimal prompts for missing recipe
parts, and the admin email for unknown ingredients. Two-page recipes, full
nutrition, "did you mean" help and pantry editing are phase 2; nested recipes
and web links are phase 3. The domain and AWS logins are still pending, so
today is local work only. In order:

1. **Database safety fixes** (the "fix first" list in step 4): thread-safe
   connection, stable recipe ids across rebuilds, content-hash bookkeeping.
   **Done** (632 tests pass, coverage 89.9%, ruff and ty clean):
   - `webapp_db.connect(..., any_thread=True)` for the per-request connection
     in `webapp.get_db`.
   - Consolidated ids come from `stable_id`: the kept copy's source file
     (relative to the recipe folder) and its title as read. Editing a recipe
     keeps its id; renaming or moving its source file, or a different copy
     becoming the kept one, gives it a new id.
   - `record_written_recipe` (ingest) and `import_json_recipes` (database)
     drop a recipe's old hash when it is updated and record the new one.
2. **Contributor name saved** to `config.yaml` when first asked for. **Done**
   (635 tests pass).
3. **Owners and sharing:** an owner and a private/family setting on each
   recipe, a users table, and a stand-in sign-in for local use that Cognito
   replaces later. **Done** (675 tests pass, coverage 90.4%, ruff and ty clean):
   - `users` table (id, name, is_admin); `recipes` gains `owner_id` and
     `visibility` (`private` or `family`, default `private`); an older database
     gets the columns when the app starts.
   - Import makes the contributor a user and the owner of each new recipe,
     starting `private`; re-importing keeps the owner and the sharing setting,
     and gives an owner to a recipe that has none.
   - `list_recipes_for`, `get_recipe_for` and `set_visibility` (owner only);
     a recipe the user may not see answers 404, like a missing one.
   - Stand-in sign-in (`auth.py`, `/login`, `/logout`): signed cookie, no
     password, only when `auth.mode: dev` is in config.yaml (otherwise nobody
     can sign in). `manage_users add|list` adds the users.
   - Not yet: the share button (step 4), a way to see or change sharing in the
     app, and a name on the recipe page.
4. **Share button** on the recipe page. **Done** (682 tests pass):
   - The owner's recipe page has a bar saying "Private: only you can see this
     recipe" with a "Share with the family" button, or "Shared" with "Make
     private"; `POST /recipes/{id}/visibility` (owner only: 404 if the user
     can't see the recipe, 403 if they can but don't own it, 400 for a bad
     value). Others see "Shared by <owner>" and no button.
   - The list marks the user's own private recipes with a "Private" tag.
   - Both pages got a viewport tag, so they fit a phone screen.
   - Tried in a browser (2026-12-16): share, hide and sign-out work. A browser
     that opens a recipe it can't see now gets a readable "Recipe not found"
     page with a link back (`error_template.html`) instead of raw JSON; other
     clients still get the JSON. The list marks only private recipes, by choice.
5. **Experience and stars:** a per-person mark on each recipe (decided
   2026-12-16, replacing the earlier plan for a `confidence` field with A to D
   in the recipe JSON, which would have been one value per recipe). It comes
   after step 3 because it needs the users table. The contributor's
   `experience` is public; others' `experience` and `stars` are private unless
   the person switches each on. Details in `Project_Plan.md` step 4.
   **Done** (710 tests pass, coverage 90.6%, ruff and ty clean):
   - `marks` table (user, recipe, experience, stars, a "show to the family"
     switch for each); `set_mark`, `get_mark`, `public_marks`. The contributor's
     experience is always public and they give no stars; only the contributor
     can choose `recommended`; a recipe must be visible to be marked; deleting
     recipes (`--reset`) deletes their marks.
   - Recipe page: a "Your rating" box (experience menu with the made-many-times
     guideline, stars, the two switches) saved with a Save button, and a "What
     the family says" list of what people made public.
   - List: filters All / My 5 stars / Made many times / Want to try
     (`/recipes?show=`), and the user's own stars next to each title.
   - The saved-HTML export gets no rating box (it has no signed-in user).
   - After a first look in the browser: "Shared by <contributor> (Made many
     times)"; the rating box is two one-line rows (menu and checkbox side by
     side) plus Save, with the guideline as a tooltip on the question; "What
     the family says" (others only) sits above Nutrition; the page no longer
     shows source files (they stay in the recipe's JSON).
   - A rating saves with a Save button, not on one tap; decided 2026-12-16 that
     this is fine and the plan now says so.
6. **Print page and copyright disclaimer.** **Done** (715 tests pass):
   - Print: one "Print or save as PDF" button (`window.print()`, the one bit
     of JavaScript) and a print stylesheet that hides the back link, sharing
     bar, rating box and family marks, leaving the recipe and the copyright
     note. A JSON download was built and removed on 2026-12-16 (JSON means
     nothing to most users); the print dialog's Save as PDF covers saving. A
     one-click PDF made on the server needs a PDF library: step 7.
   - Copyright note (`disclaimer_partial.html`) at the foot of every page and
     of the saved HTML, the upload page included. It was first three lines and
     was cut to one on 2026-12-16 ("These recipes may be protected by copyright.
     Please don't share them outside the family."), to keep the pages clean. The
     wording is a draft for User 3 to approve.
7. **The edit form with required-field checks.** **Done** (758 tests pass,
   coverage 90.9%, ruff and ty clean; not yet tried in a browser):
   - "Edit recipe" link on the owner's recipe page; `GET/POST
     /recipes/{id}/edit`, owner only (404 if the user can't see the recipe,
     403 if they can but don't own it). Fields: title, servings, prep and cook
     minutes, tags (comma separated), ingredients and directions (one per
     line; a line ending in a colon starts an ingredient group), notes.
   - Logic in `recipe_edit.py`: ingredient lines are parsed as in ingest, so a
     saved recipe has the same structure; the content hash is recomputed; the
     result is checked against the schema (`notes` is a new optional field).
   - Errors stop the save and the form comes back (422) with what was typed
     and what to fix: no title, no ingredient (headings alone don't count),
     servings or times that aren't numbers, a source over 300 letters.
     Everything else saves, and a save always returns to the recipe page with a
     green "Saved." note (`?saved=1`, owner only, shown once). Warnings are
     listed in that note, with a link to edit again: no steps, a title that
     looks like a heading or page header or has unreadable text. The edit form
     shows the same warnings whenever it is opened. Servings are always
     optional (changed 2026-12-16: most recipes don't say, and a rough idea has
     no amounts at all), so a missing serving count never warns.
   - Source: an optional free-text `credit` field in the recipe (schema), a
     "Source" box in the edit form, shown as "Source: ..." under the title on
     the recipe page and the saved HTML. For crediting a cookbook and its
     author, or a website; not the same as `source`, the file a recipe was read
     from. The recipe's `author` field is still unused.
   - Edited recipes are marked `edited_at`, and importing the original files
     again skips them, so an edit is never undone by a re-import.
   - Nutrition: not recalculated (the app doesn't load the USDA data). A
     calculated record is dropped when the ingredients or servings change and
     the page says "not available" until it is calculated again (phase 2);
     nutrition the recipe stated is kept.
   - Changing a recipe's category was added later the same day (step 10).
     Not done: adding a recipe from scratch.
8. **Photo upload and OCR.** **Done** (796 tests pass, 1 skipped, coverage
   91.2%, ruff and ty clean; also run end to end with the real Tesseract on a
   rendered recipe image; not yet tried with a phone photo):
   - "+ Add a recipe from a photo" on the list opens `/upload` (JPEG or PNG,
     up to 15 MB, and a section to file it under). The photo is read with
     Tesseract after turning it upright (phones store a rotation flag), to grey
     and a size OCR likes (`recipe_photo.py`), the text is parsed by the same
     code as recipe files, and the result is saved as a private draft owned by
     the uploader (title "Recipe from a photo" if the text starts with an
     amount), then opened in the edit form with the photo beside it
     (`?new=photo`). Whatever the reader can't sort stays empty for the form.
   - Plain messages, nothing saved, form shown again: not a photo / wrong
     type / too large / no file / no writing found / Tesseract not set up.
   - The photo is kept in `uploads/` beside the database (`data/uploads/`),
     named after the recipe id, and only its owner can see it
     (`/recipes/{id}/photo`), even after the recipe is shared (a photo of a
     cookbook page is not for the family to browse).
   - New runtime dependency, pinned: `python-multipart==0.0.34` (reads the
     uploaded file from the form). Existing installs need
     `pip install -e ".[dev]"`.
   - Not done: a recipe on two pages (phase 2), photos of dishes, deleting a
     photo, S3 storage (the plan drops it first if time is short).
9. **Two ingredient import bugs**, found in a gazpacho recipe in the browser.
   **Done**:
   - `1 cucumber, 8 inches long, ...` was flagged "two ingredients on one
     line" because `8 inches` looked like a second amount. A size in inches no
     longer counts (`has_second_amount`).
   - An ingredient wrapped onto the next line in the source (`1 small onion
     (white or red),` then `peeled and roughly cut into chunks`) was read as two
     ingredients. A line is now joined to the one before it when that one ends
     in a comma and the new line has no amount (`recipe_ingest._wraps_ingredient`).
   - Recipes already in the database keep what they had: the fix is for newly
     imported recipes, and an edit and save re-reads the lines.
10. **Category in the edit form.** **Done** (818 tests pass):
    - A Category dropdown in the edit form moves a recipe to another category
      (the stored recipe and the list both change). The first version listed only
      the categories already in use, so with one category it was a one-item list;
      it now comes from a fixed list.
    - The list is shared by the whole family, so it is the reviewed file
      `config/categories.yaml` and not a personal setting: Beverages, Breads and
      Starches, Breakfasts, Chutneys and Sauces, Desserts, Lunches, Main Dishes,
      Snacks, Vegetable Sides, Other. Diets such as vegan, keto and raw are tags,
      not categories (they go with the diet tags in step 4). Nobody can add a
      category. A missing or malformed file stops the app with a message.
    - Photo upload offers the same list and files into Other by default (it was
      Uploaded). A recipe in an old category keeps it, selectable, until moved.
      A `Vegetables` folder and the `Salad` label now become Vegetable Sides.
    - A slip while doing this: a text replace meant to remove an unwanted
      setting from the config files also deleted everything below `sections:` in
      the two local ignored files. They were rebuilt from the example file and the
      earlier text; the `processing`, `logging` and `parsing` settings are now the
      example's, so a personal change there would need redoing. The committed
      example file was restored from git and never changed.
11. **Delete and merge** for the recipes a person contributed. **Done** (840
    tests pass, coverage 91%, ruff and ty clean). Delete was tried in a browser
    and works. The first merge (keep one recipe, fold the other in) was tried on
    two dosa recipes and rejected the same day: the copy with the measured salt
    and oil was the one deleted. Replaced by a side-by-side merge (below).
    - Delete: a confirm page, then the recipe, everyone's ratings of it and its
      photo file are erased for good (decided: no undo). The id is recorded in
      `deleted_recipes` so importing the original file again does not bring it
      back.
    - Merge: choose another of your own recipes (the likeliest copies first by
      title) and the two are shown side by side. Each detail (title, category,
      source, servings, times, tags, directions, notes) has a choice of the left
      or the right, and tags and notes also "both". The ingredient lists are lined
      up one row per ingredient: identical lines share a row, and lines for the
      same food (`salt to taste` and `1 tsp salt`, matched by name) share a row
      whose default is the line with an amount; a line only one recipe has is kept
      by default; every row can be left out. The left recipe (the one you started
      from) is kept and the right one is deleted for good when you press the
      button, after the same checks as an edit (a merged recipe with no title or
      no ingredient comes back to the page with what to fix). Its source files are
      added, and its ratings and photo move over where the kept recipe has none.
      Logic in `recipe_merge.py`.
    - Owner only for both recipes: 404 if the user can't see a recipe, 403 if they
      can but don't own it. Logic in `recipe_merge.py` (plain dicts) and
      `webapp_db.merge_recipes` and `delete_recipe`.
12. **Templates in their own folder.** **Done**: the nine HTML pages moved from
    beside the Python modules to `src/astras_recipe_app/templates/`, with the
    template folder, package data and layout in `CODE_STANDARDS.md` following. No
    file contents changed. File names kept (with the `_template` suffix).

---

## Next Session Plan (2026-12-08) — clean up the real recipe data

Goal: re-ingest the local source folder (`${RECIPE_DIR}`) into a **fresh,
empty** output folder (`${JSON_RECIPE_DIR}`) and rebuild `webapp.db` with
`--reset`, so the web app stops
showing fake recipes. Do these first, roughly in order:

1. **Skip dish photos.** Before OCR, check how much readable text an image
   has (`pytesseract.image_to_data` word confidences); too few confident
   words → treat it as a dish photo, skip it, and list it in a report
   (feeds the deferred dish-photo feature). Glance at the 37 `.jpg` files
   to choose the threshold.
2. **Add `.htm`/`.html` and `.rtf` readers** (~450 files currently skipped).
   - HTML: many recipe sites embed a schema.org `Recipe` block (JSON-LD)
     with title, ingredients, steps and servings already separated — use
     it when present (best quality), otherwise fall back to the page text.
   - RTF: convert to text with LibreOffice, same as `.doc` today.
   - The 133 `.links` files are not recipes — leave them out.
3. **Cross-format duplicates.** 🟢 Done 2026-12-09 for supported formats
   (`recipe_dedup.py`, see Session Log); re-run after step 2. Current dedup only catches exact parsed
   matches or the same file + title. The same recipe saved as `.htm` and
   `.docx` parses slightly differently, so it would become two recipes.
   Add near-duplicate detection (normalized title + ingredient overlap) that
   **flags pairs for review** rather than merging automatically.
4. **Quality report, then fix the most common bugs.** After the run,
   generate a report: recipes with no ingredients or instructions,
   suspicious titles, unmatched ingredients, parsing debris in ingredient
   names. Fix the biggest categories first (likely: leftover words in
   `normalized_name`, missing metric/count units in `UNIT_MAP`), add a
   regression test for each using real examples, re-run. This report is
   also the Phase 3 batch view of unmatched ingredients.

Each step gets tests per `docs/CODE_STANDARDS.md`. Steps 1–3 run against
copies or scratch output first; the real folder is only ever read.

**App follow-ups** (found in the 2026-12-09 app check, see Session Log):
- **43 recipe-book recipes aren't listed:** they're in `Collections` with no
  `Category:` line, or category Menu (e.g. Thanksgiving Menu). Give them a
  section (a `Category:` line, or a guess from the title) or leave them out.
- **Whole guides read as one recipe:** "Recapping What To Eat" (Vegan Keto,
  800+ lines), "Food" (Raw). A size limit (say over 60 steps) could flag them.
- ~~Mixed numbers split wrongly~~ and ~~nutrition stored but not shown~~:
  done on `feat/nutrition-info` (2026-12-11 entry).
- **More recipes with nutrition:** 83 recipes are missing only one
  ingredient. See `data/nutrition_review.md`; add portion weights (almond
  flour, cashews and shredded coconut by the cup, chia by the tablespoon)
  and reviewed aliases.
- **Keto Chocolate Eclairs:** a PDF page footer interrupts the stated
  nutrition, so fiber (1.9 g) isn't read and the "As written" text shows the
  footer.
- The page lists source files with full local paths; fine locally, hide or
  shorten them before hosting.

**Recipe data follow-up:**
- **15 source files are skipped as unreadable** (2026-12-15 scan): 9 `.odt` files
  the XML library refuses (an external reference in the file, so
  `ExternalReferenceForbidden`) and 6 `.pdf` files pdfminer cannot read. Find
  which they are (`recipe_dedup` lists unreadable files in its report), check
  whether they hold recipes, and re-save them or read them another way.
- **Add serving counts to the recipes.** Most recipes have none (601 of 669
  in the 2026-12-11 folder), and a meal plan can't scale a recipe without
  one, so today each needs a `serving_overrides` entry in the menu file. This
  is data preparation (add a `Servings:` or `Yield:` line to the source
  recipe files), not a program change.
- **Merge versions of the same recipe (manual cleanup).** Many dishes have
  numbered versions in one section: "Tortilla Soup" (dried beans cooked
  from scratch) and "Tortilla Soup 2" (canned beans) are one dish and
  should become one recipe, with the bean choice as a variation. Deciding
  which versions are the same dish, and how to write the merged recipe,
  needs a person, so this is a manual pass over the numbered recipes
  (`Kitchiri` has five, `Holiday Rice` and `Noodle Casserole` four).
- **Hand edits to generated folders are lost on rebuild.** The 2026-12-11
  folder was edited after it was built (Chickpea Crepes, Tortilla Soup,
  Cilantro Chutney 4, and the Black Soybean Fudge Brownies added from an
  HTML page). Make changes in the source recipe files instead.

**Code standards follow-up:**
- ~~**Docstrings for every externally visible function**~~ Done 2026-12-15 on
  `feat/code-standards`: ruff's D101, D102 and D103 are on, and the 43 missing
  docstrings are written (the earlier count of 47 was an estimate).
- ~~**Decide on a code organization**~~ Decided 2026-12-15: the target layout
  (`astras-recipe-app/`, package `src/astras_recipe_app/`, tests as
  `tests/<module>_test.py`) is in `docs/CODE_STANDARDS.md` section 7, and the
  code was moved into it on 2026-12-15 (same PR). The top folder is still
  `recipe_project`; rename it when the project gets its own repository.
- **Other standards still open** (marked 🟡 or ⏳ in the standards): versioned
  database migrations, and the layout details (the top folder is still
  `recipe_project`, module names are today's).

**Medium priority:**
- **Add menus to the app** (roadmap step 5). Meal plans as their own kind of
  page (a week of meals linking to recipes), not mixed into the recipe list.
  The `Menus` folder is hidden from the recipe list until this exists. Also
  menus by day and meal, each meal with its own servings (deferred
  2026-12-13).

**Low priority** (after the app is up and running):
- **Extract recipes from the menu documents** (`Menus\*.odt`, `.docx`): each
  weekly plan holds several full recipes, but split as recipes it gives 176
  pieces, many junk. Issues seen 2026-12-09:
  - Plan headings read as recipes ("Weekly Meal Plan", "Batch Cooking Order",
    "Grocery List", "Daily Assembly", "Sheet1").
  - Recipe parts split off as recipes of their own ("Portion" ×6, "Use" ×3,
    "Storage", "Topping", "Dressing", "Onion", "Nutrition" ×4).
  - Numbered and emoji prefixes in titles ("2. Kadhi", "3️⃣ Tofu Vegetable
    Coconut Curry (7 Servings)", "⭐ Masala Broth Sauce", "? 2. Carrot–Daikon
    Masala Mix").
  - The same recipe repeated across weeks ("Arugula–Walnut Pesto" ×3,
    "Smoky Tempeh" ×2, "Keto Coconut Macaroons" ×2): dedup should merge them.
  - Some files in `Menus` aren't menus or recipes: a job-related message, diet
    discussions about a friend's health, a transition-diet checklist. Keep
    them out of the app (they shouldn't be hosted); moving them out of
    `Menus` would be simplest.
  - `Ideas and Menus` (4 pieces, none recipes) needs the same treatment.
- **Clean up duplicate recipes in the source files.** `recipe_dedup.py` lists
  the ones it can't decide in `review_list.md`. `data/dedup_decisions.json` (no
  longer read by the program) records the earlier choices.
- Dedup follow-ups found while reviewing:
  - Ignore section labels ("Notes", "Serving suggestion") when comparing
    copies, so pairs like Amaranth Granola differ only by real content.
  - Parse `Source:` lines into `author`.
  - Other "Meat Free Keto" meal-plan blocks remain
    (`VeganKetoRegular4Week2019.pdf`, `veganketoquickstart2019.pdf`,
    `MeatFreeKeto2019.pdf`, "Recapping What To Eat"); only two were ignored.
  - Non-recipe pieces still listed in Raw ("Food", "Breakfast:", a
    third-party meal plan PDF) and Other ("Chocolate Fudge Bars" is a whole catering
    document, "Option 2: From Scratch-Cooked Chickpeas").
  - Some recipes still read with 0 steps. Fixed 2026-12-11: a bare
    "Preparation" heading, and a cooking-step sentence in the ingredient list
    with no amounts after it, now start the method (Apple Cinnamon Pancakes 2,
    Spring Onion Potato Cake, Weekly Meal Plan — 10 Servings). Still open:
    - Instant Pot Millet–Chia and Millet & Lentil Pilaf: most of the method
      is still read as ingredients (short steps like "Rinse the millet very
      well" with no period). A heading like "Instant Pot Batch Method" would
      start it, but then the splitter reads Title-Case lines in the method
      ("Millet", "Water") as new recipe titles. Needs a splitter change
      (a title should be followed by ingredients or a heading) and a
      before/after check over the whole collection.
    - Keto Chocolate Eclairs (PDF lost its two columns: "EQUIPMENT
      INSTRUCTIONS"), Paneer & Vegetable Kabobs, Fried Plantains,
      "Cheesy" Risotto: no method found.
    - Interleaved formats repeat ingredients inside the method ("In a large
      mixing bowl, combine: 1 cup flour ..."), so those lines stay in the
      ingredient list twice.
  - Near-identical numbered pairs to merge or keep: Holiday Rice / 2,
    Baingan Bertha / 2, Basil Walnut Pesto / 2, Chickpea Fudge / 2.

---

## Session Log

### 2026-12-27 — What comes next (`feat/ai-photo-reading`)

- **Decided:** GPT-6.1 Terra reads recipes from photos. The spelling list and the 155 meal-plan
  recipes move to after search.
- **Added to phase 2:** adding a recipe by voice (Project Plan, step 7).
- **Order of work:**
  1. Fix the review comment on PR #6 on `feat/user-features`: merging two recipes loses a
     person's experience or stars when each copy has only one of them. Then merge the fix up
     through the later branches.
  2. Open PRs for `feat/add-recipes` and `fix/tester-feedback`, which have none, and merge all
     the open PRs in order once reviewed.
  3. Finish photo reading with Terra, on its own branch: harder photos, the safety nets, the
     app, and OpenAI named on the privacy page.
  4. Search.

### 2026-12-27 — More tester feedback: buttons, categories, keto (`fix/tester-feedback`)

- **Ways to add a recipe are buttons** on the home page, full width on a phone. As links in a
  line of text they were easy to miss.
- **Categories are closed drop-downs** on the home page, so all of them fit without scrolling
  through every beverage first. They are open when a filter such as My 5 stars is on.
  Drop-downs were chosen over separate pages: no extra page to load, and no script.
- **Keto is worked out** (`dietary_rules.shown_tags`) at 5 g of net carbs or less per serving.
  - It is worked out when the recipe is shown, not saved with it, so it covers the recipes already
    on the site and follows the nutrition when that changes. The edit form shows only typed tags.
  - Amounts for a whole recipe are divided by its servings. With no servings, or when the recipe
    doesn't say how much its numbers are for, there is no tag, unless the whole recipe is within
    5 g. A keto tag someone typed always stays.
  - In the local copy 3 of 425 recipes get it, because few have net carbs per serving.
- **For search** (planned, not built): category and tags were already in the search plan; the most
  net carbs and the most calories per serving are added to it.

### 2026-12-26 — Whole recipes from photos: OpenAI models (`feat/ai-photo-reading`)

With Bedrock blocked (entry below), the same 5 ground-truth photos went through OpenAI's own
API: the model reads the photo as a whole and returns title, servings, ingredients, steps and
notes as structured fields. Scored the same way as Tesseract and Textract (50 ingredient lines):

| Reader | Exact | Close | Wrong amount | Wrong or missing | Junk words | Titles | Cost, 5 photos |
|---|---|---|---|---|---|---|---|
| **GPT-6.1 Terra** | **48** | 2 | **0** | **0** | 49 | **5 of 5** | about 3 cents |
| GPT-6.3 Astra | 48 | 2 | 0 | 0 | 49 | 5 of 5 | about 19 cents |
| Tesseract (the app today) | 40 | 2 | 1 | 7 | 169 | 2 of 5 | free |
| Textract, layout | 42 | 3 | 3 | 2 | 412 | 1 of 5 | about 3 cents |

- **Both models read everything,** including the handwritten card Tesseract can't read and
  the curved page where Textract lost an ingredient.
- **The 2 close lines** are the same for both: "powdered vanella" on the handwritten card
  (USDA matching would flag it as not recognized) and "1 (15-ounce…" with an added space.
- **The junk words are extras, not misreadings:** the cookie site's "4.98 from 109 votes",
  "Step 1 … Step 7" labels and a "TIP" heading.
- Other differences are formatting: lines the page wrapped are joined, the page number is
  dropped, and "Makes 2½ dozen" goes to servings instead of the last step.
- **Cost from the saved token counts:** Terra about 2,800 tokens in and 650 out per photo, so
  about 0.6 cents a photo at $1 / $5 per million tokens. At 100 photos a day that is about
  $18 a month, under the $20 budget. Astra ($8 / $40) costs about six times as much for the
  same result here.
- **Recommended: GPT-6.1 Terra** for reading photos (chosen Dec 27). Nutrition stays the
  app's USDA calculation and diet tags stay rule-based; a model's nutrition guess can't be
  checked.
  The model could later suggest descriptive tags ("dessert", "Thai") for the owner to confirm.
- **Before the app depends on it:** try Terra on a few harder photos (faded handwriting, a
  stained card, a photo taken at an angle), and build the safety nets in Project Plan item 10
  first. The server would use an OpenAI key instead of AWS until the Bedrock limits are lifted.

### 2026-12-23 to 26 — Bedrock refuses every model: daily token limits of 0 (`feat/ai-photo-reading`)

The model experiment (next step of the entry below) couldn't run: Bedrock refused every model
tried, with "not available for this account". Tried in us-east-1: Claude Opus 5.5 (in the
script and the console playground), OpenAI GPT-6.3 Astra, GPT-5.5, GPT-5.6 Luna and the other
current OpenAI models, on both the `bedrock-runtime` API and the OpenAI-compatible
`bedrock-mantle` endpoint. Claude Haiku 4.5 asked for Anthropic's use-case form instead.

What we found, step by step:

1. **Not the per-minute quotas.** GPT-5.6 Luna was refused although its mantle quotas are at
   AWS's defaults.
2. **No Marketplace agreement.** `aws bedrock get-foundation-model-availability` showed
   `agreementAvailability: NOT_AVAILABLE` for GPT-6.3 Astra, GPT-5.6 Luna and Claude Opus 5.5,
   while authorization, entitlement and region were all available. Bedrock normally makes the
   agreement on the first call; here it never had.
3. **Agreement made by hand** for GPT-6.3 Astra with `list-foundation-model-agreement-offers`
   and `create-foundation-model-agreement`. The offer is pay-per-use only, with no monthly fee
   or minimum, per million tokens: $8 input / $40 output on the global route, $8.80 / $44 on
   the US-only route, and Flex at half price. It went from PENDING to AVAILABLE within minutes.
4. **Still refused** an hour later, now with "contact AWS Sales".
5. **The real cause: daily token limits of 0.** Amazon's own Nova Lite, which needs no
   Marketplace agreement, failed with "Too many tokens per day" on an account that has used
   none. Service Quotas shows every per-model "tokens per day" quota at 0 (AWS defaults:
   hundreds of millions to billions), all marked **Not adjustable**. The overall
   "Cross-Model Max Tokens Per Day" is 150,000,000 (default 700,000,000). AWS sets newer
   accounts up this way until it clears them.

**Status:** an Account and billing support case is open, with these findings, asking AWS to
lift the daily limits for low volume (about 100 images a day). Only support can change
quotas marked Not adjustable. **Next:** run the experiment through OpenAI's own API, outside
AWS, so its results don't wait on the case. The app can move to Bedrock once the limits are
lifted.

### 2026-12-22 to 23 — Whole recipes from photos: Tesseract vs Amazon Textract (`feat/ai-photo-reading`)

Tester feedback: photos give the gist of a recipe, but some ingredients come out missing or
garbled. So this compares whole recipes, not only fractions. Five photos in `docs/tmp` have a
hand-checked copy beside them (`<photo>.txt`) as the ground truth: a curved cookbook page, a
handwritten card, two phone screenshots of recipe websites and a printed cookbook page. Each
reader's output was scored against their 50 ingredient lines:

| Reader | Exact | Close (a typo or two) | Wrong amount | Wrong or missing | Junk words | Titles |
|---|---|---|---|---|---|---|
| Tesseract (the app today) | 40 | 2 | 1 | 7 | 169 | 2 of 5 |
| Textract, plain lines | 29 | 7 | 4 | 10 | 441 | 2 of 5 |
| Textract, layout (reading order) | 42 | 3 | 3 | 2 | 412 | 1 of 5 |

- **Handwriting:** Tesseract reads nothing on the handwritten card (all 7 lines missing).
  Textract reads it, but "1 T" (tablespoon) came out as "it" twice and "chia" as "chier".
- **Curved cookbook page:** Textract is worse than Tesseract. It lost the first ingredient
  (the can of soybeans), dropped the ¼ in "¼ cup chia seeds" and scrambled the steps ("sheet
  Preheat with the parchment oven to 350°F paper").
- **Junk:** Textract adds over twice as many words that aren't on the page.
- Textract's plain mode mixes two-column pages together; only its layout mode is usable.
- Tesseract's one wrong amount: "½ c. butter" read as "c. butter".
- The step and note scores (95–98% of words for every reader) are too generous to compare
  them: they credit words in order even inside scrambled sentences. The ingredient counts
  are the reliable measure.
- **Conclusion so far:** Textract is not clearly better than today's reader: better on
  handwriting, worse on curved pages and junk. Cost was about 3 cents for the 5 photos.

**Next: Claude on Amazon Bedrock**, reading the recipe from the photo as a whole (title,
ingredients and steps returned as structured text). The run was refused at first: the AWS
account had not yet submitted Anthropic's one-time use-case form, which Bedrock requires
before any Claude model; it is being filed on Dec 23. Once access is active, the same
5 photos are scored the same way. If Claude is clearly better, the app would need a
fallback for a photo the model declines, and the server's AWS key one more permission.

The experiment scripts are throwaway and stay outside the repo. Nothing in the app changed.

### 2026-12-21 — Reading fractions in photos (`fix/tester-feedback`)

Moved ahead of the spelling list and search: photos read almost no fractions. Measured on 8
photos in `docs/tmp` with 26 fractions (19 printed as one character such as ¼, 3 written
with a slash, 4 handwritten), counting each amount read right on its line:

| Option | Right | Wrong amounts |
|---|---|---|
| Today | 4 | 0 (only those with a slash, and one ⅔) |
| Reading the full-size photo | 3 | 1: ¼ cup read as "1 cup" |
| Tesseract's larger model (tessdata_best) | 3 | 1: ⅔ read as "2/5" |
| Reading each amount again, enlarged, fractions allowed | 2 | 0 |
| **Reading each amount again, digit by digit** | **19** | **0** |

- **Why Tesseract fails:** its English model barely knows ¼, ½ and the others. It finds
  where they are but reads ½ as "¥", "Y%" or "¥Y2", ¼ as "%" or "¥,", and 1½ as "1%" or
  "1/2". A larger photo or model doesn't help; single digits it reads well.
- **What was built** (`fraction_reader.py`, used by `photo_reader.py`):
  1. A word where an amount belongs that wasn't read cleanly ("¥," before "teaspoon",
     "1/2" that may be 1½, "4" before "cup") is cut out of the page.
  2. Its marks are found: a small digit above the middle, a slash, a small digit below,
     and a full-height whole number before them.
  3. Each digit is read alone, allowing only the digits that can be there, at four sizes
     side by side in one Tesseract call; most of the reads must agree.
  4. The amount is used only when every part is read and it is a kitchen fraction (no ⅞:
     allowing 7 made the other digits read worse). Otherwise the word stays and the edit
     form asks for it, as before. A ½ whose "1" can't be read gives nothing, not ½.
  5. It is written as a fraction character ("1½ teaspoons"), which sorting, nutrition and
     menus already understand.
- **Result in the app:** 19 of 22 printed fractions; the text before and after was compared
  word by word, and only fraction words changed, all correctly. Still missed: the ½ on the
  gazpacho page, a ½ read as "Ve", "2½ dozen" on a line Tesseract skipped, and handwriting.
  Tuned on these 8 photos, so other cookbooks will likely do somewhat worse: to check on a
  few new photos once it is on the server.
- **Time:** about 2 to 6 seconds more for a page with many fractions, on the laptop. The
  closer read stops when less than 3 seconds of the photo's time are left, keeping what it
  has read, so it can't make a photo time out. No new installs, and the cut-outs are tiny.
- **Amazon Textract** (about 1.2 cents to test) was not tried: the free method reads
  printed fractions well. It would mostly help handwritten cards, if there are many.

### 2026-12-21 — Tester fixes: stray characters, Cancel on a draft, own stars (`fix/tester-feedback`)

- **Stray characters:** when a photo is read, arrows, play buttons, emoji and lone `<` `>`
  marks are left out, and a line that was only a website button ("< Back", "Next →") is
  dropped. Fractions, the degree sign and bullets stay. Pasted text is kept as written.
- **Cancel on a new draft:** until a draft from a photo, pasted text or a text file is first
  saved, the edit form's Cancel throws it away with its photo (a note under the buttons says
  so). This still works after a Save that failed for a missing title. Once saved, Cancel
  only goes back, and recipes from the collection are never thrown away this way.
- **Own stars:** contributors can star their own recipes, so the 5-star list includes them.
  Their stars are private unless "Show my stars to the family" is on; then the family sees
  them under "What the family says", marked "(shared it)". The contributor's experience is
  still always shown.

### 2026-12-21 — Tester fixes: ranges, grocery totals, liters (`feat/add-recipes`)

- **Plan agreed** for the tester's feedback (Project_Plan.md, step 4): own stars private with a
  switch, spelling as a list under each box, the 155 meal-plan recipes imported as private, and
  these fixes before search; fractions after the invitation.
- **Ranges:** the recipe page now shows each ingredient as written, so "2-4 Tbsp" is no longer
  shown as "2 tbsp (range: 2-4)". This also fixes the recipes already on the site, without
  changing their data. Nutrition counts the middle of a range; it changes when a recipe's
  nutrition is next calculated on the laptop.
- **Grocery list:** spoons and cups of the same ingredient add up into one line, in the
  largest unit written that makes at least 1 (3 cups + 1 tbsp of oats is 3 1/16 cups).
  Recipe lines in menus now say "1 1/2 cups", not "1 1/2 cup".
- **Liters** are written out in menus ("2 liters").

### 2026-12-20 — First family tester's feedback on the live site

What the tester reported, and what was found. The work is listed in Project_Plan.md, step 4,
"Fixes from the first tester".

- **Fractions in photos read badly.** Known: on three test pages none of the 8 small fractions
  was read. Reading the original photo instead of the 3,000 px grey copy is possible, but it
  isn't likely to help: the test pages enlarged 1.5 and 2 times still read 0 of 8 fractions,
  because Tesseract's English model barely knows the fraction characters (¼, ½). It would also
  need about 250 MB instead of 135 for each read. Two ideas are more promising, and need trying
  out first: (1) fill in an amount from the metric one beside it, "? cup (60 ml)" being ¼ cup;
  (2) read the amount at the start of each ingredient line a second time, enlarged, with only
  digits and fraction characters allowed.
- **"2-4 Tbsp" became 2 Tbsp.** A range keeps its lower number and has the range in its notes
  (`ingredient_parsing.py`), the same as for servings. Asked for: keep the range as written, and
  use the middle (3 Tbsp) for nutrition.
- **Why split ingredients into amount, unit, name and preparation?** These parts are what the
  app uses to calculate nutrition, scale a recipe for a menu, add up the grocery list and sort
  it by store section, guess the diet tags, merge two recipes, and (planned) the fridge search.
  The preparation ("diced") is kept apart so the grocery list says "onion", not "onion, diced".
  People only see and edit the line as written.
- **Underline words that look misspelled after OCR, without correcting them,** because foreign
  ingredient names (paneer, gochujang) would be "corrected" wrongly.
- **Contributors can't star their own recipes,** which makes the "5 stars" filter useless for
  them. This was a decision in the plan ("The contributor doesn't star their own recipe"); the
  tester asks for it to change.
- **OCR keeps characters that don't belong in a recipe,** such as navigation arrows.
- **Cancel on a new draft from a photo keeps it.** Asked for: if the draft was never saved,
  Cancel deletes the draft and its photo.
- **"Almond-Flour Cranberry-Orange Scones" isn't on the site.** It was read from a weekly meal
  plan (`Menus/20260822MealPlan.odt`), and the `Menus` folder is hidden on purpose (config.yaml:
  "weekly meal plans, not single recipes"). 155 of the 165 recipes in meal plans have no copy in
  a listed section. Showing meal plans is step 5; until then such a recipe can be added from text
  or moved into a recipe folder.
- **Later:** reading a recipe from a PDF file.

### 2026-12-20 — Two-page recipes and adding a recipe from text (`feat/add-recipes`)

- **Ways to add a recipe on the site** are now: typing it in, one or two photos, and pasting text
  or choosing a `.txt` file (decided: Word and PDF files are left out; open them and paste).
- **Two photos are one recipe:** "Page 2" is optional on the upload page. Both are read in order
  by the same helper in one turn, and kept as one picture with the pages one above the other, so
  deleting it, the 15-day limit and the backups work as before. A step that runs on to the next
  page is joined. A second page takes its 30 seconds of reading out of the 60-second wait, so the
  whole request still ends inside Cloudflare's 100 seconds.
- **Tried on two real two-page recipes:** both became one draft with every step in order (8 of 8
  for the palak tofu), in about 11 seconds and at most 141 MB on the laptop.
- **Text is sorted like a photographed page,** but its amounts are taken as written, its headings
  are trusted and each line is its own ingredient. An introduction, a greeting or a sign-off goes
  into the notes; nothing is thrown away. The laptop importer's parser was not used because it
  drops anything above the "Ingredients" heading.
- **Limits:** 50,000 characters, a 200 KB file (under Nginx's 256 KB), text files from Windows, a
  Mac or old Notepad. A paste made to be slow takes under a second.

### 2026-12-20 — Reading two-column and curved cookbook pages (`feat/add-recipes`)

- **The page is laid out flat before it is read** (`page_layout.py`): the light is evened out, each
  column and paragraph is found, put in reading order and straightened, and Tesseract reads them
  as one column. Pages stored sideways or upside down are turned. Only Pillow is needed.
- **The text is sorted by what its lines say** (`page_sorting.py`), because cookbook pages rarely
  have an "Ingredients" heading. Servings, times and nutrition are read too, and whatever can't be
  sorted goes into the notes, so nothing that was read is thrown away.
- **Words read correctly on three test pages,** before and after: curved burger page 62% → 92%,
  flatter burger page 88% → 97%, sideways tofu page 25% → 97%. All three gave a draft with the
  right title, every ingredient and the steps in order.
- **Small fractions are still not read:** none of the 8 on those pages. A wrong amount is worse than
  a gap, so an amount that can't be right ("4 cup") becomes `?`, and the edit form asks for it.
  A misread that looks possible can still get through, so amounts need checking against the photo.
- **Photos of food are still refused** as having no writing (five of five).
- **Cost:** 2 to 3 seconds and at most 133 MB on the laptop. Not yet timed on the server.

### 2026-12-20 — Photo deletion, nutrition by hand, recipe page layout (`feat/add-recipes`)

- **Photos are only needed until the text is corrected** (decided). After each save of a recipe
  that still has its photo, the page offers to delete it.
- **Photos are deleted after 15 days** even if nobody clicks, to save space (`photo_days` in the
  config, `photo_cleanup.py`). The upload page says so, with the number from that setting. The
  backups keep a deleted photo for up to another 45 days.
- **Nutrition can be typed in** in the edit form, for a serving or the whole recipe. Typed
  numbers replace calculated or stated ones and stay when the ingredients change. The app
  still can't calculate them: the USDA data isn't on the server.
- **Recipe page:** sharing and rating moved to a box on the right (below the recipe on a phone),
  "Someone else made it" is shorter, and the contributor's "Shown to the family" tick is gone.
- **Download JSON** is for the recipe's owner only, because the file names the original document.

### 2026-12-20 — Adding recipes from photos on the server (`feat/add-recipes`)

- **One photo is read at a time,** three wait, one per person (`photo_queue.py`). Reading
  happens in a helper process with a 30-second limit (`photo_reader.py`), which is the only
  place an uploaded file is opened.
- **The wait is capped at 60 seconds,** so waiting and reading end before Cloudflare's
  100-second limit. The plan's three slots alone would have allowed 120.
- **The photo kept is now a grey copy,** at most 3,000 px and without the phone's hidden
  details such as location. The original file is not stored.
- **Tried with the real Tesseract in a browser:** a 6.2 MB phone photo of a cookbook page
  opened as a draft in 2 seconds with the right title. The page's two columns and curve left no
  usable ingredient lines and garbled steps (fixed the same day, above). Six uploads at once gave four drafts
  one after another, one "still being read" and one "try again in a minute".
- **Not done:** a storage limit per person, and recipes on two pages.

### 2026-12-20 — Typing in a new recipe (`feat/add-recipes`)

- **Found by the first family tester:** there was no way to add a recipe without a photo, and
  photo upload is off on the server. `/recipes/new` is now the edit form, empty. The title, a
  category and one ingredient are required; the recipe starts private and belongs to whoever
  typed it. Saving the identical form twice keeps one copy.

### 2026-12-20 — Restore drill and the recipe app's server files (`feat/hosting`)

- **Restore drill passed:** last night's backup restored on the server with the right users.
- **The recipe app's Cognito sign-in works with the real pool,** tried on the laptop with Google.
  The laptop's database had no recipe owners (it predated them); importing the 2026-12-12
  consolidated folder again gave all 425 recipes an owner.
- **The recipe app is live with all 425 recipes,** checked signed in on a computer and a phone,
  and backed up. Edits now happen on the site, not on the laptop.
- **How to add people** is written down in `docs/Adding_People.md`. The server emails the admins
  when someone is waiting for approval (`notify_admins.py`), at most once an hour, with their
  number only, because strangers choose their own names.
- **The server files now run the recipe app** instead of the prototype; steps in
  `deploy/README.md`. Photo upload is off there (`photo_upload: false`) until the OCR queue is
  built. Found on the way: one recipe's edit form is 73 KB, over Nginx's old 64 KB limit (now
  256 KB), and the content policy blocked the print button's inline script (now a file).

### 2026-12-19 — Traffic limits, privacy policy and the recipe app's sign-in (`feat/hosting`)

- **Traffic limits, hourly instead of a constant slow speed.** The server counts everything it
  sends and receives once a minute. Past 2 GB in an hour the Tunnel pauses until the next hour;
  past 1.5 TB in a month it stays off until the next month; sending is capped at 50 Mbit/s. This
  replaces the planned 4 Mbit/s cap, which would have made every photo slow, and the cutoff
  planned for after launch. If the check fails, the site goes offline rather than run uncounted.
- **Privacy policy** at `/privacy`, public, for Google sign-in.
- **Google sign-in works** on the prototype.
- **The recipe app has the Cognito sign-in.** The prototype's sign-in pages, request limits and
  forged-post check moved to `signin_routes.py`, which both apps use. `auth.mode` is `cognito` or
  `dev`; the app doesn't start without one, or with `dev` and a server's settings, and the
  stand-in's pages don't exist in `cognito` mode.
- **Nightly backups to S3, built but not set up yet** (`backup.py`, `deploy/backup-bucket.yaml`).
  A checked copy of the database every night, and each photo only when new or about to expire.
  The server's key can add and list backups but not read or delete them. AWS emails the admins
  when no success is reported for over a day, so a server that is down can't hide a missed one.
- **Decided:** this goes in the hosting PR, whose review waits for it; backups go to S3; Admin B's
  access is put off.

### 2026-12-17 to 18 — Hosting and the sign-in prototype (`feat/hosting`)

Built on `feat/user-features`. Description: `docs/pull_requests/07-hosting.md`; the decisions and
their reasons are in `docs/Hosting_Decision_Plan.md`.

- **Hosting decided (Dec 17 meeting).** Cloudflare for the domain, DNS (DNSSEC on) and the
  Tunnel; AWS Cognito for sign-in (Cloudflare Access rejected as not the long-term product);
  Lightsail in Virginia, upgraded to 1 GB; nightly backups to R2 or S3 kept 30 days. Both
  admins have identical full access. Protection in layers, from the Cloudflare edge to an
  automatic cutoff.
- **Prototype exception.** A sign-in-only prototype may go public before the bandwidth layers,
  with test users only and no uploads, once the budget alert, network alarm and request limits
  exist. It ends before any real recipe or family member is added.
- **Built, in the app package so the real app reuses it:** Cognito identities and approval on
  `users`; approval and admin only by `manage_users` over SSH; revocable 14-day sessions stored
  as hashes; Cognito sign-in with PKCE and full ID token checks (PyJWT); a same-origin check on
  requests that change something; per-address and overall request limits; the prototype app
  with its own database; the `deploy/` server files and install guide.
- **Live on Dec 18** at the bare domain, through the Tunnel. Acceptance tests passed: refusals
  for signed-out, forged and cross-site requests; two test users approved and signed in at
  once; the app's limit counted the real visitor address; the Cloudflare rule (50 per 10
  seconds) and Nginx both refused a burst; everything came back after a reboot.
- **Measured:** the server has 590 MB available at rest and the prototype uses about 73 MB; the
  plan allows 2 TB of transfer a month. OCR on the laptop peaked at about 250 MB with original
  photos and about 155 MB with browser-shrunk grayscale ones, so the OCR plan is one at a time
  with three waiting and photos shrunk in the browser (not built yet).
- **Problems found and fixed:** the Cognito app client lacked the `profile` scope; the allowed
  sign-out URL needs its trailing slash; Cognito sends no reset email to a user who never
  finished the first sign-in (an admin sets a temporary password); an Nginx reload left the
  default site's port 80 open (the guide now restarts); a screenshot showed the client and
  session secrets, so both were replaced.
- **Account values stay out of the repository:** the domain, Cognito IDs and server details are
  in `docs/tmp/`, which git ignores.
- **Left:** Admin B's access to the server, Google sign-in, the real app on Cognito sign-in,
  backups and the restore drill, the outbound speed cap and the automatic cutoff, and the OCR
  queue.

### 2026-12-15 — Code standards (`feat/code-standards`)

Built on `fix/pr-feedback` (the fourth PR, waiting for review). Description:
`docs/pull_requests/05-code-standards.md`.

- **Contributor comes from the config.** A required `contributor` in
  `config/config.yaml` replaces a hard-coded name. When it is missing or
  blank, ingest (and `recipe_dedup` when it writes a consolidated collection)
  asks for a name at the terminal (for that run only), and stops with an error
  when nobody can answer. Found in review: dedup output had no contributor at
  all after the name was removed from the parser; fixed the same day. The example config has a `User 1`
  placeholder.
- **No real names anywhere.** Besides the contributor, the names of a recipe
  author, a blog and a meal-plan author were in a code comment, two tests and
  this log; they are now made-up names (and `example.com`). The standards say
  no contributors, users or recipe authors.
- **Docstrings are checked.** Ruff's D101, D102 and D103 are on, with the
  google convention and tests exempt; 43 docstrings written in 14 modules, no
  code changes.
- **Standards extended.** Layout (the target, nothing moves yet), code
  organization, configuration, types and docstrings, errors and logging, data
  integrity, naming and visibility, branches and PRs, CI, and the coverage
  definition. Coverage is quoted as a whole percentage.
- **Both `CODE_STANDARDS.md` and `CONTRIBUTING.md`, with little overlap:**
  the standards are written to be copied to other projects; CONTRIBUTING is
  this project's setup, working loop and review.
- **Decisions:** the project is named `astras-recipe-app` (hyphens) with the
  importable package `astras_recipe_app` (underscores); tests stay
  `<module>_test.py`; the `config/` folder keeps its name; CI goes in this PR
  as its own last commit.
- **CI added** as the last commit: `.github/workflows/recipe_project.yml` runs
  pytest (with the coverage floor), ruff check, ruff format --check and ty
  check on pull requests, on Python 3.14. Tests were run on a copy holding only
  committed files first: they need no USDA data, `.env` or `config.yaml`. The
  first real run will be on this PR.
- **Layout move.** `code/` became `src/astras_recipe_app/` (a package with one
  `__init__.py`, templates and schema beside the modules); the README moved to
  the project root. Dependencies moved from the two requirements files into
  `pyproject.toml` (`pip install -e ".[dev]"`). Imports are
  `from astras_recipe_app.<module> import ...`, and scripts run as
  `python -m astras_recipe_app.<module>`. No function changed; tests, coverage
  and the checks are the same. `CONTRIBUTING.md` moved to `docs/`, and
  `CLAUDE.md` became an ignored local file.
- **Test data moved.** The three made-up format test recipes moved from
  `input_files/FormatTests/` to `tests/fixtures/format_tests/`, and the now empty
  `input_files/` is gone (with the unused `json_files/` and `pdf_files/` ignore
  lines).
- **Exceptions.** The `.docx` fallback to LibreOffice now catches only the three
  errors a damaged file raised (not a zip, a zip without the Word parts, broken
  XML); the other broad catches isolate one file or recipe from a batch, and
  ruff's `BLE001` now allows them only with a reason beside them. A read-only scan
  of the real recipe folder (2026-12-15) found no `.docx` failing (45 read), but 9
  `.odt` files rejected by the XML library for an external reference (131 read)
  and 6 `.pdf` files pdfminer could not read (40 read). Those 15 files are skipped
  with a warning today; they are listed under the recipe data follow-ups.
- **Type hints everywhere.** All functions in `src/` (about 275 hints in nine
  modules) have hints, and ruff's `ANN` rules now require them. Typing the code
  showed three things, all fixed: `load_or_build_index` crashed with an unclear
  `TypeError` when no USDA folder was configured and no cache existed (now a clear
  error); `_field_for` could return `None` where a string was needed (now raises);
  and `Document(path)` passed a `Path` where python-docx declares a string, which
  changes the error a damaged `.docx` raises (the fallback now covers it).
- **Test order.** 10 random orders, each test file on its own and reversed file
  order all pass (601 tests), and no test uses the clock, random values or the
  network. `pytest-randomly` is now a dev tool, so every run, CI included, uses a
  new order and prints its seed.
- **Python 3.14 or newer.** `requires-python` and ruff's `target-version` moved from
  3.12 to 3.14, the only version run locally and in CI, so no untested version is
  claimed. Ruff then removed two pairs of quotes in annotations and wrote
  `except TypeError, ValueError:` (valid since 3.14, PEP 758) in two places.
- **Pinned versions.** Every dependency in `pyproject.toml` is pinned to the exact
  version in use (the packages they pull in are not; a lock file is a later step),
  `httpx2` has a comment, and the CI actions are pinned to commit hashes with the
  version in a comment. A fresh install of the pins passes all four checks.
- **Where things are comes from the config.** The log file, menu documents,
  nutrition review, HTML pages and web app database are `paths` entries in
  `config.yaml` (the example config has them; a missing `log_file` means console
  only). The only location the code works out is where `config.yaml` is: the
  `ASTRAS_RECIPE_CONFIG` variable, else the project's own `config/config.yaml`,
  in `config_utils` alone. A regular install now works once that variable is set.
  `tests/code_standards_test.py` fails if a module finds a file from its own
  location, apart from `config_utils` (which finds the config file) and three
  modules that find their templates or the schema beside them, or if a data, log
  or output folder name is written in code. It is a heuristic and misses some
  cases. The standards add the rule and a PR checklist item. Fixed names stay
  by design and are documented: `.env`, `config.yaml` and the three reviewed
  data files (`food_aliases.yaml`, `food_addendum.yaml`, `grocery_sections.yaml`)
  beside it; a missing reviewed file now stops the command instead of quietly
  dropping every reviewed match. Found in a second review of the PR: the config
  path now has one name (`DEFAULT_CONFIG_PATH`), a consolidated recipe always
  gets a contributor (`recipe_dedup` refuses to write one without), and the
  nutrition settings follow one rule in every command (one shared
  `load_configured_index`): a USDA folder needs a cache setting, with neither the
  commands skip nutrition with a warning. Before, `recipe_ingest` crashed and
  `recipe_dedup` skipped silently with a misleading log line when only the folder
  was set.
- **Gitignore:** `config/config.yaml` and `docs/tmp/` are ignored; the other
  files in `config/` are tracked.

### 2026-12-14 — Review feedback fixes (`fix/pr-feedback`)

Copilot raised 14 issues on the foundation PR. Description and the full list:
`docs/pull_requests/04-pr-feedback.md`.

- **Fixed:** amounts stay distinct when recipes are compared (also "T" and "t");
  recipes are counted per source file; scripts check only the folders they use;
  a path test no longer assumes Windows.
- **Removed:** the manual deduplication decisions. Merging is automatic only,
  and results are changed by editing the source files. A rebuild of the current
  collection gives 687 recipes instead of 674 until those files are cleaned up.
  `data/dedup_decisions.json` is kept as a list of what to clean up.
- **Deferred:** threading, record ids and content hashes to roadmap step 4;
  side-by-side Word tables and heading-free recipes to step 6.

### 2026-12-13 — Menu lines, single recipes, store sections, roadmap

- **Menu lines are read.** Both cases the user asked about only worked in
  the 2026-12-11 menu because they were set up by hand. Now a line marked
  `(already have)` adds nothing (a recipe linked only from such lines gets no
  page), and any other line that isn't a recipe is a grocery item:
  `1/3 cup raspberries per serving` is multiplied by the servings, `2 lemons`
  is bought once. A line that is a recipe's title counts as that recipe.
  `additional_groceries` is refused. The 2026-12-11 menu without it
  (`data/meal_plans/20261211MealPlan_v2.json`) gave a word-for-word
  identical document.
- **One recipe:** `generate_meal_plan.py --recipe Title [--servings N]
  [--recipe-yield N]` prints the recipe and its grocery list with no menu
  page. A recipe without servings is printed as written unless
  `--recipe-yield` says how many it makes. `duration_days` is optional.
- **Store sections are global.** `config/grocery_sections.yaml` maps
  ingredient words to ten sections (the user chose the expanded set); a
  personal file (`paths.grocery_sections`) can move or add words; menus no
  longer set sections (`grocery_sections` in a menu is refused). About 86% of
  ingredient lines get a section; most of the rest is junk text (step 6).
  Items are sorted by section, then ingredient; a line without an amount is
  never added into one with an amount (`avocado, sliced (optional, to
  taste)` is listed next to `2 1/2 avocados`); the ingredient comes first
  (`pecans, chopped`); columns follow section order.
- **Configuration moved to `config/`**: `config.yaml`, `config.example.yaml`,
  `grocery_sections.yaml`, `food_aliases.yaml`, `food_addendum.yaml`. Every
  script finds `config/config.yaml` from any folder.
- **Plan rewritten:** `Project_Plan.md` moved from `code/` to `docs/`, with a
  roadmap of seven steps replacing the seven technical phases. Decisions for
  step 4 (Christmas): online with all features; personal sign-in; sharing
  `private` or `family` only (chosen people later); uploads start private;
  diet filters and a `usual_pantry` list in each profile.
- Decided to leave for later: menus by day and meal with their own servings
  (step 5). Docstring standard: its own PR (code-standards follow-up).

### 2026-12-12 — Meal plans: three parts, recipes by title

- The meal-plan document is now the menu (page 1), the scaled recipes (from
  page 2) and the two-column grocery list. The weekend batch-prep and
  daily-assembly sections are gone: the program can't plan them, and
  without an LLM it would only reprint notes typed into the menu file.
- Menu files name recipes by title (`recipes`, plus `recipe_links`,
  `serving_overrides` and `yield_override_notes`), so they keep working when
  the recipe folder is rebuilt and recipe ids change. A title found in more
  than one section gives a warning and uses the copy in a shown section;
  `"Title [Section]"` chooses one. `recipe_ids` now gives an error that says
  to use titles.
- Checked on the 2026-12-11 menu, converted to titles: the same five recipes
  and the same grocery list as by id, with warnings for Chickpea Crepes
  (Breakfasts, Testing) and Cilantro Chutney (Chutneys and Sauces,
  Collections, Menus).
- A CLI test compared the print date with the day it was written; it now
  pins the date.
- Rebuilt the recipes into a 2026-12-12 folder (676 recipes) and the app
  database from it (425 shown; backup `webapp.db.bak-20261212`). The
  rebuild showed that the 2026-12-11 title-boundary fix let PDF page
  headers ("The Art of Flavor July 10, 2007 Page 38 of 47") and one
  run-together sentence start about 30 fake recipes; those lines are no
  longer titles. "Cream of Vegetable Soup" is now its own recipe.
- Same-name recipes in a section are numbered by source file instead of by
  size, so editing a recipe can't swap "Tortilla Soup" and "Tortilla Soup
  2" (it did in the first rebuild). This renumbered many pairs once. A menu
  that names a recipe with numbered siblings now gets a warning.
- The Black Soybean Fudge Brownies existed only as a hand-made JSON and an
  HTML page the program can't read; it now has a `.txt` source in
  `Recipes/Desserts`. The 2026-12-11 menu has a title copy,
  `data/meal_plans/20261211MealPlan_titles.json`, that produces the same
  recipes and grocery list.
- Meal-plan ingredients no longer repeat a note that's already in the name
  ("onion, chopped (chopped)").

### 2026-12-11 — Manifest-based meal-plan ODT export

Added a CLI workflow that exports a menu selected outside the program; automatic
menu selection remains future work. The manifest keeps plan duration independent
from one shared target serving count for every selected recipe. Recipe yields
must be present or explicitly overridden. Scaled ingredients retain practical
fractions, round non-practical countable amounts with an in-line note, and leave
cooking times unchanged. Menu bullets can link to their matching recipe
sections, while per-serving grocery additions are multiplied by the target
servings and aggregated with recipe ingredients when names and units match.

The ODT includes first-page duration, target servings, and print date; the menu
with internal links to selected recipes; scaled recipes with original and
planned yields plus scale factors; prep and daily-assembly notes; and an
aggregated two-column grocery list. Per-serving extras such as fruit and milk
are multiplied by the target servings and combined with recipe ingredients
when names and units match. Unmapped grocery items appear under `Other`; water
is omitted and no unit conversions are inferred. Existing JSON with a missing
unit is reparsed from its raw ingredient line when possible (e.g. bunches of
cilantro).

Validation: 507 tests passed with 86.72% coverage. Ruff check, Ruff format check,
and `ty check` passed.

### 2026-12-11 — Meal-plan ODT layout and recipe boundary follow-up

Improved the ODT hierarchy with indented menu and recipe lists, spacing after
section headings, 12 pt minimum text, and page breaks before weekend prep and
the grocery list. Cooking notes, serving suggestions, notes, sources, and
dietary options render as unnumbered content parallel to the recipe steps.

The tortilla-soup contamination came from a following recipe title,
`Cream of Vegetable Soup`, not being recognized as a title because `of` was
lowercase. The parser now accepts common lowercase title particles and has a
regression test proving that subsequent recipe text is not appended to soup
instructions. The existing consolidated recipe JSON is generated data and
still needs to be rebuilt from the source collection before it reflects this
parser correction. The current ODT and its manual-edits copy were left alone.

Validation: 509 tests passed with 86.99% coverage. Ruff check, Ruff format
check, `ty check`, and `git diff --check` passed.

### 2026-12-11 — Honest nutrition information (`feat/nutrition-info`)

Recipe pages now show nutrition stated in the recipe (kept as given, with
its serving label), else a USDA calculation only when every counted
ingredient is known, else "Nutrition information not available". Unknown
amounts are never counted as zero. Phases, commits and details are in
[`pull_requests/02-nutrition-info.md`](pull_requests/02-nutrition-info.md).

Real run: `recipe_dedup.py` wrote 669 recipes to a new consolidated folder
dated 2026-12-11 (report in `data/dedup_2026-12-11`), with the USDA cache
rebuilt (version 2, 8,158 foods). `webapp.db` was backed up to
`webapp.db.bak-20261211` and re-imported with `--reset`: 423 recipes, the
other 246 in hidden sections. Nutrition: 15 stated, 23 calculated (3 per
serving, 20 per recipe), 631 unavailable (83 of them missing one
ingredient). Five more merges than on 2026-12-09 (Flax Crackers PDF and
text copies, Spinach Quiche PDF, Kitchiri (Lentil Stew) 4) are correct.

Fixes found by the run, each with tests:
- **Two ingredients on one line** (the line break between them was lost,
  as in Flax Crackers 2, whose whole run-together line had been dropped
  as optional) are split into two ingredients; the second keeps its own
  "optional". Amounts joined by
  "or", "+", "/" or a joining word stay one ingredient.
- **Stated nutrition** read in the "TOTAL FAT (g) 33" layout, and a serving
  label is no longer taken from nutrient text or a unit in parentheses.
- **Flaxseed** uses the user's package labels: whole brown (3 Tbsp = 30 g)
  and ground (2 Tbsp = 15 g).
- **Piece sizes** ("tempeh, sliced ½-inch thick", "paneer, cut into 1-inch
  cubes") move to the notes, so the food matches.

Open, deferred:
- Recipe-splitting leftovers: meal-plan pieces in Menus titled "Calories:
  540" or "Salt"; "Lasagna" (To Try) holds another recipe's ingredients; a
  line with an unclosed parenthesis isn't split (Kitchiri's "(regular green
  lentils 2 bay leaves").
- Local `code/config.yaml` still points `json_recipe_dir` at the 2026-12-09
  folder; update it to the 2026-12-11 one.

### 2026-12-10 — Preparing the first recipe-project pull request

The first PR is intended to add the local recipe-processing and read-only
browsing foundation, not a hosted family release. Draft PR scope and release
boundaries are in
[`pull_requests/01-recipe-project-foundation.md`](pull_requests/01-recipe-project-foundation.md).
The PR must not include local `code/config.yaml`; use the tracked
`code/config.example.yaml` and ignored `.env` for machine-specific recipe
paths. Personal paths have been scrubbed from the feature history and the
rewritten branch has been force-pushed to origin; the backup branch remains
local-only. Personal paths
in this log use `${RECIPE_DIR}` and
`${JSON_RECIPE_DIR}` placeholders. The current FastAPI interface is
unauthenticated and local-only; the AWS plan requires authentication before
public deployment. Nutrition output is preliminary and not ready for menu
planning. Runtime messages now use standard-library logging to the console
and an ignored rotating file at `data/logs/recipe_project.log`; the level
comes from `logging.level` in the config. Added a repeatable TestClient route
smoke test for the root redirect, recipe list/detail, and unknown-recipe
`404`, all against a disposable SQLite database. Verified with 152 passing
tests, 76.38% coverage, and clean Ruff and `ty` checks.

### 2026-12-09 (night) — Recipe list review: sections, titles, parsing

Reviewed the app's recipe list. Fixes, all general rules with tests:
- **Section names** keep their plural and spacing ("Breads and Starches",
  "Main Dishes", "Lunches"); top-level files go to "Other". Hidden sections
  moved from code to `config.yaml` (`sections.hidden`).
- **Application folders skipped** as sources (`.scriv`, `.tex`, `.html`,
  `_files`): removed the Doc, File, Pic and "Keto Butter Spritz … _File"
  sections.
- **Parser:** named ingredient lists ("DOSA PANCAKE INGREDIENTS:"), Art of
  Flavor method headings ("EARLY PREPARATION:", kept as subheadings), numbered
  steps without a heading, recipes with no headings at all, hard-wrapped steps
  joined, emoji headings, "Nutrition Estimate" blocks ignored, Word tables and
  content controls read (the Raw .docx recipes were empty before), part
  headings like "Filling"/"Spices" kept in their recipe, a file with no title
  line named after the file (Apple Pie). Many "duplicates" the review flagged
  were really misparses (one copy had 0 steps or 0 ingredients).
- **Junk dropped:** blocks with no ingredients and no steps, and unstructured
  fragments after a file's first recipe (copyright lines, tags, tips).
- **Titles:** web addresses removed (a bare address becomes its page name),
  trailing "Recipe" dropped, ALL CAPS recapitalized, lowercase first letter.
- **Same-name recipes that differ are numbered within their section**
  (Kitchiri, Kitchiri 2, Kitchiri (Lentil Stew) 3); a record whose kept copy
  is in a hidden folder takes a listed copy's section.

Per-recipe decisions (renames, merges, section moves from Other) were added to
`data/dedup_decisions.json` (23 applied, 0 problems).

**Rebuilt:** 681 recipes after dedup into
`JSONRecipes/consolidated_2026-12-09` (now `paths.json_recipe_dir`); the app
database (backup `data/webapp.db.bak-20261209b`) was re-imported with
`--reset`: 419 listed in 15 sections, 262 in hidden sections skipped. The old
output folders `JSONRecipes/consolidated` (771, built earlier today) and
`JSONRecipes/processed_files` (5,089, from the August ingest) were deleted;
both are regenerable from the sources.

**Later: folder cleanup (by hand) and collections.** The recipe folder was
reorganized: Dinners became Main Dishes; Breads and Starches and Vegetables
moved to the top (Veggies merged into Vegetables); Chutneys became Chutneys
and Sauces; Recipe Book 3, Recipe Book 4, RecipeBook, Pamphlet, Testing and
ToTry moved under `Collections`. Code and config to match:
- `config.yaml` `sections.collections` + `sections.categories`: a recipe in a
  collection takes its section from its own `Category:` line (Entree → Main
  Dishes, Soup → Main Dishes, Salad → Vegetables, Household → Other, ...);
  recipe books are never a section. The parser now keeps that line as
  `category`.
- Titles with unreadable PDF text (`(cid:603)...`) or ending in ":" ("Meat
  Free Keto:") aren't recipes.
- `data/dedup_decisions.json` paths updated for the moved files; section
  moves dropped where the folder now decides.

Test run: 674 recipes, 428 listed in 12 sections (preview refreshed). Not yet
rebuilt into the app.

**Later: no local paths (CODE_STANDARDS section 5 done).**
- `config.yaml` paths are relative to `code/` (`../../../../Recipes`,
  `../data/webapp.db`, ...), so they resolve the same from any working folder.
- Tool locations are `${LIBREOFFICE_PATH}` and `${TESSERACT_PATH}`, filled in
  from the environment or a gitignored `recipe_project/.env`; `.env.example`
  lists them. An unset variable gives None, and ingest says to set it.
- `read_file_utils.convert_doc_to_docx` takes the LibreOffice path;
  `render_recipe_html.py` takes its JSON folder from config and writes to
  `recipe_project/html_files`.
- New `tests/config_utils_test.py`. Coverage floor raised 68 → 70 (now 73%).

### 2026-12-09 (evening) — Web app rebuilt from the consolidated recipes

- `recipe_dedup.py --consolidated_dir` now also calculates nutrition on each
  merged record (after merging and review edits), when the USDA index or its
  cache exists. Nutrition is stored but the page doesn't show it (see App
  follow-ups: match rate too low).
- `import_recipes_to_db.py` gained `--json_dir`, to import from a folder other
  than the configured one; it stops if the folder doesn't exist.
- Recipe page: tags show as "vegetarian, dairy-free" instead of a Python
  list; new Dietary adaptations, Variations and Source files sections.
- Parser drops separator lines ("---") that the Recipe Book exports put
  around ingredient and direction lists.
- Ran it on the real folder: 771 consolidated recipes written to
  `Recipes\JSONRecipes\consolidated`; `webapp.db` rebuilt with `--reset`
  (backup: `data/webapp.db.bak-20261209`): 662 imported, 109 skipped
  (75 in Backup/Testing/ToTry, 34 empty records with identical content).
- Spot check: Almond Milk is one recipe merged from 10 files; Aloo Gobi and
  Aloo Gobi 2 are separate as decided; Kitchiri still has 8 entries, waiting
  in the review list.
- New tests: `render_recipe_html_test.py`, `webapp_db_test.py`, nutrition on
  consolidated records, separator lines. Coverage 68.8%; floor raised to 68.

### 2026-12-09 (later) — Deduplication policy implemented; first counts

New `recipe_dedup.py` implements the policy's safe workflow: parse source
files read-only → candidate pairs → classify → report
(`dedup_report.json`/`.md`) → optional consolidation into a **new, empty**
folder (`--consolidated_dir`). Only exact duplicates and compatible richer
copies are merged; every record keeps `sources` for all contributing files.
- **Comparison** is on normalized words, not lines: PDF line wrapping, step
  numbering (`1)`/`1.`), unit spellings (`TBSP`/`Tbsp`, `c`/`cups`), `½` vs
  `1/2`, BOMs, soft hyphens, `---` separators and PDF page footers
  (`… Page 17 of 47`) are ignored.
- **Candidates:** same normalized title (`Title:`/`RECIPE:` prefixes
  stripped; section labels like `Category: Soup` or `Main Preparation:`
  don't count as titles), same filename (single-recipe files only), or —
  for different titles — 3+ identical ingredient lines and ≥0.6 overlap.
- **Richer copy** = has every ingredient line and every instruction word of
  the other, in order, plus more — and instructions still ≥0.6 similar
  (much more text usually means the next recipe ran into the block).
  Added ingredients not marked optional go to a labeled `variations` entry
  instead of the base list. If no single copy contains all the others,
  the group goes to review.
- **Materially different** needs evidence on both sides: both copies have a
  real method (≥20 words), ingredient names overlap <0.5 of the smaller list
  and methods differ, and fewer than 3 identical ingredient lines.
  Otherwise → ambiguous (review).
- **Dietary adaptation** only from explicit statements about the recipe
  (`to make this nut-free`, `For egg-free substitute, …`,
  `VEGETARIANS: Skip …`), never from an ingredient adjective
  (`vegan gelatin`, `gluten-free flour`). Tags are added to `tags` and
  explained in `adaptations`.
- Schema: optional `sources`, `variations`, `adaptations`.
  `recipe_ingest.py`: `parse_source_file()` / `is_source_candidate()`
  extracted so both tools parse identically; module-level `config` default.
- 30 new tests (`tests/recipe_dedup_test.py`), including a check that
  source files are byte- and mtime-identical after a run. Coverage 57.6%,
  floor raised 36 → 57.

**First run on the real collection** (supported formats only: 434 files,
15 unreadable, 1,231 recipe blocks, 266 with too little content to compare):
196 exact-duplicate groups (540 extra copies — mostly `Recipe Book 3/4`
`recipesExport*.txt` backups and `ArtofFlavor.pdf`/`ArtofFlavor2.pdf`),
16 compatible richer pairs (all merged, none sent to review),
0 dietary-adaptation pairs, 3 materially different same-name pairs (Granola),
162 ambiguous pairs (23 almost identical) → 675 recipes after consolidation.

**Title extraction fixed** (found reviewing the first report; all in
`recipe_ingest.py`, with regression tests):
- `read_odt()` read only paragraphs, so a title styled as a heading was
  dropped and the description line became the title ("A frothy beverage…"
  instead of "Almond Milk"). Now reads headings and paragraphs in order.
- `Title:` / `RECIPE:` lines always start a new recipe and the label is
  stripped from the stored title (`clean_title()`); byte-order marks are
  stripped in `clean_lines()`. Before, a `Title:` line that wasn't fully
  Title Case was swallowed by the previous recipe (a big source of
  "next recipe bleeding in").
- Never titles: lines with no letters (`---`, since `"---".title()` is
  `"---"`), `Category:`/`Cuisine:` lines, lines ending in `:` ("Early
  Preparation:"), `Page N` lines. A `---` no longer counts as an instruction.
- Source/author lines above a labeled title join that recipe instead of
  becoming a one-line recipe.
- Remaining: `Raw\Sprouted Mung Salad.docx` yields only headers (text not in
  paragraphs or tables, probably text boxes); `version.txt` (Scrivener) and
  a web-page `.jpg` aren't recipes.

**Counts after the title fixes** (1,397 blocks, 245 not comparable): 209
exact groups (600 extra copies), 11 richer pairs (all merged), 0 dietary
adaptation pairs, 32 materially different same-name pairs, 212 ambiguous
(26 almost identical) → 786 recipes after consolidation. The materially
different count rose from 3 because correctly titled recipes now get
compared by name; those 32 have not been reviewed by hand yet.

**Spelling variants and review decisions** (same day, after the first review):
- New pair class `spelling_variant`: copies identical except for words where
  exactly one side is a dictionary word (`pyspellchecker`, added to
  requirements) are merged, keeping the correctly spelled copy. Real-word
  swaps ("will"/"with") and typos on both sides stay in review. Merged
  titles use the copy with the fewest misspelled words. On the real data:
  2 pairs (tumeric → turmeric in Poha, lettuse → lettuce in Tacos). Policy
  doc updated with a "Spelling variants" rule.
- `clean_title()` also cuts an `.odt` date field glued to the name
  ("Sprouted Mung Lentils2006-03-28T00:00:00Source: …").
- Review decisions: `--decisions` (default `paths.dedup_decisions`,
  `data/dedup_decisions.json`, gitignored) with keep / keep newest file /
  ignore / keep separate / title and meal-type edits. Unmatched versions are
  reported, never half-applied. `review_list.md` is now written by the tool
  and leaves decided recipes out. First 13 decisions applied: 771 recipes
  after consolidation, 76 left to review.
- 83 tests pass; coverage 62.5%, floor raised to 62.

**Known limits:** `.htm`/`.html`/`.rtf` (≈450 files) aren't read yet, so
cross-format pairs involving them are not counted. Many ambiguous pairs come
from parsing debris (next recipe bleeding into a block, template `.txt`
files whose method lands in the ingredient list, two-column PDFs gluing
ingredients together) — step 4 work. A few richer-copy `variations`
contain that debris (`Category: Candy`, `Source: …`). 9 `.odt` files fail
with `ExternalReferenceForbidden` (Manifest DTD), plus some PDFs.

### 2026-12-09 — Local recipe file deduplication policy

Added [`LOCAL_RECIPE_FILE_DEDUPLICATION_POLICY.md`](LOCAL_RECIPE_FILE_DEDUPLICATION_POLICY.md)
to define deduplication for local source files only; app and database
deduplication are explicitly out of scope. The policy compares parsed recipes
across formats, keeps exact duplicates as one local recipe with all source
references, prefers compatible richer copies, records clear dietary
substitutions as searchable adaptations (for example, an egg-free note makes
the recipe searchable as egg-free), keeps materially different recipes
separate, and sends ambiguous pairs for review. Original source files remain
untouched.

### 2026-12-07 (lint cleanup) — ruff and ty baselines burned down to zero

All 34 `ruff check` errors and 3 `ty` errors fixed; `pre-commit run
--all-files` passes all three hooks. 23 tests pass, coverage 36.86%.
- **Star imports removed** (F403/F405): `recipe_ingest.py` now imports its
  six names explicitly. `read_file_utils.py`'s `from ingredient_parsing
  import *` was unused there — `recipe_ingest.py` had been getting
  `parse_ingredient_line` through it indirectly; it now imports it from
  `ingredient_parsing` directly.
- **`webapp.py`** (B008): `conn=Depends(get_db)` replaced with FastAPI's
  `Annotated` dependency form (`DbConn`). Both routes still resolve
  `get_db` (checked via the app's route table; no live request — `httpx`
  isn't installed).
- **`render_recipe_html.py`**: module-level paths built as `Path` objects
  (fixes the 3 ty errors; `render_all_recipes` already converted them, so
  no runtime bug), unused `clean_text` removed, mid-file `Fraction` import
  moved to the top. Its hard-coded local path is now marked with a TODO for
  the env-var migration.
- Smaller: `raise ... from e` in `config_utils.py`, `l` → `line`, three
  long lines wrapped, plus ruff's 14 auto-fixes (import sorting, redundant
  `open()` modes, unused `yaml` import, duplicate `Path` import,
  `datetime.UTC`).

**Web app checked in the browser:** loads and groups by meal type, but the
list shows fake recipes such as "Directions", "Instructions", "Notes",
"1½ cups cashews" and a bare URL. These are bad splits from the
`split_into_recipes()` bug fixed earlier today; `data/webapp.db` was
populated in August, before the fix. **To fix later:** re-run
`recipe_ingest.py` on the real collection, then refresh the database with
`import_recipes_to_db.py` (the old bad rows may need `--reset`, since a
merge import never deletes rows).

---

### 2026-12-07 (standards) — Code standards, test layout, lint/format/type tooling

**Standards written:** `docs/CODE_STANDARDS.md` (kept in this project for
now, written to be copyable later) plus a short `CLAUDE.md` pointing to it.
Covers: project-root venv, pytest + coverage ratchet toward 80%, tests in
project-root `tests/` named `<module>_test.py`, ruff check / ruff format /
ty, pre-commit trial, and no local paths (env vars + `.env.example`).

**Applied:**
- Tests moved `code/tests/test_recipe_parsing.py` → `tests/recipe_ingest_test.py`;
  `conftest.py` `sys.path` workaround replaced by pytest's `pythonpath`.
- `pyproject.toml` (new) holds pytest, coverage, ruff and ty settings.
  `requirements-dev.txt` (new) holds dev tools; `pytest` moved out of
  `code/requirements.txt`.
- New project venv at `recipe_project/.venv` (the old `code/.venv` was
  empty and unused). Needed so ty can resolve third-party imports — the
  system Python's packages are in the per-user site-packages, which ty
  doesn't search.
- One-time `ruff format` of `code/` and `tests/` (12 files, formatting
  only; all 23 tests pass after).
- `.pre-commit-config.yaml` at the git repo root (ruff check, ruff format
  --check, ty; Python files under `recipe_project/` only). **Not yet
  activated** — the user runs `pre-commit install` when ready.

**Baselines** (to burn down, not fixed in this change):
- Coverage 36.98% → `fail_under = 36`.
- `ruff check`: 34 errors, 19 of them in `recipe_ingest.py` (mostly
  `from x import *` usage, F403/F405) — 13 auto-fixable.
- `ty check`: 3 errors, all in `render_recipe_html.py` (string passed
  where `Path` expected, next to its hard-coded local path).

**Still to do:** env-var migration of the local paths; burn down the
ruff/ty baselines; move `input_files/FormatTests` into `tests/fixtures/`;
CI; decide whether to keep the pre-commit hook.

---

### 2026-12-07 — Recipe-splitting bug fixed, servings parsed, first test suite

**Bug fixed — section header mistaken for a recipe title** (open since
2026-08-22). `split_into_recipes()` in `recipe_ingest.py` treated
"Instructions" (short, Title Case) as the start of a new recipe once the
block mentioned "ingredients", so the real recipe lost its instructions and
a spurious `instructions-<hash>.json` was created. Fix:
- `looks_like_title()` now rejects section headers (via the existing
  `detect_section_headers()`), servings lines, lines ending in `.`, and
  labels starting with `notes`/`yield`/`makes`.
- A split now requires the current block to have reached its
  instructions section (header **plus** at least one instruction line),
  not merely to mention "ingredients". Stops a Title-Case ingredient line
  ("Salt And Pepper") or a one-word instruction ("Roast") from cutting a
  recipe in half.
- Known remaining limitation: a Title-Case instruction line placed right
  before the next recipe's title (e.g. "Serve Hot") is still
  indistinguishable from a title by text alone.

**Servings now parsed** (was hardcoded `None`). New `parse_servings()`:
`Serves 4`, `Servings: 6`, `Makes 8 servings`, `Yield: 4 servings`,
`4 servings`; ranges (`Serves 4-6`) take the lower number (conservative
for per-serving nutrition). `Makes 12 cookies` deliberately stays `None`
(ambiguous). `parse_recipe_block()` uses the first servings line and keeps
it out of ingredients/instructions; `calculate_nutrition.py` already reads
`recipe["servings"]`, so per-serving numbers and `"high"` confidence
become reachable. Note: `servings` is part of `content_hash`, so the next
re-ingest will report affected recipes as `Updated` — expected.

**First test suite** — `code/tests/test_recipe_parsing.py` (+
`conftest.py` for imports), `pytest` added to `requirements.txt`. 23 tests:
servings cases, split regressions (including the original bug), servings
in `parse_recipe_block()`, and an end-to-end ingest of
`input_files/FormatTests/` into a temp dir (asserts exactly 2 recipes, both
with ingredients + instructions, both schema-valid). All pass.

**Verified also** by running the CLI ingest on `FormatTests` into a scratch
dir: Test Lentil Soup now keeps its instructions, no `instructions-*.json`
produced. Fixtures contain no "Serves" line, so their `servings` stays
`None`.

**Not done:** re-ingest of the real collection in `${RECIPE_DIR}` (rewrites
JSON collection-wide; left for the user to run deliberately — it also
resolves the historical-duplicates gap from the 2026-08-22 web app entry).

---

### 2026-10-04 — Phase 1 (standardize file formats) closed out: verified existing readers, added and verified OCR

**Scope correction.** `Project_Plan.md`'s Phase 1 "preserve originals in
`input_files/originals/`" was re-examined against what it would actually
require. Ingest is already confirmed read-only against every source file
type (no `os.remove`/`shutil.move`/`rename` anywhere in the codebase —
established in the 2026-08-22 Bug #2 entry), so a source text document is
never at risk just by being ingested; duplicating it into an `originals/`
folder would add nothing. The real need turned out to be different: saving
a **dish photo** (a picture of the finished food) when one accompanies a
recipe, since OCR/text-extraction is inherently lossy for that kind of
content. That's a distinct feature (recognizing a photo vs. a text source,
extracting embedded images from documents, resizing for display, S3 backup
of the original) with its own design — **explicitly deferred to a later
phase**, not attempted here. This session's scope stayed on recipe
*instructions*: verifying the untested text readers, and adding OCR only
for the case where the recipe text itself arrives as a photographed/
scanned image.

**Verified `.docx`, `.odt`, `.pdf` against real files** (read-only, direct
calls to `read_docx`/`read_odt`/`read_pdf` — no JSON written, nothing in
the configured local recipe folder modified):
- `read_pdf` against `Downloads\Chickpea Pancakes with Mushroom Sauce.pdf`
  — title, ingredients, and numbered instructions all extracted cleanly.
- `read_odt` against `Chickpea Crepes with Vegetables.odt` — extracted
  correctly including bullet points and unicode (`¾`, `½`, `↑`, `↓`).
- `read_docx` against `Chutneys\Basil Walnut Pesto.docx` — extracted
  correctly.

All three were already implemented and dispatched from `read_file()`
before this session (not new code) — they just had zero test coverage
before now.

**Added OCR for photographed recipe-text images** (new):
- New `read_image()` in `recipe_ingest.py`, using `pytesseract` (listed in
  `requirements.txt` but previously never imported/used anywhere) +
  Pillow (now an explicit `requirements.txt` dependency; was already
  installed transitively). Wired into `read_file()` for `.png`/`.jpg`/
  `.jpeg`, same role as the other readers — the image IS the text source
  (e.g. a photographed recipe card), not a dish photo.
- Optional `paths.tesseract` config key (mirrors the existing
  `paths.libreoffice` pattern) to point at the Tesseract binary if it
  isn't on `PATH`.
- `SUPPORTED_EXTENSIONS` was hardcoded in `recipe_ingest.py` and silently
  ignored `config.yaml`'s `processing.supported_extensions` key (dead
  config since the file was first written). Fixed: `config.yaml` now
  includes the image extensions, and `process_recipe_dir()` takes a
  `supported_extensions` param that `__main__` populates from config
  (falling back to a `DEFAULT_SUPPORTED_EXTENSIONS` constant if the key is
  missing), so the config key is live going forward.
- **Live-verified** after the user installed the Tesseract OCR engine
  (UB-Mannheim Windows build) at the default
  `C:\Program Files\Tesseract-OCR\tesseract.exe` (not added to `PATH`, so
  `config.yaml`'s new `paths.tesseract` key now points at it directly —
  same pattern as `paths.libreoffice`). Ran `read_image()` read-only
  against a real photographed recipe page from the collection,
  `Nutrarian Recipes\DaalRecipePage1.jpg`: OCR correctly extracted the
  bulk of the recipe text (ingredient/instruction content all
  recognizable). As expected for a real photographed page, output has
  some character-level noise (e.g. "jemon" for "lemon") and a little
  column-order mixing from the source's two-column layout — a quality
  characteristic of OCR on real photos, not a bug in `read_image()` or
  its dispatch.

**Added committed test fixtures** under new `input_files/FormatTests/`:
`Test Lentil Soup.docx` and `.pdf` (the `.pdf` generated by converting the
`.docx` via the same LibreOffice headless `--convert-to pdf` call the
project already uses for `.doc`→text, rather than adding a new
PDF-writing dependency just for a test file), and `Test Roasted
Carrots.odt`. Ran the full `recipe_ingest.py` pipeline against this
folder (scratch output dir, not the real `json_recipe_dir`, deleted
after) end to end: both real recipes parsed correctly (ingredients,
tags, nutrition all populated) and passed `schema_validator`.

**Pre-existing bug reconfirmed, not fixed (out of scope here):** the
2026-08-22 "Instructions" mis-detected-as-title bug (see that entry)
reproduced identically on every fixture run here — e.g. "Test Lentil
Soup" lost its own `instructions` (cut short at the "Instructions"
header) and spawned a spurious `instructions-<hash>.json` pseudo-recipe.
Confirms the bug lives purely in `split_into_recipes()`'s text heuristic,
downstream of `read_file()` — it reproduces identically regardless of
which reader produced the text, so it's unrelated to file-format
handling and doesn't block Phase 1.

**Open gaps:**
- Dish-photo recognition/extraction/storage — deferred to a later phase,
  not scheduled yet.
- The pre-existing `split_into_recipes()` title-detection bug (still
  unfixed, still tracked from 2026-08-22).

---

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
  which pointed at the local recipe collection (`${RECIPE_DIR}`). This
  produced a real (unintended) ingest run over that entire collection,
  writing new JSON files to `${JSON_RECIPE_DIR}/processed_files/`, outside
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
  planned piece of work. **Resolved 2026-08-22, see below.**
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
  **Resolved 2026-08-22, see below.**

---

### 2026-08-22 (later) — Duplicate/versioning design + implementation

**Design discussion.** Before building anything, worked out what "duplicate"
should actually mean, using three cases the user described:

1. Two recipes that are exactly the same → should collapse to **one** JSON.
2. The original recipe gets edited/updated → only the **updated** version
   should be kept (not both).
3. The original is deliberately forked (e.g. a dairy-free copy made
   alongside the original) → **both** should be kept as separate recipes.

This maps onto two independent identity signals, checked in order:
- **Same source file path + same title, content differs** → an edit of the
  original. Update the existing JSON in place (same id), don't keep the old
  version (case 2).
- **Different source file path, but identical parsed content** (a
  `content_hash` over title/servings/time/ingredients/instructions, not raw
  file bytes or file hash — so OCR/whitespace noise doesn't count as a
  change) → the same recipe under a different path: either an exact
  duplicate or a moved/reorganized file. Collapse to one JSON either way
  (case 1).
- **Neither matches** → a genuinely new/different recipe (case 3, e.g. the
  dairy-free fork — different ingredients means a different content_hash,
  different source path means no path match either). Gets its own id, both
  kept.

Two open questions were resolved with the user before implementing:
- **Should an in-place update keep any trace of the old version?** →
  **No — full overwrite**, matching what the user described ("I only want
  to keep the JSON for the updated version"). No `_v2.json` files, no
  embedded version history.
- **If a file's content is unchanged but it moved to a new folder, should
  that update the existing recipe's path (still one JSON) or count as a new
  recipe?** → **Update the existing recipe's path**, so reorganizing
  `input_files/` doesn't spawn duplicate JSONs that need manual cleanup.

**Implementation** (`recipe_ingest.py`, `recipe_schema.json`):
- `compute_content_hash(recipe)` — sha256 over a canonical JSON blob of the
  parsed fields (title, servings, time, ingredients'
  normalized_name/quantity/unit/notes, instructions). Stored as a new
  required `content_hash` field on every recipe (schema updated to match).
- `load_existing_index(json_recipe_dir)` — scans previously-ingested JSONs
  once per run into two lookup dicts: `by_source` keyed on
  `(resolved_source_path, title)`, `by_hash` keyed on `content_hash`.
  Recipes ingested before this change (no stored `content_hash`) are hashed
  on the fly so they still participate in dedup without needing to be
  touched first.
- `resolve_recipe_identity(...)` — checks `by_source` first (edit-in-place),
  then `by_hash` (duplicate/move — relocates the JSON's meal-category folder
  too if that changed), then falls back to a fresh id (new recipe). Returns
  one of `unchanged` (skip, no write), `updated`, `moved`, or `new`.
- `source.file_path` is now stored as a **resolved absolute path** (was
  whatever relative/absolute form was passed on the CLI) so path-based
  identity is stable regardless of the working directory ingest is run
  from. This also means the first re-ingest after this change will treat
  every existing recipe's old relative path as "moved" to its new absolute
  form (harmless — content_hash still matches, so it updates in place
  rather than duplicating).

**Verified** with a throwaway scratch recipe (outside the repo, `.txt`
fixtures — no real recipe files touched) across all four scenarios:

| Scenario | Result |
|---|---|
| Re-run, nothing changed | `Unchanged, skipping` — no write |
| Same file, content edited | `Updated` — same id, overwritten in place |
| File moved to a different meal-category folder | `Deduplicated` — same id, JSON relocated, old copy removed |
| New file, different title/content (fork) | `Created` — new id, both recipes kept |

Also ran the two produced JSONs through `schema_validator.validate_recipe`
— no errors.

**New bug noticed, not yet fixed:** `split_into_recipes()`'s title-detection
heuristic mistakes a section-header line (e.g. `"Instructions"`) for the
start of a new recipe once the current block already contains an
"ingredients" keyword, producing a spurious extra pseudo-recipe (e.g. an
`instructions-<hash>.json` with just the leftover instruction lines as its
"title" block). Seen consistently in every test run above. Pre-existing,
unrelated to today's work — flagging for a future session.

---

### 2026-08-22 (even later) — Nutrition calculation implemented

**Data source.** The FDC dump (`nutritional_dbs/FoodData_Central_csv_2025-12-18/`)
has several food datasets; used **SR Legacy + Foundation Foods** only
(~8,160 items total) — the generic, unbranded USDA reference foods, as
opposed to Branded Food Products (thousands of specific commercial SKUs,
wrong granularity for matching a recipe ingredient like "peanut butter").
`food.csv` (218MB) and `food_nutrient.csv` (1.7GB, ~27M rows covering every
FDC food) are streamed once and filtered down to just those ~8,160 items'
descriptions, categories, and the 7 nutrients this project's schema tracks
(calories, carbs, fiber, sugar alcohols, protein, fat, saturated fat --
mapped via their FDC nutrient ids). Portion data (`food_portion.csv`) is
kept per-food for converting cup/tbsp/tsp to grams using that specific
food's recorded density, not a generic guess. Result is cached to
`nutritional_dbs/nutrition_index.json` (~46s to build, instant to reload)
so normal ingest runs don't re-stream gigabytes of CSV every time.

**Matching: fuzzy scoring was tried first and rejected.** The initial
version used `rapidfuzz.process.extractOne` (a pre-existing project
dependency) to rank all ~8,160 descriptions by similarity to an
ingredient's `normalized_name`. Tested against the one real sample recipe
and it was **confidently wrong**: "peanut butter" best-matched "Candies,
honey-combed, with peanut butter" over the plain "Peanut butter, smooth
style, without salt"; "vanilla" matched "Ice creams, vanilla, light";
"raisin" matched a granola bar. A similarity score doesn't know "candy"
disqualifies a food as a match for "peanut butter" -- it just sees shared
characters/words. Rather than tune a threshold on a scoring method that
had already demonstrated it can rank the wrong food first, replaced it
entirely with **exact token containment**: a candidate only qualifies if
*every* word of the ingredient name is literally present in its
description (e.g. `{"peanut","butter"} ⊆` the candidate's words) -- no
partial credit. Among qualifying candidates: a plain-ingredient
`food_category` (Spices and Herbs, Fruits, Nut and Seed Products, ...)
beats a composite/prepared-dish category (Baked Products, Sweets, Snacks,
Fast Foods, ...) regardless of word count -- added after "cinnamon" first
matched "Bread, cinnamon" (2 words, Baked Products) over "Spices, cinnamon,
ground" (3 words, Spices and Herbs) on a pure fewest-words tiebreak. Within
the same category tier, fewest words wins (USDA names are "Food,
qualifier, qualifier, ..." so fewer words usually means a plainer/less
processed match, e.g. "Peanut butter, creamy" over "..., chunk style,
without salt"). `rapidfuzz` is no longer used by this file.

**Unit conversion:** weight units (`oz`, `lb`) convert directly (no
ambiguity). Volume units (`cup`, `tbsp`, `tsp`) use the matched food's own
FDC portion weight when available; when it isn't, fall back to a generic
water-density volume estimate (explicitly wrong for e.g. flour or honey)
and that always caps the recipe's `confidence` at `"low"`.

**Honesty over completeness:** an ingredient with no confident match, or
no parsable quantity/unit, contributes nothing and is listed in a new
`unmatched_ingredients` field (schema updated to require it on every
non-null `nutrition` object) rather than being guessed at -- directly
implements Project_Plan.md Phase 3's "Flag any missing ingredient matches
for manual review." `servings` is also usually `null` right now (nothing
in the pipeline parses a "Serves 4" line yet -- separate, not-yet-tracked
gap), so `per_serving` currently often means "per whole recipe" when that's
the case; `confidence` reflects this (`"high"` requires known servings,
every ingredient matched, and no generic-density fallback used;
`"medium"`/`"low"` otherwise).

**Wired into `recipe_ingest.py`:** `config.yaml` gets two new keys,
`paths.nutritional_db_dir` and `paths.nutrition_index_cache`. The index
loads once per ingest run (or builds+caches it if missing); if the FDC dir
isn't configured or doesn't exist, ingest still runs with
`nutrition: null` on every recipe rather than failing, same as before this
feature existed.

**Verified:**
- Rebuilt the index from the real FDC CSVs (46s, 8,157 foods) and ran the
  full pipeline against the repo's one real sample recipe
  (`amaranth-granola`) end to end: 6 of 7 ingredients matched sensibly
  (peanut butter, agave syrup, raisin, dried apple, cinnamon, vanilla);
  "puffed amaranth" correctly stayed unmatched (SR Legacy/Foundation has
  amaranth grain and amaranth flour, but no puffed variant -- not guessing
  a stand-in for something whose bulk density would be very different).
  Passed `schema_validator.validate_recipe`.
- Spot-checked matching against the configured local recipe collection
  (`${JSON_RECIPE_DIR}/processed_files/`, read-only, nothing written) across
  a random sample of 50 clean-looking
  ingredient names out of 1,532 distinct ones: 20 matched, all sensible
  (mustard seed, butternut squash, oregano, baking powder, tahini,
  vegetable oil, chili powder, garlic, tofu, ...). Most of the 30 misses
  had leftover parsing debris in `normalized_name` (stray prep words,
  fragments like `"c raisins,"` or `"of pure maple syrup"`, one literal
  `"optional"`) rather than being real matching failures -- a pre-existing
  ingredient-parsing gap, not something today's work should paper over by
  guessing.
- Confirmed dedup interaction: re-running ingest against the repo's sample
  correctly reported `Deduplicated` once (the stored `source.file_path`
  was still in its pre-migration relative form from before the duplicate-
  handling work) and `Unchanged, skipping` on the run after that, with
  `nutrition` populated both times.

**Open gaps noted, not yet fixed:**
- Single-word, genuinely ambiguous ingredient names can still land on a
  debatable match (`"pepper"` → "Pepper, banana, raw"; `"cranberry"` →
  "Cranberry juice, unsweetened") since nothing in a bare word disambiguates
  fresh/whole vs. juiced vs. variety. Not wrong data, just not necessarily
  what the recipe meant.
- `servings` is essentially never populated (nothing parses a "Serves N" /
  "Makes N servings" line from the source document yet), which is why most
  recipes will show `confidence: "low"` even with clean matches -- worth a
  small parser addition before leaning on `per_serving` numbers.
- No batch report exists yet for reviewing `unmatched_ingredients` across
  a whole collection at once -- currently only visible recipe-by-recipe.

---

### 2026-08-22 (web app) — Local FastAPI + SQLite MVP, canonical storage decided

**Built** Implementation Order step 2 from `docs/recipe_app_aws_hosting_plan.md`:
`webapp.py` (FastAPI, two read-only routes -- recipe list grouped by meal
type, recipe detail -- reusing the existing `recipe_html_template.html`
and `render_recipe_html.py` helpers rather than duplicating them),
`webapp_db.py` (SQLite layer), `recipe_list_template.html` (new).
`config.yaml` gets `paths.webapp_db`; `requirements.txt` gets
`fastapi`/`uvicorn`; `.gitignore` gets `data/` (where the local `.db`
file lives). Note for running it: the plain `uvicorn` command may not be
on PATH depending on install method -- use `python -m uvicorn webapp:app
--reload`.

**Bug: recipes displayed twice (or more).** Root cause: the real
collection has literal duplicate JSON files predating this project's
dedup work (e.g. 4 separate `amaranth-granola-*.json` files). Content-hash
dedup at import time collapses byte-identical duplicates, but these
weren't identical -- two were parsed with the `ingredient_parsing.py` bug
fixed earlier this session (`normalized_name: "apple"`) and two after
(`"dried apple"`), so they're 4 genuinely different historical parses of
the same source recipe, not something a content hash can or should
silently merge. The real fix is re-running `recipe_ingest.py` itself
against the real source documents so `resolve_recipe_identity()`
(same source path + title → update in place) collapses each source file
back down to one current JSON -- not yet done, flagged to the user rather
than run unilaterally (it would rewrite JSON across the whole real
collection). What *was* fixed here: `EXCLUDED_MEAL_TYPES = {"Backup",
"Testing", "Totry"}` (scratch/staging folders, not real meal categories)
and hash-based dedup for the byte-identical case, cutting the real
collection from 5,089 rows down to 612 on import.

**Architecture correction: canonical storage.** Original build (this
session, hours earlier) had `webapp.py` re-import and fully
`DELETE`-then-rebuild the recipes table on every server startup, treating
SQLite as a disposable cache of JSON -- matching what
`recipe_app_aws_hosting_plan.md` said at the time ("JSON is the
authoritative recipe record"). User caught two problems with this: (1)
"adding recipes" and "running the web app" should be separate operations,
not fused into one startup step, and (2) once the database is meant to be
the real store (ownership, sharing, edits -- all upcoming features --
would only ever live in SQLite), rebuilding it from JSON on every run
would silently discard that state. Resolved by flipping the documented
architecture: **SQLite is canonical once a recipe is imported; JSON is
only the ingest pipeline's input/output format**, not something re-read
as ground truth afterward. Updated `docs/recipe_app_aws_hosting_plan.md`'s
"Canonical Recipe Storage" and "Backups" sections to say this explicitly
(the old text called the periodic JSON export "canonical," which now
directly contradicted the decision). Implementation follows:
- `import_recipes_to_db.py` — a new **standalone** script (not called by
  `webapp.py`), explicitly framed in its own docstring as a *dev/test
  population tool*, not the future "add recipes" feature (Implementation
  Order step 4's upload endpoint will have its own, separately-built merge
  logic -- don't extend this script into that).
- `webapp_db.import_json_recipes()` changed from delete-and-rebuild to an
  insert-or-update merge (`ON CONFLICT(id) DO UPDATE`), matched by the
  recipe's own id; it never deletes a row.
- Wiping the database is now only possible via an explicit, separate
  `--reset` flag on `import_recipes_to_db.py` (`webapp_db.reset_db()`),
  never automatic. Per the user: documentation-as-the-record is enough
  here, no standing assistant-memory entry needed for this rule -- it's
  the project's own spec, not personal Claude behavior to remember
  independently of the code.

**Verified:** re-ran `import_recipes_to_db.py` (no `--reset`) against a
database that already had 612 rows from the old destructive-rebuild
logic -- reported `Inserted 0, updated 612, skipped 4477`, confirming the
merge path doesn't touch already-current rows or lose data. Did not
invoke `--reset` against real data during this session -- confirmed via
`--help` output only, left for the user to run deliberately.

**Open gaps noted, not yet fixed:**
- The 4x historical-duplicate problem (amaranth-granola and presumably
  others) needs a real re-run of `recipe_ingest.py` against `${RECIPE_DIR}`
  to actually resolve -- flagged to user, not yet scheduled.
- `import_json_recipes()`'s update path currently overwrites all
  recipe-content columns unconditionally on every id match. That's fine
  today (nothing else writes to a recipe row), but once editing/ownership
  exist, a reimport must not clobber a user's in-app edits just because
  the ingest pipeline reprocessed the same source file -- needs real
  conflict handling before that feature lands, not before.
