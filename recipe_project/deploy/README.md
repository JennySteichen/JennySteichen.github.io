# Running the recipe app on the server

How either admin installs, updates and rolls back the recipe app on the Lightsail server.
The plan and the reasons are in [docs/Hosting_Decision_Plan.md](../docs/Hosting_Decision_Plan.md).
Whoever starts an install, update or rollback tells the other admin first.

Written for Ubuntu 24.04 LTS. Every command runs on the server, over SSH.

## How it fits together

```text
visitor ──https──▶ Cloudflare ──Tunnel──▶ cloudflared ──▶ Nginx 127.0.0.1:8080 ──▶ app 127.0.0.1:8000
```

Nothing listens on a public address except SSH (port 22). Nginx and the app listen only on
this machine, so the only way in from the web is through the Tunnel.

| File in deploy/ | Installed as | What it is |
| --- | --- | --- |
| `family-recipes.service` | `/etc/systemd/system/family-recipes.service` | Runs the app as the `family-recipes` user, locked down |
| `nginx-family-recipes.conf` | `/etc/nginx/sites-available/family-recipes` | Request limits and security headers in front of the app |
| `config.server.yaml` | `/etc/family-recipes/config.yaml` | Where the database is, the sign-in mode, photo upload on or off |
| `config/categories.yaml` (not in deploy/) | `/etc/family-recipes/categories.yaml` | The recipe categories; the app needs it beside its config |
| `app.env.example` | `/etc/family-recipes/app.env` (root only, 0600) | Cognito settings and secrets |
| `family-recipes-users` | `/usr/local/bin/family-recipes-users` | Approve users and grant admin |
| `family-recipes-backup.service`, `.timer` | `/etc/systemd/system/` | Back up to S3 every night |
| `backup.env.example` | `/etc/family-recipes/backup.env` (root only, 0600) | The bucket's name and the limited backup key |
| `family-recipes-notify.service`, `.timer` | `/etc/systemd/system/` | Email the admins when someone is waiting for approval |
| `family-recipes-backups` | `/usr/local/bin/family-recipes-backups` | List and restore backups |
| `backup-bucket.yaml` | A CloudFormation stack in AWS | The backup bucket, its users and its alerts |
| `family_recipes_traffic.py` | `/usr/local/sbin/family-recipes-traffic` | Keeps the server inside its transfer allowance |
| `family-recipes-traffic.service`, `.timer` | `/etc/systemd/system/` | Run that check every minute and at start-up |

| Place | What's there | Owner |
| --- | --- | --- |
| `/opt/family-recipes/src` | This repository, checked out | root |
| `/opt/family-recipes/python` | Python 3.14 | root |
| `/opt/family-recipes/venv` | The app and its packages | root |
| `/var/lib/family-recipes` | The recipe database, and photos in `uploads/`: the only place the app can write | family-recipes |

The app can't change its own code or settings: they belong to root.

## Before the first install

```sh
free -m            # memory and swap: note the numbers in the plan's open questions
lsb_release -d     # should say Ubuntu 24.04
sudo ss -lntu      # what's listening now
```

## First install

