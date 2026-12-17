"""
Add and list the app's users, for the stand-in sign-in.

    python -m astras_recipe_app.manage_users add "User 1"
    python -m astras_recipe_app.manage_users add "User 2" --admin
    python -m astras_recipe_app.manage_users list

Importing recipes adds a user for each contributor named in them, so the owner of an
imported collection exists already. When Cognito replaces the stand-in sign-in, the
approved-user list takes over this job.
"""

import argparse
import sys

from astras_recipe_app import webapp_db
from astras_recipe_app.config_utils import DEFAULT_CONFIG_PATH, load_config, require_path


def main(argv: list[str] | None = None) -> int:
    """Command line: `add NAME [--admin]` or `list`. Returns the exit code."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="add a user (nothing changes if the name exists)")
    add.add_argument("name")
    add.add_argument("--admin", action="store_true", help="make the new user an admin")
    commands.add_parser("list", help="list the users")
    args = parser.parse_args(argv)

    config = load_config(DEFAULT_CONFIG_PATH)
    conn = webapp_db.init_db(require_path(config, "webapp_db"))
    try:
        if args.command == "add":
            name = args.name.strip()
            if not name:
                print("A user needs a name.", file=sys.stderr)
                return 1
            webapp_db.get_or_create_user(conn, name, args.admin)
            print(f"Added {name} (or they were already a user).")
        for user in webapp_db.list_users(conn):
            print(f"{user['id']:>3}  {user['name']}{'  (admin)' if user['is_admin'] else ''}")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
