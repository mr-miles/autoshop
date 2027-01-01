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
    steps = {3: "ALTER TABLE person ADD COLUMN nick TEXT;\nUPDATE person SET nick='M'"}
    assert db.migrate(p, target=3, migrations=steps) is True
    c = db.connect(p)
    assert db.schema_version(c) == 3
    assert c.execute("SELECT nick FROM person").fetchone()[0] == "M"
    assert names(p + ".before-v2") == ["Miles"]


def test_failed_upgrade_restores_earlier_data(tmp_path):  # QUAL-6
    p = str(tmp_path / "a.db")
    make(p)

    def bad(conn):
        conn.execute("DELETE FROM person")
        conn.execute("ALTER TABLE nothing ADD COLUMN x")  # fails after the delete

    with pytest.raises(db.MigrationError):
        db.migrate(p, target=3, migrations={3: bad})
    assert names(p) == ["Miles"]
    assert db.schema_version(db.connect(p)) == 2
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


def v1_database(path, order32_state="placed"):
    """A database as version 1 left it: 31 final orders, then order 32 from the import."""
    c = db.connect(path)
    shop = c.execute("SELECT id FROM shop").fetchone()[0]
    c.execute("INSERT INTO item(id,name,base_unit) VALUES (1,'oats','each')")
    c.execute("INSERT INTO product(id,shop_id,name,base_amount) VALUES (1,?, 'Oats', 1)", (shop,))
    for n in range(1, 33):
        state = "final" if n < 32 else order32_state
        day = f"2026-{(n - 1) // 4 + 1:02d}-{(n - 1) % 4 * 7 + 1:02d}" if n < 32 else "2027-01-04"
        c.execute(
            "INSERT INTO purchase(id,shop_id,source,bought_on,state) VALUES (?,?,?,?,?)",
            (n, shop, "import", day, state),
        )
        c.execute(
            "INSERT INTO purchase_line(purchase_id,item_id,product_id,name_as_sold,quantity)"
            " VALUES (?,1,1,'Oats',3)",
            (n,),
        )
    for table, cols in (
        ("purchase_line", ("unit_size", "pack_unit", "units_per_pack")),
        ("session_line", ("needed_amount", "unit_size", "pack_unit", "units_per_pack")),
        ("suggestion", ("needed_amount",)),
    ):
        for col in cols:
            c.execute(f"ALTER TABLE {table} DROP COLUMN {col}")
    c.execute("UPDATE setting SET value='1' WHERE key='schema_version'")
    c.commit()
    c.close()


def test_v2_adds_pack_sizes_and_removes_the_wrongly_placed_order_32(tmp_path):
    p = str(tmp_path / "old.db")
    v1_database(p)
    assert db.migrate(p) is True
    c = db.connect(p)
    # old lines have no pack recorded, which is honest: it was not known
    assert c.execute("SELECT units_per_pack, pack_unit FROM purchase_line").fetchone()[:] == (
        None,
        None,
    )
    assert c.execute("SELECT count(needed_amount) FROM session_line").fetchone()[0] == 0
    assert c.execute("SELECT count(*) FROM purchase").fetchone()[0] == 31
    assert c.execute("SELECT count(*) FROM purchase WHERE id=32").fetchone()[0] == 0
    assert c.execute("SELECT count(*) FROM purchase_line WHERE purchase_id=32").fetchone()[0] == 0
    assert c.execute("SELECT count(*) FROM change_log WHERE kind='deleted'").fetchone()[0] == 1
    assert names(p + ".before-v1") == []  # the copy taken before the change exists
    kept = sqlite3.connect(p + ".before-v1")
    assert kept.execute("SELECT count(*) FROM purchase").fetchone()[0] == 32


def test_v2_leaves_order_32_alone_if_it_is_not_an_unplaced_import(tmp_path):
    p = str(tmp_path / "old.db")
    v1_database(p, order32_state="final")
    db.migrate(p)
    assert db.connect(p).execute("SELECT count(*) FROM purchase").fetchone()[0] == 32