1. Packages, and the user the app runs as (it can't sign in):

   ```sh
   sudo apt update
   sudo apt install -y nginx git sqlite3 curl tesseract-ocr
   sudo useradd --system --no-create-home --shell /usr/sbin/nologin family-recipes
   ```

2. Python 3.14. Ubuntu 24.04 comes with 3.12, so install 3.14 with uv, into `/opt` where
   the locked-down service can read it (not a home folder):

   ```sh
   curl -LsSf https://astral.sh/uv/install.sh | sudo env UV_INSTALL_DIR=/usr/local/bin sh
   sudo mkdir -p /opt/family-recipes
   sudo env UV_PYTHON_INSTALL_DIR=/opt/family-recipes/python uv python install 3.14
   sudo env UV_PYTHON_INSTALL_DIR=/opt/family-recipes/python \
       uv venv --python 3.14 /opt/family-recipes/venv
   ```

3. The code, then the app with its pinned packages:

   ```sh
   sudo git clone --branch feat/hosting <repository URL> /opt/family-recipes/src
   sudo uv pip install --python /opt/family-recipes/venv/bin/python \
       /opt/family-recipes/src/recipe_project
   ```

4. Settings. The config file is readable by everyone; the settings file only by root:

   ```sh
   cd /opt/family-recipes/src/recipe_project/deploy
   sudo install -d -m 0755 /etc/family-recipes
   sudo install -m 0644 config.server.yaml /etc/family-recipes/config.yaml
   sudo install -m 0644 ../config/categories.yaml /etc/family-recipes/categories.yaml
   sudo install -m 0600 app.env.example /etc/family-recipes/app.env
   /opt/family-recipes/venv/bin/python -c "import secrets; print(secrets.token_urlsafe(48))"
   sudo nano /etc/family-recipes/app.env
   ```

   In the editor, fill in the Cognito values, `APP_BASE_URL=https://<hostname>`, the
   `SESSION_SECRET` just printed, and the Cognito client secret. Make a new session secret
   here: never reuse the one on a laptop. Don't paste secrets into chat or a document.

   In Cognito, add `https://<hostname>/auth/callback` to the allowed callback URLs and
   `https://<hostname>/` (with the slash) to the allowed sign-out URLs.

5. Start the app, and check it answers on this machine only:

   ```sh
   sudo install -m 0644 family-recipes.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now family-recipes
   systemctl status family-recipes
   curl -s http://127.0.0.1:8000/health
   ```

   If it doesn't start, `journalctl -u family-recipes -n 50` shows why: a missing or wrong
   setting is named there.

6. Nginx in front of it, with Ubuntu's default site (which listens on port 80) removed:

   ```sh
   sudo install -m 0644 nginx-family-recipes.conf /etc/nginx/sites-available/family-recipes
   sudo ln -sf /etc/nginx/sites-available/family-recipes /etc/nginx/sites-enabled/family-recipes
   sudo rm -f /etc/nginx/sites-enabled/default
   sudo nginx -t
   sudo systemctl restart nginx
   curl -s http://127.0.0.1:8080/health
   sudo ss -lntu
   ```

   Restart, not reload: a reload can leave the default site's port 80 open.

   `ss` should show 127.0.0.1:8000 and 127.0.0.1:8080, and nothing public except port 22.

7. The approval command:

   ```sh
   sudo install -m 0755 family-recipes-users /usr/local/bin/family-recipes-users
   sudo family-recipes-users list
   ```

8. The traffic limits (next section):

   ```sh
   sudo install -m 0755 family_recipes_traffic.py /usr/local/sbin/family-recipes-traffic
   sudo install -m 0644 family-recipes-traffic.service family-recipes-traffic.timer \
       /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable family-recipes-traffic.service
   sudo systemctl enable --now family-recipes-traffic.timer
   ```

Don't connect the Tunnel until the plan's before-launch list is done: the AWS budget alert,
the Lightsail network alarm, and the request and traffic limits running.

## Traffic limits

Every minute the server adds up what it sent and received. Hours and months are UTC.

| Limit | What happens |
| --- | --- |
| 2 GB in an hour | The Tunnel pauses until the next hour starts |
| 1,500 GB in a month | The Tunnel stays off until the next month |
| 50 Mbit/s sending, always | Little can leave between two checks |
| The check itself fails | The Tunnel stops until an admin starts it: `sudo systemctl start cloudflared` |

While the Tunnel is off the site is offline, but the app and SSH keep running. The plan allows
2,048 GB, so there is room for the minute between checks.

```sh
sudo family-recipes-traffic --status                         # the totals
sudo journalctl -u family-recipes-traffic --since today      # when it paused, and why
```

To test it, pretend the hour's share is zero. The site goes offline, and the next check (within
a minute) brings it back:

```sh
sudo family-recipes-traffic --hour-gb 0
```

To bring the site back during a real pause, first find out what used the traffic. Then turn the
check off with `sudo systemctl stop family-recipes-traffic.timer`, start `cloudflared`, and turn
the check on again (`start`) as soon as possible: nothing limits the total while it is off.

## Backups

Every night at 08:20 UTC the server copies the database, checks the copy, and sends it to a
private S3 bucket with any new photos.

| What | Kept |
| --- | --- |
| Database backups | 30 days |
| Photos still in the app (`photo_days` in the config, 15 days) | As long as they are there; sent again every 15 days |
| Photos deleted from the app | Up to 45 days, so every database backup kept still has its photos |
| A file that was overwritten | 7 more days, in case someone with the server's key did it |

AWS emails the admins when no backup has succeeded for over a day (even if the whole server is
down), when backups work again, and when the bucket passes 5 GB.

### Set up AWS, once

1. In the AWS console, in **us-east-1**: **CloudFormation → Create stack → With new resources**.
   Choose **Upload a template file** and pick `deploy/backup-bucket.yaml`.
