"""Tests for the user admin command (manage_users.py)."""

from astras_recipe_app import manage_users, webapp_db

POOL = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_example"


def run_command(tmp_path, monkeypatch, *args):
    db_path = tmp_path / "app.db"
    monkeypatch.setattr(
        manage_users, "load_config", lambda _path: {"paths": {"webapp_db": str(db_path)}}
    )
    code = manage_users.main(list(args))
    conn = webapp_db.init_db(db_path)
    users = [(u["name"], u["is_admin"]) for u in webapp_db.list_users(conn)]
    conn.close()
    return code, users


def signed_in(tmp_path, subject, email):
    """A user created by a first Cognito sign-in, as the sign-in prototype will create them."""
    conn = webapp_db.init_db(tmp_path / "app.db")
    user = webapp_db.user_for_identity(conn, POOL, subject, email)
    conn.close()
    return user["id"]


def stored(tmp_path, user_id):
    conn = webapp_db.init_db(tmp_path / "app.db")
    user = webapp_db.get_user(conn, user_id)
    conn.close()
    return user


def test_add_creates_users_and_lists_them(tmp_path, monkeypatch, capsys):
    run_command(tmp_path, monkeypatch, "add", "User 1")
    code, users = run_command(tmp_path, monkeypatch, "add", "  User 2 ", "--admin")

    assert code == 0
    assert users == [("User 1", 0), ("User 2", 1)]
    assert "User 2  (approved, admin, no sign-in linked)" in capsys.readouterr().out


def test_adding_a_name_that_exists_changes_nothing(tmp_path, monkeypatch):
    run_command(tmp_path, monkeypatch, "add", "User 1")

    _, users = run_command(tmp_path, monkeypatch, "add", "user 1", "--admin")

    assert users == [("User 1", 0)]


def test_a_blank_name_is_refused(tmp_path, monkeypatch, capsys):
    code, users = run_command(tmp_path, monkeypatch, "add", "   ")

    assert code == 1
    assert users == []
    assert "needs a name" in capsys.readouterr().err


def test_list_shows_the_users(tmp_path, monkeypatch, capsys):
    run_command(tmp_path, monkeypatch, "add", "User 1")
    capsys.readouterr()

    code, _ = run_command(tmp_path, monkeypatch, "list")

    assert code == 0
    assert "User 1" in capsys.readouterr().out


def test_pending_lists_only_people_waiting_for_approval(tmp_path, monkeypatch, capsys):
    run_command(tmp_path, monkeypatch, "add", "User 1")
    signed_in(tmp_path, "sub-2", "user2@example.com")
    capsys.readouterr()

    code, _ = run_command(tmp_path, monkeypatch, "pending")

    out = capsys.readouterr().out
    assert code == 0
    assert "user2  (PENDING, signs in as user2@example.com)" in out
    assert "User 1" not in out


def test_pending_says_so_when_nobody_is_waiting(tmp_path, monkeypatch, capsys):
    code, _ = run_command(tmp_path, monkeypatch, "pending")

    assert code == 0
    assert "Nobody is waiting" in capsys.readouterr().out


def test_approve_and_revoke_change_only_approval(tmp_path, monkeypatch, capsys):
    user_id = signed_in(tmp_path, "sub-1", "user1@example.com")

    code, _ = run_command(tmp_path, monkeypatch, "approve", str(user_id))
    assert code == 0
    assert (stored(tmp_path, user_id)["is_approved"], stored(tmp_path, user_id)["is_admin"]) == (
        1,
        0,
    )
    assert "user1 is approved." in capsys.readouterr().out

    code, _ = run_command(tmp_path, monkeypatch, "revoke", str(user_id))
    assert code == 0
    assert stored(tmp_path, user_id)["is_approved"] == 0


def test_admin_is_granted_and_removed_only_by_command(tmp_path, monkeypatch, capsys):
    user_id = signed_in(tmp_path, "sub-1", "user1@example.com")

    run_command(tmp_path, monkeypatch, "make-admin", str(user_id))
    assert stored(tmp_path, user_id)["is_admin"] == 1
    assert "now an admin" in capsys.readouterr().out

    run_command(tmp_path, monkeypatch, "remove-admin", str(user_id))
    assert stored(tmp_path, user_id)["is_admin"] == 0


def test_an_unknown_user_id_is_refused(tmp_path, monkeypatch, capsys):
    code, _ = run_command(tmp_path, monkeypatch, "approve", "999")

    assert code == 1
    assert "no user 999" in capsys.readouterr().err


def test_link_moves_a_sign_in_onto_an_existing_user(tmp_path, monkeypatch, capsys):
    run_command(tmp_path, monkeypatch, "add", "User 1")
    newcomer = signed_in(tmp_path, "sub-1", "user1@example.com")
    capsys.readouterr()

    code, users = run_command(tmp_path, monkeypatch, "link", str(newcomer), "1")

    assert code == 0
    assert users == [("User 1", 0)]
    assert "User 1  (approved, signs in as user1@example.com)" in capsys.readouterr().out


def test_link_explains_why_it_refuses(tmp_path, monkeypatch, capsys):
    run_command(tmp_path, monkeypatch, "add", "User 1")

    code, _ = run_command(tmp_path, monkeypatch, "link", "1", "1")

    assert code == 1
    assert "same user" in capsys.readouterr().err


def test_prototype_option_uses_the_sign_in_prototypes_database(tmp_path, monkeypatch, capsys):
    recipes_db, prototype_db = tmp_path / "app.db", tmp_path / "signin.db"
    paths = {"webapp_db": str(recipes_db), "signin_db": str(prototype_db)}
    monkeypatch.setattr(manage_users, "load_config", lambda _path: {"paths": paths})
    conn = webapp_db.init_db(prototype_db)
    newcomer = webapp_db.user_for_identity(conn, POOL, "sub-1", "user1@example.com")["id"]
    conn.close()

    code = manage_users.main(["--prototype", "approve", str(newcomer)])

    assert code == 0
    conn = webapp_db.init_db(prototype_db)
    assert webapp_db.list_pending_users(conn) == []
    conn.close()
    conn = webapp_db.init_db(recipes_db)
    assert webapp_db.list_users(conn) == []
    conn.close()


def test_a_missing_database_setting_is_explained_without_a_traceback(monkeypatch, capsys):
    monkeypatch.setattr(manage_users, "load_config", lambda _path: {"paths": {}})

    code = manage_users.main(["--prototype", "pending"])

    assert code == 1
    assert "paths.signin_db is not configured" in capsys.readouterr().err
