"""Tests for the user list command (manage_users.py)."""

from astras_recipe_app import manage_users, webapp_db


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


def test_add_creates_users_and_lists_them(tmp_path, monkeypatch, capsys):
    run_command(tmp_path, monkeypatch, "add", "User 1")
    code, users = run_command(tmp_path, monkeypatch, "add", "  User 2 ", "--admin")

    assert code == 0
    assert users == [("User 1", 0), ("User 2", 1)]
    assert "User 2  (admin)" in capsys.readouterr().out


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
