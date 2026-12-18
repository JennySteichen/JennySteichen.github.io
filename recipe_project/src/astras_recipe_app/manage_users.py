"""
Manage the app's users: add, list, approve, and grant or remove admin.

This command is the only way to approve someone or make them an admin. Nothing on the web
can do either. On the server, an admin connects with SSH and runs it there.

    python -m astras_recipe_app.manage_users list
    python -m astras_recipe_app.manage_users pending
    python -m astras_recipe_app.manage_users approve 7
    python -m astras_recipe_app.manage_users revoke 7
    python -m astras_recipe_app.manage_users make-admin 7
    python -m astras_recipe_app.manage_users remove-admin 7
    python -m astras_recipe_app.manage_users link 7 2
    python -m astras_recipe_app.manage_users add "User 1" [--admin]

Signing in through Cognito for the first time creates an unapproved user; `pending` lists
them and `approve` lets them in. `link` is for someone who already has recipes here (such as
an imported contributor): after they sign in once, it moves that new sign-in onto their
existing user. `add` makes a user for the stand-in sign-in; importing recipes also adds one
for each contributor named in them.

Add --prototype (before the command) to work on the sign-in prototype's database
(`paths.signin_db`) instead of the recipe app's (`paths.webapp_db`):

    python -m astras_recipe_app.manage_users --prototype pending
"""

import argparse
import sys

from astras_recipe_app import webapp_db
from astras_recipe_app.config_utils import (
    DEFAULT_CONFIG_PATH,
    ConfigError,
    load_config,
    require_path,
)

# Commands that take one user id and turn a setting on or off: (setter, value, done message).
_SWITCHES = {
    "approve": (webapp_db.set_approved, True, "approved"),
    "revoke": (webapp_db.set_approved, False, "no longer approved, and signed out everywhere"),
    "make-admin": (webapp_db.set_admin, True, "now an admin"),
    "remove-admin": (webapp_db.set_admin, False, "no longer an admin"),
}


def describe(user: webapp_db.Row) -> str:
    """One line about a user: id, name, approval, admin and how they sign in."""
    status = ["approved" if user["is_approved"] else "PENDING"]
    if user["is_admin"]:
        status.append("admin")
    status.append(f"signs in as {user['email']}" if user["cognito_sub"] else "no sign-in linked")
    return f"{user['id']:>3}  {user['name']}  ({', '.join(status)})"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--prototype",
        action="store_true",
        help="use the sign-in prototype's database (paths.signin_db)",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list every user")
    commands.add_parser("pending", help="list users who signed in but are not approved")
    for name, (_setter, _value, done) in _SWITCHES.items():
        command = commands.add_parser(name, help=f"the user becomes {done}")
        command.add_argument("user_id", type=int)
    link = commands.add_parser("link", help="move a new sign-in onto an existing user")
    link.add_argument("from_user_id", type=int, help="the user the sign-in created")
    link.add_argument("to_user_id", type=int, help="the existing user")
    add = commands.add_parser("add", help="add a user (nothing changes if the name exists)")
    add.add_argument("name")
    add.add_argument("--admin", action="store_true", help="make the new user an admin")
    return parser


def _run(conn: webapp_db.Connection, args: argparse.Namespace) -> int:
    if args.command == "pending":
        pending = webapp_db.list_pending_users(conn)
        for user in pending:
            print(describe(user))
        if not pending:
            print("Nobody is waiting for approval.")
        return 0
    if args.command in _SWITCHES:
        setter, value, done = _SWITCHES[args.command]
        if not setter(conn, args.user_id, value):
            print(f"There is no user {args.user_id}.", file=sys.stderr)
            return 1
        user = webapp_db.get_user(conn, args.user_id)
        print(f"{user['name'] if user else args.user_id} is {done}.")
        return 0
    if args.command == "link":
        try:
            webapp_db.link_identity(conn, args.from_user_id, args.to_user_id)
        except webapp_db.LinkError as error:
            print(error, file=sys.stderr)
            return 1
        print(f"Linked: user {args.to_user_id} now signs in with that sign-in.")
    if args.command == "add":
        name = args.name.strip()
        if not name:
            print("A user needs a name.", file=sys.stderr)
            return 1
        webapp_db.get_or_create_user(conn, name, args.admin)
        print(f"Added {name} (or they were already a user).")
    for user in webapp_db.list_users(conn):
        print(describe(user))
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run one command (see the module docstring). Returns the exit code."""
    args = _parser().parse_args(argv)
    config = load_config(DEFAULT_CONFIG_PATH)
    try:
        db_path = require_path(config, "signin_db" if args.prototype else "webapp_db")
    except ConfigError as error:
        print(f"{error} in {DEFAULT_CONFIG_PATH.name}.", file=sys.stderr)
        return 1
    conn = webapp_db.init_db(db_path)
    try:
        return _run(conn, args)
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