2. Stack name `family-recipes-backups`. Fill in the admin email, and the second one or blank.
3. Accept the defaults on the next page, tick the box that says the stack creates IAM resources,
   and create it. It takes a minute or two.
4. Each admin opens the email from AWS Notifications and clicks **Confirm subscription**. Without
   that, no alert arrives. An alert about a missing backup is expected until the first one runs.
5. On the stack's **Outputs** tab, note `BucketName`, `AlertTopicArn` and `ServerUserName`.
6. **IAM → Users →** that server user **→ Security credentials → Create access key**, for an
   application running outside AWS. Keep the page open for the next part. Make no key for the
   restore user.

What the stack creates (the names on its **Resources** tab):

| Name | What it is |
| --- | --- |
| `BackupBucket` | The private storage for backups. Deleting the stack keeps it. |
| `BackupBucketPolicy` | Allows only encrypted connections to the bucket |
| `ServerUser` | The server's user: can add and list backups (not read or delete them) and send alerts |
| `RestoreUser` | Can only read backups. Has no key except during a restore. |
| `AlertTopic` | Sends the alert emails, and the ones about people waiting |
| `AdminSubscription`, `SecondAdminSubscription` | Who gets them (the second only if filled in) |
| `BackupMissingAlarm` | Emails when no backup has succeeded for over a day |
| `BackupSizeAlarm` | Emails when the backups pass the size limit (5 GB) |

To change an email address or the size limit, update the stack rather than editing these by hand.

### Set up the server, once

Update the app first ("Updating" below), then:

```sh
cd /opt/family-recipes/src/recipe_project/deploy
sudo install -m 0600 backup.env.example /etc/family-recipes/backup.env
sudo nano /etc/family-recipes/backup.env      # bucket, topic and the server user's key
sudo install -m 0755 family-recipes-backups /usr/local/bin/family-recipes-backups
sudo install -m 0644 family-recipes-backup.service family-recipes-backup.timer \
    /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start family-recipes-backup    # the first backup, now
sudo journalctl -u family-recipes-backup -n 20
sudo systemctl enable --now family-recipes-backup.timer
systemctl list-timers family-recipes-backup.timer
```

The log should say `Backed up ... recipes and ... users`. Don't turn the timer on until it does.

### Restore drill

Do this once after setting up and again after big changes: a backup that has never been restored
isn't known to work. It doesn't touch the live database.

1. In IAM, create an access key for the stack's `RestoreUserName`.
2. On the server, with the stack's `BucketName`. Each command asks for the restore user's key:

   ```sh
   sudo family-recipes-backups --bucket <BucketName> list
   sudo family-recipes-backups --bucket <BucketName> restore \
       --to /var/lib/family-recipes/restored
   ```

   Add `--backup <name from the list>` for an older one. It prints how many recipes, users and
   photos came back; compare them with the live app.
3. Delete the restore user's access key in IAM.
4. After a drill, remove the copy: `sudo rm -r /var/lib/family-recipes/restored`.

### Restoring for real

Tell the other admin first. Restore into a folder as in the drill, check the numbers, then swap
it in. The old database and photos are kept beside it:

```sh
sudo systemctl stop family-recipes
sudo sh -c 'cd /var/lib/family-recipes && mkdir before-restore &&
    for f in webapp.db webapp.db-wal webapp.db-shm uploads; do
        if [ -e "$f" ]; then mv "$f" before-restore/; fi
    done && mv restored/* . && rmdir restored'
sudo systemctl start family-recipes
curl -s http://127.0.0.1:8080/health
```

Everyone's approval and sign-in go back to how they were in that backup: run
`sudo family-recipes-users list` and revoke anyone who was revoked since. Delete `before-restore`
once you're sure.

If the server itself is gone, do the first install on a new one, then restore.

## Approving people

Only an admin, signed in over SSH, can approve someone or make them an admin. The steps for adding
someone, from inviting them to their first recipe, are in
[docs/Adding_People.md](../docs/Adding_People.md).

```sh
sudo family-recipes-users pending     # who signed in and is waiting
sudo family-recipes-users approve 3
sudo family-recipes-users revoke 3    # no longer approved, and signed out everywhere
sudo family-recipes-users --help      # every command
```

The server emails the admins when someone new is waiting: within about 5 minutes, and at most
once an hour. It uses the backup alerts' topic and key, so set up "Backups" first, then:

```sh
cd /opt/family-recipes/src/recipe_project/deploy
sudo install -m 0644 family-recipes-notify.service family-recipes-notify.timer \
    /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start family-recipes-notify     # no output means it worked
sudo systemctl enable --now family-recipes-notify.timer
```

