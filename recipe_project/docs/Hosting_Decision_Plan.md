# Hosting Decision Plan

Written for the Dec 17 hosting meeting. It sits beside
[recipe_app_aws_hosting_plan.md](recipe_app_aws_hosting_plan.md), which holds the
detailed AWS design, and it does not replace it. If the meeting picks something other than
AWS, that plan gets revised afterward.

**Why now:** [Project_Plan.md](Project_Plan.md) targets a deploy on Dec 21 and the family
invite on Dec 23 to 24. These are targets, not deadlines: the app goes public only when
Cognito sign-in and the protection layers are done (section 3), and the invite moves if
they are not.

## 1. Roles

| Role | Who | Can do |
|---|---|---|
| Account owner and payer | Admin A | Owns the account, billing and root login. Full admin. |
| Second admin | Admin B | Same full admin access as Admin A, so either can cover for the other. |

- **Root or owner login:** only Admin A knows it. It has MFA and is not used day to day.
  Both admins work through their own named logins, each with MFA.
- **Deploy and restore:** both admins have identical, full permissions, including deploying
  and restoring from backup. Neither is primary. To avoid two people changing the server at
  once, whoever starts a deploy or restore tells the other first.
- **Approving family members:** either admin, by a command run on the server over SSH
  (section 3).
- **Billing:** a monthly budget alert (suggest $20) to Admin A.

## 2. The question: AWS, Cloudflare, or a mix

The app is FastAPI with a SQLite file and local photo files. That needs a server that runs
Python and keeps a disk. Cloudflare's own hosting (Workers, D1, R2) is built differently,
so moving the whole app there would be a rewrite, not a deploy. That isn't realistic by
Dec 21. The real choice is where each *piece* lives.

| Piece | A. All AWS (current plan) | B. Cloudflare for the front door, a server for the app | Notes |
|---|---|---|---|
| Domain and DNS | Route 53 | Cloudflare Registrar and DNS | Both are at-cost or close. Check the price of the chosen domain. |
| Sign-in | Cognito (Google, Microsoft, email and password) | Cloudflare Access (Google, Microsoft, emailed one-time code) | The one-time code helps relatives with no Google or Microsoft account. Access is free for small groups, but confirm the current limit. |
| App server | Lightsail | A small server anywhere: Lightsail, another VPS, or a home machine behind a Cloudflare Tunnel | Cloudflare has no plain server for Python plus SQLite. |
| HTTPS | Let's Encrypt on Nginx | Cloudflare provides it, with a Tunnel needing no open ports | Less to maintain. |
| Backups | S3 | Cloudflare R2 (or S3) | Either works. R2 has no download fees. **S3 chosen Dec 19.** |
| Second admin | IAM or Identity Center user with MFA | Cloudflare account member with MFA, plus SSH to the server | Both work. |

**Chosen (after the Dec 17 review): a mix.**

| Piece | Choice |
|---|---|
| Domain, DNS, DNSSEC | Cloudflare (done Dec 17) |
| Front door | Cloudflare HTTPS, DDoS protection and rate limiting, through a Cloudflare Tunnel. The server has no open web ports. |
| Sign-in | **Amazon Cognito**: Google plus email sign-in for relatives with no Google account. Self-registration off, SMS off, an admin approves each person. |
| App server | Lightsail, in Virginia (`us-east-1`). Upgrade from 512 MB to **1 GB** for headroom (memory test in section 6). |
| Backups | Amazon S3 (chosen Dec 19), in a private bucket of their own. Nightly, kept 30 days; a deleted photo up to 45, so every kept database still has its photos. An alert if backups grow to several GB. |

**Why Cognito and not Cloudflare Access:** Access is built for companies guarding internal
tools, not for a family app with its own users, and its free plan ends at 50 users. The app
needs its own sessions and permission checks either way, so Access would not save that
work. Cognito charges per active user, not per request, so attacks on the login page do
not raise the bill.

App work this needs:

- Replace the stand-in sign-in with Cognito: authorization code flow with PKCE, state and
  nonce; check the token on the server; map each person by issuer and subject to the
  users table; check approval before creating a session.
- Sessions stored on the server, so an admin can revoke them, with Secure, HttpOnly and
  SameSite cookie flags and CSRF protection.
- The app refuses to start in production while the stand-in sign-in is on.

