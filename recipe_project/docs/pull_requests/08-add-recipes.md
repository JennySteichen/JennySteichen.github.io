# Draft pull request: Adding recipes by typing or from a photo

Base branch: `feat/hosting` (this PR is stacked on the hosting PR; merge that first).

Family members can add their own recipes on the live site: by typing one in, by uploading a
photo (or two, for a recipe on two pages) that is read into a draft, or by pasting text or
choosing a text file. Photos were possible before only on a laptop, because reading
several at once could run the server out of memory. They now wait in a short line.

## What changed

| Area | What |
|---|---|
| Typing in a recipe | `/recipes/new` is the edit form, empty. The recipe starts private and belongs to whoever typed it |
| Reading photos | `photo_reader.py` runs as a separate process for each photo, with a 30-second limit. It is the only code that opens an uploaded file, and it doesn't get the app's secrets |
| Cookbook pages | `page_layout.py` finds the columns, puts them in order and straightens curved or sideways pages before Tesseract reads them. `page_sorting.py` sorts the text into ingredients, steps, servings, times and notes. Amounts that can't be read become `?`, and the edit form asks for them |
| Two pages | An optional second photo. Both are read in one turn by one helper and kept as one picture, so deleting, cleanup and backups are unchanged. The second page's reading time comes out of the wait |
| From text | `/recipes/from-text`: paste a recipe or choose a `.txt` file (`recipe_text.py`). It is sorted like a photo's text but taken as written, and what can't be placed goes into the notes |
| The line | `photo_queue.py`: one photo read at a time, three waiting, one per person, and nobody waits over 60 seconds. Anyone turned away keeps their chosen section and is told why (429 or 503) |
| Upload page | `static/upload.js` shrinks the photo to 3,000 px in grey before sending and shows "Reading your photo…". If that fails, the original is sent |
| What is kept | A grey JPEG made from the picture, without the phone's hidden details such as location, instead of the original file. Each time the owner saves the recipe they are offered to delete it, and `photo_cleanup.py` deletes it `photo_days` days (15) after the upload. The upload page warns of this with the same setting |
| Nutrition by hand | The edit form has the nutrition amounts. Typed numbers (status `entered` in the schema) replace calculated or stated ones and stay when the ingredients change |
| Recipe page | Sharing and rating sit in a box to the right of the recipe, below it on a phone. The links read Edit, Merge, Delete, Download JSON (owner only) and Print/Save PDF |
| Server files | Nginx allows 16 MB and 100 seconds for `/upload` only; the service gets 550 MB and survives its photo helper being stopped; `photo_upload` is on; Tesseract joins the install steps |

## Reviewing

- **The app must stay a single process.** The line is counted in memory, like the request limits.
- **The time limits depend on each other:** 25 seconds for Tesseract, 30 for the helper, 60 for
  waiting, 100 for Nginx and Cloudflare. `tests/deploy_test.py` checks that they still fit.
- **A timeout answers 503, not 504,** because Cloudflare can replace a 504 with its own page.

## Testing

- 1,273 tests pass, including three with the real Tesseract, with 94% coverage (80% floor). ruff
  and ty are clean.
- In headless Edge with the server's content policy: a real 6.2 MB phone photo became a draft
  beside its photo, a file that isn't a photo was refused, and the Back button left the page usable.
- On three photographed cookbook pages, words read correctly went from 62%, 88% and 25% to 92%,
  97% and 97%. Small fractions are not read yet (0 of 8); the next PR, `fix/tester-feedback`,
  adds that.
- In headless Edge: two real cookbook pages became one draft with all 8 steps in order, a food
  photo as page 2 was refused as "Page 2: …", and a pasted email and a Windows text file became
  drafts with the greeting and sign-off in the notes.
- Six uploads within a second gave four drafts in turn, one 429 and one 503, and the health page
  answered in 0.02 seconds meanwhile.

## Not in this PR

A storage limit per person, Word and PDF files, and search.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