## Putting the recipes on the server

Once, after the first install, or to replace the prototype (the app before the recipes). Only one
copy of the recipes is the real one: after this it is the server's, so don't edit recipes on the
laptop any more.

1. On the laptop, from `recipe_project/`, make a complete copy of the database and send it. The
   server's address is on the instance's page in Lightsail:

   ```powershell
   .venv\Scripts\python -c "from astras_recipe_app.webapp_db import copy_database; copy_database('data/webapp.db', 'data/webapp-for-server.db')"
   scp data/webapp-for-server.db ubuntu@<server address>:
   ```

2. On the server, update the code as in "Updating", but stop before the restart. Then install the
   recipe app's files:

   ```sh
   cd /opt/family-recipes/src/recipe_project/deploy
   sudo systemctl stop family-recipes
   sudo install -m 0644 config.server.yaml /etc/family-recipes/config.yaml
   sudo install -m 0644 ../config/categories.yaml /etc/family-recipes/categories.yaml
   sudo install -m 0644 family-recipes.service family-recipes-backup.service /etc/systemd/system/
   sudo install -m 0755 family-recipes-users family-recipes-backups /usr/local/bin/
   sudo install -m 0644 nginx-family-recipes.conf /etc/nginx/sites-available/family-recipes
   sudo nginx -t
   ```

3. Put the database in place and start the app:

   ```sh
   sudo install -o family-recipes -g family-recipes -m 0600 \
       ~/webapp-for-server.db /var/lib/family-recipes/webapp.db
   rm ~/webapp-for-server.db
   sudo systemctl daemon-reload
   sudo systemctl start family-recipes
   sudo systemctl reload nginx
   curl -s http://127.0.0.1:8080/health
   sudo family-recipes-users list
   ```

4. Sign in on the site and open a recipe. Then back up at once:

   ```sh
   sudo systemctl start family-recipes-backup
   sudo journalctl -u family-recipes-backup -n 5 --no-pager
   ```

   It should say how many recipes it backed up. Delete `data/webapp-for-server.db` on the laptop.

The prototype's database (`signin_prototype.db`) stays in `/var/lib/family-recipes`, unused. To go
back to the prototype, follow "Rolling back" and install that commit's files from `deploy/` again.

## Updating

```sh
cd /opt/family-recipes/src
sudo git rev-parse --short HEAD       # write this down: it's what you roll back to
sudo git pull
sudo sqlite3 /var/lib/family-recipes/webapp.db \
    ".backup /var/lib/family-recipes/before-update.db"
sudo uv pip install --reinstall-package astras-recipe-app \
    --python /opt/family-recipes/venv/bin/python /opt/family-recipes/src/recipe_project
sudo systemctl restart family-recipes
curl -s http://127.0.0.1:8080/health
```

If a file in `deploy/` changed, install it again as in the first install (step 4 for the
config and categories, 5 for the service, 6 for Nginx, 7 for the approval command), then `sudo systemctl daemon-reload` and restart.
The settings file is never replaced: add any new setting to it by hand.

## Changing how long photos are kept

Uploaded photos are deleted `photo_days` days after they were added. Either admin can change the
number on the server:

```sh
sudo nano /etc/family-recipes/config.yaml      # change the number after photo_days:
sudo systemctl restart family-recipes
curl -s http://127.0.0.1:8080/health
```

The messages on the site change with it. A lower number deletes older photos right after the
restart, for good. Make the same change in `deploy/config.server.yaml` in the repository, or the
next time that file is installed the old number comes back.

## Rolling back

```sh
cd /opt/family-recipes/src
sudo git checkout <the commit you wrote down>
sudo uv pip install --reinstall-package astras-recipe-app \
    --python /opt/family-recipes/venv/bin/python /opt/family-recipes/src/recipe_project
sudo systemctl restart family-recipes
curl -s http://127.0.0.1:8080/health
```

Only if the update broke the database too, put the copy back while the app is stopped:

```sh
sudo systemctl stop family-recipes
sudo install -o family-recipes -g family-recipes -m 0600 \
    /var/lib/family-recipes/before-update.db /var/lib/family-recipes/webapp.db
sudo systemctl start family-recipes
```

Afterwards, `sudo git checkout feat/hosting` returns to the branch for the next update.

## Logs

```sh
journalctl -u family-recipes --since today
sudo tail /var/log/nginx/error.log      # requests Nginx refused show here
```