### Price comparison (looked up Dec 17, 2026; rough, from public pages and comparison sites)

| Item | A. All AWS | B. Cloudflare front door plus Lightsail (chosen, with Cognito) |
|---|---|---|
| Server (Lightsail, 1 GB class) | about $5 to $7 per month | same |
| Domain (.com) | about $16 per year (Route 53) | about $11 per year (Cloudflare, at cost) |
| DNS | Route 53 hosted zone, about $0.50 per month | included with the domain |
| Sign-in | Cognito: free up to 10,000 monthly users | Cognito, same (Cloudflare Access, free up to 50 users, was considered and not chosen) |
| Backups and exports | S3: pennies for our size | R2: free up to 10 GB, then $0.015 per GB-month |
| **Rough total** | **about $7 to $13 per month** | **about $6 to $12 per month** |

- **The difference is about $1 to $2 a month.** Price should not decide this. The server is
  the main cost in both, and it is the same server.
- **Cloudflare Access cliff:** the free plan stops at 50 users, and the paid plan is about
  $7 per user per month. That is far above our ten relatives, but it is a hard edge, unlike
  Cognito's 10,000.
- **Lightsail prices** were not on a page I could read directly. The $5, $7 and $12 figures
  for 512 MB, 1 GB and 2 GB come from secondary sources, and IPv6-only plans are a little
  cheaper. Check the Lightsail console for the real price. A stopped Lightsail server is
  still billed. Only deleting it stops the charge.
