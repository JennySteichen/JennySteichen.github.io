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
| Backups | S3 | Cloudflare R2 (or S3) | Either works. R2 has no download fees. |
| Second admin | IAM or Identity Center user with MFA | Cloudflare account member with MFA, plus SSH to the server | Both work. |

**Chosen (after the Dec 17 review): a mix.**

| Piece | Choice |
|---|---|
| Domain, DNS, DNSSEC | Cloudflare (done Dec 17) |
| Front door | Cloudflare HTTPS, DDoS protection and rate limiting, through a Cloudflare Tunnel. The server has no open web ports. |
| Sign-in | **Amazon Cognito**: Google plus email sign-in for relatives with no Google account. Self-registration off, SMS off, an admin approves each person. |
| App server | Lightsail, in Virginia (`us-east-1`). Currently 512 MB; whether that is enough is still open (section 4). |
| Backups | Cloudflare R2 or Amazon S3, in a private bucket of their own. Nightly, kept 30 days. An alert if backups grow to several GB. |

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
5. **Protection:** layers 3 to 6: Nginx limits, app limits, the outbound speed cap, usage
   counters and alerts to both admins.
6. **Backups:** nightly backup to R2, then a **restore drill**: restore last night's backup
   to a scratch copy and open a recipe from it. A backup that has not been restored is not
   a backup.
7. **Go public:** connect the Cloudflare Tunnel and turn on the Cloudflare edge rules
   (layers 1 and 2). Check from outside that no port but SSH answers, and that `/docs` and
   photos need sign-in.
8. **Test:** a family member signs in and tries it.
9. **Invite the family.**
10. **After launch:** layer 7, the automatic cutoff, built and tested with lowered
    thresholds.

## 4. Open questions

- **Server size.** The server is 512 MB. Find out whether that, plus a swap file, is enough,
  or whether it runs out of memory. The sign-in prototype is small and should fit. Photo
  upload with OCR and PDF generation use much more memory, so test those before they go
  on the server. Also confirm the plan's monthly transfer allowance in the console: the
  smallest plans may allow less than 2 TB, and the outbound speed cap (section 5, layer 5)
  must be set below whatever the allowance is.
- **Backup size alert.** Decide how to get an alert when backups grow to several GB, in
  whichever of R2 or S3 we use.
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
| 5. Outbound speed cap (tc) | Caps outbound traffic below the plan's monthly allowance. For a 2 TB allowance, about 4 Mbit/s (about 1.34 TB a month). For a 1 TB allowance, about 2.5 Mbit/s (about 0.8 TB). | Keep. A few lines of configuration that put a hard limit on what the server can send. |
| 6. Usage tracking and alerts | Counters that survive reboots, plus a Lightsail network alarm, an AWS budget alert and Cloudflare notifications to both admins | Keep. Needed even with the cap, because inbound traffic also uses the allowance. |
| 7. Automatic cutoff | Stops the tunnel at 75% of the plan's monthly allowance (1.5 TB for a 2 TB allowance) | Keep as the last resort. Build it last and test it with lowered thresholds. SSH must keep working so we can recover. |

## 6. Domain notes

- **Registrar and DNS:** Cloudflare, registered Dec 17.
- **DNSSEC: on**, confirmed active in the dashboard. Cloudflare is both registrar and DNS host, so it adds and maintains the DS
  record at the registry itself. Nothing to copy by hand.
- **Before moving DNS away from Cloudflare** (to Route 53 or anywhere else): turn DNSSEC off
  first, wait a day or two for the DS record to clear, and only then change nameservers.
  Changing nameservers while DNSSEC is on can make the domain stop resolving until it is
  fixed.
