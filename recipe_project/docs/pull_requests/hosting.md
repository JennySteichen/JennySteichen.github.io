# Draft pull request: Hosting and Cognito sign-in

Base branch: `feat/user-features` (this PR is stacked on the user-features PR; merge that first).

This PR decides where the family app is hosted, puts a sign-in-only prototype on the internet,
and moves the recipe app to the same sign-in. People sign in through AWS Cognito, with an email
or a Google account, and wait until an admin approves them on the server. The sign-in, session
and approval code is written once and both apps use it. The prototype has its own database and
holds no recipes; the recipe app has since replaced it on the server.

## What changed

| Area | What | Commits |
|---|---|---|
| Plan | `Hosting_Decision_Plan.md`: roles, Cloudflare for the domain and Tunnel, Cognito for sign-in, Lightsail for the server, backups, prices, the layered protection, the photo and OCR limits, and the prototype exception with its conditions | 36aca24, 2147370, f943c2f |
| Users | Cognito identity (issuer and subject), email, `is_approved` and `created_at` on `users`. A first sign-in creates an unapproved, non-admin user and never matches an existing user by email. `manage_users` gains `pending`, `approve`, `revoke`, `make-admin`, `remove-admin` and `link` | c9bff3b |
| Sessions | `sessions.py`: a random 14-day token in an HttpOnly, SameSite=Lax cookie; only its SHA-256 hash is stored. Revoking approval signs the user out everywhere, and approval is checked on every request | a7451fb |
| Cognito | `cognito_auth.py`: authorization code flow with PKCE, state and nonce in a signed short-lived cookie, and full ID token checks with PyJWT (signature from Cognito's published keys, issuer, audience, token use, expiry, nonce). New pinned dependency `pyjwt[crypto]` | d04c309 |
| Prototype | `signin_prototype.py` and its template: home, health, login, callback, `/me`, `/protected` and sign-out. Requests that change something must come from the app's own address (`csrf.py`). `manage_users --prototype` works on its database | b1bcd3d |
| Request limits | `rate_limits.py`: per-address and overall limits per minute for sign-in attempts and refused requests, answered with 429 and Retry-After. The visitor's address comes from `CF-Connecting-IP` only when that is configured and the request came from the server itself | 1ee69c2 |
| Server files | `deploy/`: a locked-down systemd service and an Nginx site, both listening only on the server, the server config and settings templates, the `family-recipes-users` approval command, and an install, update and rollback guide. `tests/deploy_test.py` guards the safety settings | 86665ef, 61777c9 |
| Privacy | A public privacy policy at `/privacy`, which Google sign-in links to | 762ffc4 |
| Traffic limits | `deploy/family_recipes_traffic.py`, run every minute: pauses the Tunnel past 2 GB in an hour or 1.5 TB in a month, and caps sending at 50 Mbit/s, so the server stays inside its 2 TB allowance | 2c41d67 |
| Backups | `backup.py`: a nightly checked copy of the database and any new photos to a private S3 bucket, and `list` and `restore` commands. `deploy/backup-bucket.yaml` creates the bucket, a server user that can only add and list, a read-only restore user, and email alarms for a missing backup and for size. New pinned dependency `boto3` | (the last commit) |
| Waiting for approval | `notify_admins.py`, run every 5 minutes: emails the admins once about each new person, through the backup alerts' SNS topic. `docs/Adding_People.md` is the admins' guide to adding and removing people | (the last commits) |
| Recipe app on the server | The `deploy/` files run the recipe app in place of the prototype, with photo upload off (`photo_upload` in config.yaml) until the OCR queue exists. The print button's script moved to `static/print.js` because the content policy blocks inline ones | (the last commits) |
| Recipe app sign-in | `signin_routes.py` holds the sign-in pages, request limits and forged-post check, moved out of the prototype. `webapp.py` uses them when `auth.mode` is `cognito`; the stand-in routes are added only when it is `dev`. A signed-out visitor gets a welcome page at `/` and a 401 page elsewhere | b4ab967, 737c18d |
| Docs | The prototype's status and the answered questions in the hosting plan, the Plan_Log entry, and this description | ebcea2d, 6a1ba88 |

## Reviewing

Read it commit by commit. Four places deserve the closest look:

- **Who gets in.** `webapp_db.user_for_identity` (a new identity is always unapproved and never
  an admin), `webapp_db.session_user` (no session for an unapproved user) and `manage_users`
  (the only way to approve someone or make them an admin: on the server, over SSH).
- **The token checks** in `cognito_auth.verify_id_token` and `finish_login`. The tests sign
  tokens with a test key and try each way one can be wrong.
- **Which sign-in runs.** `auth.sign_in_mode`: no mode, an unknown one, or `dev` with a server's
  settings stops the app from starting. `tests/webapp_signin_test.py` requests every page of the
  recipe app without a sign-in and expects a 401.
- **Which address is counted.** `rate_limits.client_address` believes `CF-Connecting-IP` only
  when the setting names it and the request came from the server itself. The service runs
  uvicorn with `--no-proxy-headers` so uvicorn does not rewrite the address first, and Nginx
  drops forwarding headers a visitor sends.

## Changes for existing setups

- **Install again:** `pip install -e ".[dev]"` once, for `pyjwt[crypto]` and `boto3`.
- **Existing users become approved** when the app first opens a database from before this PR.
  They are not linked to a Cognito identity until an admin runs `manage_users link`.
- **To run the prototype on your own computer:** add `paths.signin_db` to `config.yaml` (see
  `config.example.yaml`) and the Cognito settings to `.env` (see `.env.example`). The secrets
  stay in `.env`, which is ignored by git.
- **`manage_users list`** now shows each user's approval, admin role and sign-in identity.

## Behavior that changes

- **The recipe app needs `auth.mode`.** Without it the app used to start and let nobody sign in;
  now it doesn't start. Setups with `auth.mode: dev` work as before.
- **With `cognito`,** a first sign-in never takes over an existing user, even with the same name
  or email. An admin runs `manage_users link` to give someone the recipes already here.
- **The API docs pages (`/docs`) are off** in the recipe app too.
- **A new user is not approved.** Signing in for the first time creates a user who sees
  "Waiting for approval" until an admin approves them on the server.

## How it was checked

- **Tests:** 1,107 pass and 1 is skipped (it needs `tesseract` on the path, as before), with
  93% coverage (80% floor).
- **The recipe app, started in each mode** with a temporary database and made-up Cognito
  settings: the public pages open, the rest ask for a sign-in, `/login` goes to Cognito, and
  `dev` with a server's address refuses to start. Then signed in through the real pool with
  Google, on a laptop.
- **Backups:** tested against a stand-in for S3, and the AWS template passes `cfn-lint`. On
  the server, the first backup and the nightly one ran, and a restore drill brought back the
  right users (`deploy/README.md`).
- **On a computer:** sign-in through the real Cognito pool, waiting for approval, approval with
  `manage_users --prototype`, `/me` and sign-out.
- **On the server, Dec 18:** the steps in `deploy/README.md` on Ubuntu 24.04, then the joint
  acceptance tests over the public address: health; signed-out, forged-session and fake-callback
  requests refused; sign-out from another site refused; two test users each waited for approval
  and then signed in at the same time; the request limit answered 429 after 30 refused requests
  and counted the visitor's real address; a faked `CF-Connecting-IP` was refused by Cloudflare;
  after a reboot everything came back and the users were kept. The details are in the hosting
  plan, section 3.

## Decisions

- **Cognito, not Cloudflare Access.** Access is free for this size but is not the right product
  for family sign-in in the long term. Cognito handles Google and email sign-in.
- **Approval only by hand on the server.** No web page, sign-in or Cognito setting can approve a
  person or make them an admin.
- **The prototype went public before the bandwidth layers**, on conditions: test users only, no
  uploads, and the budget alert, network alarm and request limits in place first. The exception
  ends before any real recipe or family member is added.
- **The prototype shares code, not a database, with the real app.** One design for users and
  sessions, and test users never mix with real ones.
- **Generous limits.** They protect costs, not ration the family.
- **Account values stay out of the repository.** The domain, Cognito IDs and server address are
  kept in `docs/tmp/`, which is ignored by git. The `deploy/` files name only the server's fixed
  locations, which the code standards now allow there.

## Not in this PR

Admin B's access to the server; the OCR queue and shrinking photos in the browser. They are in `Hosting_Decision_Plan.md`.

## Code standards

All checks in [`docs/CODE_STANDARDS.md`](../CODE_STANDARDS.md) hold: 1,107 tests pass with 93%
coverage (80% floor), and ruff, `ty` and `git diff --check` are clean.
