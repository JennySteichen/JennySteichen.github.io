# Draft pull request: User features

Base branch: `feat/code-standards` (this PR is stacked on the code-standards PR, which is stacked
on the review-fixes PR; merge the earlier PRs first).

This PR turns the read-only recipe browser into an app with people in it: each recipe has an
owner and is private until the owner shares it with the family; people sign in (a stand-in for
now), rate recipes, print them, edit them, add one from a photo, move one to another category,
and delete or merge their own. It is the part of the family app that needs no AWS account; real
sign-in and hosting come later and replace only the sign-in routes.

## What changed

| Area | What | Commits |
|---|---|---|
| Plan | Phase 1, 2 and 3 feature list and today's order of work in `Project_Plan.md` and `Plan_Log.md`; experience and stars planned as per-person marks | 29d8727, 3d4e49e |
| Database safety | One connection per request that may be used from any thread; consolidated recipe ids come from the source file and title (`stable_id`), so a rebuild keeps ids; the content-hash bookkeeping drops a recipe's old hash when it changes | 065d7d0 |
| Contributor | When ingest asks for the contributor name it saves the answer to `config.yaml` | 52a4302 |
| Owners and sharing | `users` table; each recipe has an `owner_id` (the contributor) and a `visibility` of `private` (the default) or `family`; a recipe a person may not see answers 404 like a missing one | 0ead548 |
| Sign-in | Stand-in sign-in (`auth.py`, `/login`, `/logout`): a signed cookie and no password, only when `auth.mode: dev` is set, otherwise nobody can sign in. `manage_users add`/`list` | dd17dd5, e5e178e |
| Share button | "Share with the family" / "Make private" on the owner's recipe page; the list marks private recipes; a readable "Recipe not found" page for browsers, JSON for other clients; a viewport tag so pages fit a phone | 460adb4 |
| Experience and stars | A `marks` table: each person's experience (made many times, made once, recommended by someone, want to try) and 1 to 5 stars, each with its own "show to the family" switch. The contributor's experience is always public; only the contributor may pick `recommended`; the contributor gives no stars. List filters (All, My 5 stars, Made many times, Want to try); "What the family says" on the recipe page | 3dca2d1, 961b2dd |
| Print | A "Print or save as PDF" button (`window.print()`, the only JavaScript) and a print stylesheet that leaves just the recipe and the copyright note; the copyright note is on every page and in the saved HTML, written once and cut to one line later | bcb2e61, 451e59d |
| Edit | `recipe_edit.py` (reads the form with the same ingredient parsing as ingest, errors stop a save, warnings never do) and the edit form on the recipe page, owner only. Edited recipes are marked so a re-import does not undo the edit. New optional recipe fields: `notes` and `credit` (shown as Source) | bd0aa67, 4862ddd |
| Photo upload | `/upload` reads a photo of a recipe with Tesseract into a private draft (`recipe_photo.py`) and opens it in the edit form beside the photo; the photo stays in `uploads/` beside the database and only its owner can open it. Servings are always optional, and a save returns to the recipe page. New pinned dependency `python-multipart` | cb59419, 1816d99 |
| Ingredient parsing | A size such as `8 inches long` is no longer a second ingredient; an ingredient wrapped onto the next line is joined to the one before it | a2a1a78 |
| Categories | A Category dropdown in the edit form, from one shared list in `config/categories.yaml`; photo upload uses the same list | 4c68900 |
| Delete and merge | The owner can delete a recipe for good (after a confirm page) or merge two of their own recipes on a side-by-side page where they pick, field by field and ingredient by ingredient, what the merged recipe says (`recipe_merge.py`); a deleted recipe is recorded so an import does not bring it back | 7f61ae6, d3fc6a3 |
| Layout | The nine HTML templates move to `src/astras_recipe_app/templates/` | e0d983d |
| Docs | Plan_Log entries, the roadmap and this description | 451e59d |

## Reviewing

Read it commit by commit; each commit has one topic and passed the checks when it was made. The
order above is the order of the work: the database and sign-in come first and everything after
builds on them. Two places deserve the closest look:

- **Who may see and change what.** `webapp_db.get_recipe_for` and `list_recipes_for` decide what a
  person sees; `webapp.owned_recipe` decides who may edit, delete or merge (404 if they can't see
  the recipe, 403 if they can but don't own it). The tests in `webapp_routes_test.py` try each
  page as the owner, as another user, and signed out.
- **Things that cannot be undone.** Delete and merge erase a recipe, its ratings and its photo
  file. They ask first, work only on recipes the user owns, and are covered by tests, including
  that a deleted recipe stays deleted after a re-import.
- **Merge lines ingredients up by name** (`recipe_merge.ingredient_rows`), so that
  `salt to taste` and `1 tsp salt` share a row. A wrong pairing only shows two lines as choices
  (there is always a "Both" and a "Leave out"); it never drops one on its own.

## Changes for existing setups

- **Install again:** `pip install -e ".[dev]"` once. `python-multipart` is a new runtime
  dependency (it reads an uploaded file from a form).
- **Every recipe starts private.** The first import after this PR gives each recipe an owner (the
  name in its `contributor`) and `private`. Nobody but its owner sees it until they share it. A
  database built before this PR gets the new columns and tables when the app starts, and an
  existing recipe gets an owner the next time the recipes are imported (an owner already set is
  never changed).
- **Signing in is required.** Before, anyone could open the app. Now every page but the sign-in
  page needs a signed-in user. For running on your own computer, add
  ```yaml
  auth:
    mode: "dev"
  ```
  to `config/config.yaml` (the example file has it) and add people with
  `python -m astras_recipe_app.manage_users add "User 1"`. Without that setting nobody can sign in.
  **`dev` mode lets anyone pick any user with no password: never use it on a server.** Cognito
  replaces it when the app is hosted.
- **New file beside `config.yaml`:** `config/categories.yaml`, the categories shared by the whole
  family. Like the other reviewed data files, a missing or malformed one stops the app with a
  message that names it. It is not a personal setting and is not in `config.yaml`.
- **The templates moved** to `src/astras_recipe_app/templates/`. Nothing to do for an editable
  install.
- **Photos are kept in `uploads/`** next to the database file (`data/uploads/` with the example
  settings). `data/` is ignored by git. Back it up with the database.
- **Reading photos needs `paths.tesseract`** in `config.yaml`, as for photos of recipe files. The
  upload page says plainly when it is missing.
- **`config/config.test.yaml` is ignored by git.** A personal copy of `config.yaml` that points to a
  test database is handy for trying the app on test data.
- Recipe ids from `recipe_dedup --consolidated_dir` are now stable (source file and title) instead
  of random. A collection rebuilt after this PR has new ids once; after that a rebuild keeps them.

## Behavior that changes

- **The web app is no longer open to everyone** (see above): private by default, sign-in required.
- **Servings are always optional.** The edit form never warns about missing servings, since most
  recipes in a family collection do not say.
- **Calculated nutrition is dropped when ingredients or servings are edited.** The page says
  "not available" until it is calculated again (it needs the USDA data, which the app does not
  load). Nutrition a recipe stated itself is kept.
- **A recipe that was edited in the app is skipped by import**, and so is one that was deleted.
  The original file no longer overwrites an edit or brings a deleted recipe back.
- **Ingredient lines:** `8 inches` is a size, not a second ingredient, and a line that ends in a
  comma and is followed by a line with no amount is one ingredient. This changes how recipe files
  are read from now on; recipes already in the database are not changed until they are edited or
  imported again.
- **A folder named `Vegetables`** (and the `Salad` label) is now the category Vegetable Sides.
  `config.example.yaml` maps `Salad` the same way.
- **Contributor name:** ingest saves the name it asks for into `config.yaml`; before, it asked
  every time.
- **Photo upload files into `Other`** by default.

## How it was checked

- **Tests:** 845 pass and 1 is skipped (it needs the real Tesseract program and is skipped when
  `tesseract` is not on the path), with 92% coverage (80% floor). New tests cover the new
  database tables, who can see and change what for the owner, another user and nobody signed in,
  bad form input, bad and oversized uploads, the merge logic and a deleted recipe staying deleted.
- **Photo reading, end to end:** with the real Tesseract, an image of a rendered recipe uploads,
  becomes a draft and opens in the edit form with the photo beside it.
- **In a browser, by hand:** signing in and out, the Private tags and the share button, a second
  user seeing only what is shared, a private recipe's address showing the "not found" page, the
  edit form and saving back to the recipe, and the category dropdown (a gazpacho put in the wrong
  category was moved to the right one).
- **Delete** was tried in a browser and works. **Merge** was tried on two real copies of one dish;
  that showed the first version lost the better lines, and it was replaced by the side-by-side page
  (only the tests have run on the new page so far).
- **Not yet tried:** a real phone photo (how well it reads is unknown; only a clean rendered image
  was tried), the print layout on paper or a phone, and the side-by-side merge page in a browser.
- **The workflow** runs on this PR as on the earlier ones.

## Decisions

- **Experience and stars are marks per person, not one value per recipe.** The first plan was one
  `confidence` letter in the recipe, which could not say who made it. The contributor's experience
  is public, everyone else's experience and stars are private until switched on.
- **The stand-in sign-in is a stand-in.** It is built so that only the login routes change when
  Cognito arrives; the rest of the app asks who the signed-in user is.
- **One list of categories for the family**, in a reviewed file and not a setting: nobody adds
  one, and diets such as vegan, keto and raw are tags, not categories.
- **Delete is for good, with a confirm page** (no undo or trash). The id is recorded so an import
  does not undo it.
- **Merge is side by side, with the person choosing.** A first version kept one recipe and folded
  the other into it; tried on two real copies of a dish, it deleted the copy that had the measured
  salt and oil. Now the two are shown next to each other and the person picks each detail and each
  ingredient. The defaults help (the line with an amount over `to taste`; tags and notes from
  both; nothing only one recipe has is dropped), but the person decides. The recipe they started
  from keeps its id, ratings and sharing; the other is deleted. Each person's experience and stars
  are combined separately: the kept recipe's answer wins, and a missing one comes from the other
  recipe with its "show to the family" switch.
- **Print is the browser's print and Save as PDF.** A JSON download was built and removed; a
  one-click PDF made on the server waits for a PDF library.
- **Templates in their own folder**, inside the package so they ship with it.

## Not in this PR

Real sign-in (Cognito), the domain, hosting, HTTPS and backups (waiting on the AWS logins); the
help page, diet tags and per-person diet filters, fridge search and the Quick filter; the admin
list of unknown ingredients; two-page recipes; adding a recipe from scratch or from a file. They are in `Project_Plan.md`.

## Code standards

All checks in [`docs/CODE_STANDARDS.md`](../CODE_STANDARDS.md) hold: 840 tests pass with 91%
coverage (80% floor), and ruff, `ty` and `git diff --check` are clean.
