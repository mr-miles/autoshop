import sqlite3

import pytest

from autoshop import api, db


def make(path):
    c = db.connect(path)
    c.execute("INSERT INTO person(id,name) VALUES (1,'Miles')")
    c.close()


def names(path):
    c = sqlite3.connect(path)
    try:
        return [r[0] for r in c.execute("SELECT name FROM person")]
    finally:
        c.close()


def test_new_database_is_at_current_version(tmp_path):
    p = str(tmp_path / "a.db")
    make(p)
    assert db.schema_version(db.connect(p)) == db.SCHEMA_VERSION
    assert db.migrate(p) is False  # nothing to do


def test_successful_upgrade_keeps_a_copy(tmp_path):
    p = str(tmp_path / "a.db")
    make(p)
    steps = {2: "ALTER TABLE person ADD COLUMN nick TEXT;\nUPDATE person SET nick='M'"}
    assert db.migrate(p, target=2, migrations=steps) is True
    c = db.connect(p)
    assert db.schema_version(c) == 2
    assert c.execute("SELECT nick FROM person").fetchone()[0] == "M"
    assert names(p + ".before-v1") == ["Miles"]


def test_failed_upgrade_restores_earlier_data(tmp_path):  # QUAL-6
    p = str(tmp_path / "a.db")
    make(p)

    def bad(conn):
        conn.execute("DELETE FROM person")
        conn.execute("ALTER TABLE nothing ADD COLUMN x")  # fails after the delete

    with pytest.raises(db.MigrationError):
        db.migrate(p, target=2, migrations={2: bad})
    assert names(p) == ["Miles"]
    assert db.schema_version(db.connect(p)) == 1
    db.connect(p).execute("SELECT 1 FROM shop").fetchone()  # and the database still opens


def test_app_refuses_a_database_from_a_newer_version(tmp_path):
    p = str(tmp_path / "a.db")
    make(p)
    c = db.connect(p)
    c.execute("UPDATE setting SET value='99' WHERE key='schema_version'")
    c.close()
    with pytest.raises(db.MigrationError):
        api.create_app(p, "k" * 40)
    assert names(p) == ["Miles"]