- Sources: [Lightsail pricing](https://aws.amazon.com/lightsail/pricing),
  [Cognito pricing](https://aws.amazon.com/cognito/pricing),
  [R2 pricing](https://developers.cloudflare.com/r2/pricing),
  [Cloudflare Zero Trust plans](https://www.cloudflare.com/plans/sase-zero-trust),
  [domain price comparison](https://costgoat.com/compare/domains/com).

## 3. Work after the meeting

**Rule:** being deployed and being reachable from the internet are separate milestones.
The app is not reachable by anyone but the admins until Cognito sign-in and protection
layers 1 to 6 (section 5) are done. Dec 24 is a target for the invite, not a deadline: if
the work is not finished, the invite moves, and no layer is skipped.

### Exception: the sign-in prototype

The first development target is a sign-in-only prototype: two test users sign in through
Cognito and see a greeting. It may go public through the Tunnel **before** layers 5 and 6
are done, on these conditions:

- Test identities only. **No real recipes and no real family members.**
- No uploads, no OCR, no exports: only small pages, so traffic stays tiny.
- Before the Tunnel is connected: the AWS budget alert, a Lightsail network alarm (an email
  when outbound traffic passes a set amount), and the login and failed-request rate limits
  in Nginx and the app.

**This exception ends before any real recipe or real user is added.** By then, every rule
above applies in full.

**How the prototype is built:** the Cognito sign-in, session and user code is written once,
inside the existing app package, and the prototype is a small entry point that uses only
those parts, with its own database file. The real app later uses the same parts in place
of the stand-in sign-in. The existing users table gets the new columns (Cognito issuer and
subject, email, approved), so there is one design for both.

**Admin and approval are granted only by hand on the server.** An admin connects with SSH
and runs a command-line tool to approve a person or make them an admin. No web page, sign-in
or Cognito setting can grant either. Signing in for the first time creates an unapproved,
non-admin user.

### Status, Dec 18: the sign-in prototype is live

The prototype runs on the 1 GB Lightsail server at the bare domain (the real app will later
replace it at the same address), following [deploy/README.md](../deploy/README.md).

- **Server:** Ubuntu 24.04, Python 3.14 from uv in `/opt`. The app runs as its own user that
  cannot sign in and can write only its database folder. Inbound ports: SSH only (Lightsail
  firewall and the server itself); SSH accepts keys only.
- **Before the Tunnel, as the exception requires:** AWS budget alert, Lightsail network alarm
  (outbound 500 MB or more in 5 minutes; Lightsail allows one email contact per region, so it
  goes to Admin A only), and the Nginx and app request limits.
- **Public:** Cloudflare Tunnel to Nginx, Always Use HTTPS, and the Cloudflare rate-limiting rule
  (50 requests per 10 seconds per address).
- **Acceptance tests passed:** HTTPS health check; signed-out, forged-session and fake-callback
  requests refused; sign-out from another site refused; two test users each waited for approval,
  were approved on the server and signed in at the same time; the app's limit counted the
  visitor's real address and a faked address was refused by Cloudflare; after a reboot the app,
  Nginx and Tunnel came back and the users were kept.
- **Learned:** Cognito sends no reset email to a user who never finished the first sign-in; an
  admin sets a temporary password instead. Nginx needs a restart, not a reload, to close the
  default site's port 80.

**Dec 19:** Google sign-in works. The recipe app can use the same Cognito sign-in (step 4), but
is not on the server yet. Admin B's SSH key and console access are put off for now. Steps 5 to 10 below still apply before any real recipe or family member.

1. **Done Dec 17:** domain registered with Cloudflare, DNSSEC active.
2. **Server:** create the Lightsail server. Add Admin B with MFA. Set the budget alerts.
   Close every inbound port except SSH, on IPv4 and IPv6. SSH is open to any address but
   accepts **keys only**: each admin has their own key, password login and root login are
   off. We chose not to restrict SSH by IP address, because home addresses change and
   could lock us out. Lightsail's browser SSH is a second way in.
3. **Private deploy:** Nginx and the app running as services, both listening only on the
   server itself. The app runs with test data, and admins reach it only through an SSH
   tunnel. No Cloudflare Tunnel yet, so it has no public address.
4. **Sign-in:** set up Cognito and replace the stand-in sign-in in the app (section 2).
   Add the check that refuses to start in production with the stand-in on.
5. **Protection:** layers 3 to 7: Nginx limits, app limits, the hourly and monthly traffic
   limits with their usage counters, and alerts to both admins.
6. **Backups:** nightly backup to S3, then a **restore drill**: restore last night's backup
   to a scratch copy and open a recipe from it. A backup that has not been restored is not
   a backup.
7. **Go public:** connect the Cloudflare Tunnel and turn on the Cloudflare edge rules
   (layers 1 and 2). Check from outside that no port but SSH answers, and that `/docs` and
   photos need sign-in.
8. **Test:** a family member signs in and tries it.
9. **Invite the family.**
10. **After launch:** nothing planned. The automatic cutoff (layer 7) was moved up to step 5.

## 4. Open questions

- **Answered Dec 18: server memory.** 909 MB total and 590 MB available before anything was
  installed, plus 1 GB of swap. The running prototype uses about 73 MB, under a 400 MB cap.
  That leaves room for the OCR numbers in section 6. PDF generation has not been measured yet.
- **Answered Dec 18: transfer allowance.** 2,048 GB (2 TB) a month, so the traffic
  limits are 2 GB an hour and 1.5 TB a month (section 5, layers 5 to 7).
- **Answered Dec 19: backup size alert.** A CloudWatch alarm emails the admins when the bucket
  passes 5 GB, and another when no backup succeeds for over a day. Both are in
  `deploy/backup-bucket.yaml`, which is not set up in AWS yet.
- Which relatives have no Google or Microsoft account? They will use email sign-in, but it
  is still worth knowing before the invite.
- Do we want a "request access" page, or do relatives ask an admin directly?

## 5. Layered protection

Two layers of defense: Cloudflare stops most bad traffic before it arrives, and limits on
the server cap the damage if something gets through or our own code misbehaves. Based on
the revised hosting proposal from the Dec 17 review.

| Layer | What it does | View |
|---|---|---|
| 1. Cloudflare edge | DDoS protection, the free rate-limiting rule, and optionally firewall rules (for example, block the API docs, or allow only the countries the family lives in) | Keep, and add the firewall rules |
| 2. Tunnel, no open ports | Nothing reaches the server except through Cloudflare | Keep. The strongest piece. |
| 3. Nginx | Upload size limits and request and connection limits, applied before Python | Keep, with numbers sized for about ten users |
| 4. App limits | OCR and export concurrency of 1, storage quotas, limits per signed-in user | Keep |
| 5. Hourly share and speed cap | The server may move 2 GB an hour, counting both directions; past that the tunnel pauses until the next hour. Sending is capped at 50 Mbit/s so little can leave between the checks, which run every minute. | Built Dec 19 (`deploy/family_recipes_traffic.py`). Replaces a constant 4 Mbit/s cap, which would have made every photo slow. |
| 6. Usage tracking and alerts | Counters that survive reboots, plus a Lightsail network alarm, an AWS budget alert and Cloudflare notifications to both admins | Counters built Dec 19 with layer 5. Cloudflare notifications still to do. |
| 7. Automatic cutoff | Stops the tunnel at 75% of the plan's monthly allowance (1.5 TB for a 2 TB allowance) | Built Dec 19 with layer 5; it was planned for after launch. SSH keeps working so we can recover. |

## 6. Photo upload and OCR limits

Built Dec 20 on `feat/add-recipes` (`photo_reader.py`, `photo_queue.py`, `static/upload.js`).

### Memory test (Dec 17, on Windows, two test photos)

| What the browser sends | Size sent | Server memory during OCR |
|---|---|---|
| Original phone photo | 2.4–3.3 MB | 250–261 MB |
| Shrunk to 3,000 px, color | 0.6–0.8 MB | 192–198 MB |
| Shrunk to 3,000 px, grayscale | 0.55–0.7 MB | 153–159 MB |

The app itself idles at about 72 MB. Most of the OCR memory is the app decoding the full
photo, not Tesseract (about 55–65 MB). Linux numbers are usually similar or a little lower.

**With the page laid out flat first** (`page_layout.py`, Dec 20): 126–133 MB and 2 to 3 seconds
for the helper and Tesseract together, on Windows with three phone photos. Two pages in one
upload: 141 MB and 11 seconds.

**Browser shrinking:** the upload page shrinks the photo to 3,000 px on the long side, and
converts it to grayscale, before sending. The server still enforces the 15 MB limit and
shrinks the photo itself, because it cannot trust what a browser sends. Compared on
three real phone photos (Dec 20), the shrunk ones read about as well as the originals.

### OCR line

1. **One OCR at a time, three waiting.** A fourth waiting upload is turned away at once.
   **One per person:** someone with a photo already reading or waiting cannot add another.
2. **OCR runs in a short-lived helper process**, so its memory is returned when it exits and
   a crash or hang there does not take the app down. Each photo has a **time limit of about
   30 seconds**. When it runs out, the helper is stopped and the person sees **"Uploading the
   photo timed out. Please try again."**
3. **Cheap checks first:** sign-in, approval, the one-per-person rule and a reserved waiting
   slot are checked before the photo is decoded.

**When the line is full:** status 503 with Retry-After of about 30 seconds, and the upload
page again with "Several photos are being read right now, so yours wasn't added. Please try
again in a minute." The chosen section is kept and nothing is saved. A person who already
has a photo in line gets status 429 and "Your last photo is still being read. Wait for it to
finish first." Each turn-away is logged, so a burst of them reaches the admins as a warning.

**How the waiting works:** the upload page waits for its turn and shows "Reading your
photo…". A counter in the app does the limiting, so the app runs as a **single process**. If
it ever runs more than one, the counter must move somewhere they share, such as SQLite.
Waiting plus OCR must stay under Cloudflare's 100-second limit for one request. Three slow
photos ahead could take 90 seconds by themselves, so nobody waits more than **60 seconds**:
after that they get the "line is full" answer. If waits ever get long, move to a background job
queue in SQLite that the page checks back on.

**Worst-case memory with these limits:** about 250 MB for Ubuntu and services, 72 MB for the
app, about 200 MB for one OCR, and 45 MB for three waiting 15 MB uploads: **about 570 MB of
1 GB**, however much traffic arrives.

### A harmful photo can't take the site down (built Dec 20)

A specially made image can be small to upload but enormous once decoded. This was going to be
a later phase, but came with the helper: photos are opened only there, never in the app. The
helper refuses more than 60 megapixels before decoding, and on the server it is the first
thing stopped if memory runs out, while the site keeps running. It doesn't get the app's
secrets, and the photo kept is a fresh copy without the location a phone adds.

**Still open:** a storage limit per person (layer 4 in section 5).

## 7. Domain notes

- **Registrar and DNS:** Cloudflare, registered Dec 17.
- **DNSSEC: on**, confirmed active in the dashboard. Cloudflare is both registrar and DNS host, so it adds and maintains the DS
  record at the registry itself. Nothing to copy by hand.
- **Before moving DNS away from Cloudflare** (to Route 53 or anywhere else): turn DNSSEC off
  first, wait a day or two for the DS record to clear, and only then change nameservers.
  Changing nameservers while DNSSEC is on can make the domain stop resolving until it is
  fixed.
