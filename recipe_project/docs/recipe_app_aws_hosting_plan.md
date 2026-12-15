# Family Recipe App: AWS Hosting Plan

## Decision Summary

The family recipe application will use the following AWS architecture:

- **Amazon Route 53** for domain registration and DNS
- **Amazon Cognito** for authentication and user identity
- **Amazon Lightsail** to host the Python web application
- **SQLite** as the application database
- **Amazon S3** for recipe photos and backups

This architecture is appropriate for a private application used by approximately ten relatives. It avoids storing or managing users' passwords in the recipe application, keeps operating costs low, and preserves a straightforward path to PostgreSQL or a more scalable deployment later.

## Architecture

```text
Relatives' web browsers
        |
        v
Amazon Route 53
Domain registration and DNS
        |
        v
Amazon Cognito
Authentication and identity
        |
        v
Amazon Lightsail
Python / FastAPI application
HTML pages and upload controls
SQLite database
        |
        v
Amazon S3
Recipe photographs
SQLite backups
JSON exports
Optional ZIP and PDF exports
```

## Canonical Recipe Storage

Recipe JSON produced by the ingest pipeline (`recipe_ingest.py` and
friends) is the *input* format for getting a recipe into the app -- it is
how messy source documents (Word docs, PDFs, OCR) become structured data.
It is not the long-term source of truth.

Once a recipe has been imported, **SQLite is canonical** for that recipe.
Ownership, sharing/visibility, edits made through the app, and any other
app-managed state live only in SQLite and are never derived from or
overwritten by JSON. Importing -- bulk import today, a user upload
endpoint later -- must be an insert-or-update merge on recipe-content
fields, never a rebuild that clears existing rows, so it can never
silently discard state that only exists in the database. Deleting or
resetting the database is a destructive action and requires an explicit,
deliberate request each time -- never something an import/sync process
does on its own, and never something to do routinely even during
development without saying so first.

- **JSON** is how recipes enter the system (ingest pipeline output) and
  how they leave it again (user-facing export, and periodic backup
  snapshots for portability). It is not re-read as ground truth once a
  recipe is in SQLite.
- **SQLite** stores the full recipe record: content, ownership, sharing,
  timestamps, source provenance. This is the database that gets backed up
  and restored.
- **HTML** is generated for browser viewing.
- **PDF** is generated as an optional printable export.
- **S3** stores photos and backup/export files, not the live SQLite database.

The live database file should remain on the Lightsail filesystem:

```text
/opt/family-recipes/data/recipes.db
```

## Amazon Lightsail

Lightsail will host one application server containing:

- Ubuntu Linux
- Python
- FastAPI
- Uvicorn or Gunicorn
- Nginx
- SQLite
- Jinja2 templates
- Static assets
- Recipe import and export code

A single Lightsail instance is sufficient for approximately ten family users with light traffic.

Recommended starting size:

- Start with the smallest practical Linux instance.
- Move to the next tier if recipe imports, nutrition calculations, or image processing create memory pressure.

SQLite should be configured for a small multi-user web application:

```sql
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
PRAGMA busy_timeout=5000;
```

Only one application host should write to the SQLite file. Do not run multiple Lightsail instances against separate copies of the database.

## Amazon Cognito

Cognito will authenticate users so the recipe application never stores family members' passwords.

Recommended configuration:

- Use Google sign-in where practical.
- Optionally add Microsoft sign-in.
- Do not provide app-specific passwords.
- Do not allow unrestricted public registration.
- Maintain an application-level allowlist of approved family members.

The application should identify each user by Cognito's stable `sub` claim rather than email alone.

Example users table:

```sql
CREATE TABLE users (
    user_id TEXT PRIMARY KEY,
    cognito_sub TEXT NOT NULL UNIQUE,
    email TEXT NOT NULL,
    display_name TEXT,
    is_approved INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
```

Authentication and authorization are separate:

- Cognito proves who the person is.
- The recipe application decides whether that person is approved and what recipes they may access.

## Amazon S3

Use a private S3 bucket for:

- Recipe photographs
- Nightly SQLite backups
- Periodic JSON exports of all recipes
- Per-user ZIP exports
- Optional generated PDFs

Suggested key structure:

```text
photos/<user-id>/<recipe-id>/<photo-id>.jpg
backups/database/recipes-YYYY-MM-DD.db.gz
backups/json/all-recipes-YYYY-MM-DD.zip
exports/<user-id>/<export-id>.zip
pdf/<user-id>/<recipe-id>.pdf
```

Do not store the live SQLite database in S3. SQLite requires filesystem locking and random-access writes; S3 is object storage.

The S3 bucket should not be public. Recipe images should be served using either:

- short-lived presigned URLs, or
- authorized application routes that proxy access.

## Domain and DNS

Register the selected domain through Amazon Route 53 and use Route 53 for DNS.

Example:

```text
recipes.example-family-domain.com
```

The domain should point to the Lightsail static IP address.

Use HTTPS. Nginx can terminate TLS using a Let's Encrypt certificate, or an AWS-managed certificate can be used if the architecture later changes to an AWS load balancer or CloudFront.

## Recipe Ownership and Sharing

Each recipe belongs to one user.

Recommended visibility values:

- `private`: visible only to the owner
- `family`: visible to all approved relatives
- `selected`: visible only to specifically selected relatives

Viewing and copying should remain distinct:

- **View**: the user sees the owner's current recipe.
- **Save a Copy**: the application creates a new independent recipe owned by the recipient.
- **Export**: the user downloads JSON, HTML, PDF, or a ZIP package.

A copied recipe should preserve provenance:

```json
{
  "copied_from": {
    "recipe_id": "original-recipe-id",
    "owner_id": "original-owner-id",
    "copied_at": "2026-07-20"
  }
}
```

The new recipe receives a new internal identifier and may be edited independently.

## Recipe Upload Workflow

After authentication, the user sees an **Upload Recipes** control.

Accepted formats for the first release:

- one JSON recipe file
- several JSON recipe files
- a ZIP collection containing recipe JSON files and an optional manifest

Recommended workflow:

```text
Upload
  -> validate file type and size
  -> parse JSON safely
  -> validate recipe schema
  -> detect duplicates
  -> show import preview
  -> user confirms
  -> write recipes to SQLite under the authenticated user's ID
```

Never accept the uploaded recipe's `owner_id` as the new owner. Ownership must always come from the authenticated Cognito user.

## Backups

Use several backup layers:

1. Lightsail snapshots
2. Nightly SQLite backup copied to S3 (the primary backup -- SQLite is canonical, see "Canonical Recipe Storage" above)
3. Periodic export of all recipes to JSON (a portability/migration format, not the canonical store)
4. Separate backup of recipe photographs

Suggested backup artifacts:

```text
family-recipes-YYYY-MM-DD.sqlite.gz
family-recipes-YYYY-MM-DD-json.zip
family-recipes-images-YYYY-MM-DD.tar.gz
```

The JSON export is especially important because it remains portable if the database or hosting platform changes.

## Security Requirements

- Use HTTPS only.
- Keep S3 private.
- Use narrowly scoped IAM permissions.
- Do not store AWS access keys in source control.
- Develop locally (laptop), not on the Lightsail box. Once the VM exists, give it a repo-scoped, read-only GitHub deploy key only -- never a write-capable key or a personal account SSH key -- so a compromise of the public-facing production host can't be used to push to this repository.
- Store secrets in environment variables or AWS-managed secret storage.
- Validate Cognito tokens server-side.
- Maintain an application-level approved-user list.
- Validate uploaded JSON against a versioned schema.
- Limit upload size and permitted file types.
- Protect against ZIP path traversal and decompression bombs.
- Sanitize displayed text and escape HTML through templates.
- Store secure cookies with `Secure`, `HttpOnly`, and appropriate `SameSite` settings.
- Log imports and administrative actions.
- Test backup restoration periodically.
- Add two-tier Nginx `limit_req` rate limiting, per IP:
  - Soft (lower) threshold rejects with `429` — a normal, retry-able error for moderate overage.
  - Hard (upper) threshold rejects with `444` — silently drops severe abuse with ~0 response bytes, via a `try_files ... @named_location;` handoff so the two tiers can use different `limit_req_status` values.
- Add a single global (site-wide, non-per-IP) Nginx `limit_req` zone keyed on a constant (e.g. `$server_name`) as a blunt last-resort backstop against a distributed multi-IP flood, rejecting with `444`. Sized well above realistic peak family traffic to avoid false positives; kept single-tier (no soft/hard split) to limit config complexity.
- Add Fail2ban watching Nginx access logs to auto-ban IPs that repeatedly trip the rate limit.
- Add a bandwidth circuit breaker (cron script checking `vnstat`) that stops Nginx if daily egress crosses a set threshold, capping worst-case data transfer overage cost.
- Set an AWS Budget alert (e.g. $20-30/month) to get notified immediately of any unexpected spend spike.

## Estimated Cost

Likely recurring costs for a ten-user family application:

| Component | Expected cost |
|---|---:|
| Lightsail instance | approximately $5-$10 per month |
| Route 53 hosted zone | approximately $0.50 per month |
| Domain registration | commonly about $10-$20 per year for a standard `.com` |
| Cognito | likely $0 at this usage level |
| S3 photos and backups | usually under $1 per month initially |
| Estimated total | approximately $7-$13 per month |

Actual pricing should be checked before provisioning because AWS pricing and domain costs may change.

## Implementation Order

1. Finish and validate the canonical recipe JSON schema.
2. Build the local FastAPI application with SQLite.
3. Add recipe ownership and local test users.
4. Add JSON and ZIP upload with preview and validation.
5. Add private, family, and selected sharing rules.
6. Add Save a Copy to My Recipes.
7. Add S3 photo upload and retrieval.
8. Add JSON, HTML, PDF, and ZIP exports.
9. Add automated SQLite and JSON backups to S3.
10. Configure Cognito and external identity providers.
11. Connect Cognito identities to approved local users.
12. Register the domain in Route 53.
13. Provision the Lightsail instance and static IP.
14. Deploy FastAPI behind Nginx with HTTPS only after authentication and
    authorization are active.
15. Test with one relative before inviting the complete family group.
16. Turn the site into a PWA (add a `manifest.json` and service worker) so relatives can install it to their phone home screen, including on iPhone via Safari, without needing a native app or App Store submission.

## Future Migration Path

The initial architecture should remain intentionally simple. If the application later needs multiple servers, heavier concurrent editing, or public access, migrate:

```text
SQLite -> PostgreSQL / Amazon RDS
Lightsail -> ECS or another managed application platform
Direct image links -> CloudFront-backed private media delivery
```

The canonical recipe JSON schema and export format should remain stable so this migration does not require rewriting recipe data.
