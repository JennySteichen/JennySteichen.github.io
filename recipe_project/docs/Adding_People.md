# Adding and removing people

For the admins. Nobody sees a recipe until an admin approves them, however they sign in. Approval
happens only on the server, never on the website.

**The server emails the admins when someone new is waiting,** within about 5 minutes of their
first sign-in, and at most once an hour. The email gives their number, not their name. To check
without waiting for it, list who is pending (step 3).

## Adding someone

### 1. Before they sign in

Ask which they want to use. They should keep to one: the app treats a Google sign-in and an email
sign-in as two different people, even with the same address.

| They use | What you do first |
| --- | --- |
| Google | While the Google app is in **Testing**, add their Gmail address: Google Cloud console → **Google Auth Platform → Audience → Test users → Add users**. Once the app is published, nothing. |
| Email and password | Create their account, because people can't sign themselves up: Cognito console → the user pool → **Users → Create user**. Send an email invitation, enter their email, mark it as verified, and let Cognito generate the password. |

### 2. They sign in once

Send them the site's address and this message:

> Open the site and click Sign in. You'll see "Waiting for approval". I'll get an email and let
> you in. When I tell you it's done, click Sign in again.

With an email account, Cognito emails them a temporary password, and they choose their own the
first time.

### 3. You approve them

In the server's terminal (Lightsail → the instance → **Connect using SSH**):

```sh
sudo family-recipes-users pending
```

Each line has a number, a name and an email. **Check that the email is the person you invited.**
A name proves nothing, because people choose their own. Then approve that number:

```sh
sudo family-recipes-users approve 3
```

Don't approve anyone you don't recognize. Leaving them waiting is safe.

### 4. They sign in again

They now see the recipes shared with the family. Approval is permanent. They sign in again every
14 days, with no new approval.

## Removing someone

```sh
sudo family-recipes-users list
sudo family-recipes-users revoke 3
```

They are signed out everywhere at once. Their recipes stay. `approve` lets them back in.

## If something goes wrong

| Problem | What to do |
| --- | --- |
| Google says the app is being tested, or access is blocked | Add their Gmail address to the test users (step 1) |
| No email about someone waiting | Check the pending list. Then, on the server, `sudo journalctl -u family-recipes-notify -n 20` shows why. |
| The pending list is empty | They didn't finish signing in. Ask for a screenshot. |
| Still "Waiting for approval" after you approved them | They need to click Sign in again |
| They are in the list twice | They used both Google and email. Approve only the one they'll keep using. |
| No password reset email | Cognito sends none until the first sign-in is finished. Set a temporary password for them in the Cognito console. |

Making someone an admin, and everything else about the server, is in
[deploy/README.md](../deploy/README.md).
