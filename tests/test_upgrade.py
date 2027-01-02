import sqlite3

import pytest

from autoshop import api, db, receipts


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
    steps = {8: "ALTER TABLE person ADD COLUMN nick TEXT;\nUPDATE person SET nick='M'"}
    assert db.migrate(p, target=8, migrations=steps) is True
    c = db.connect(p)
    assert db.schema_version(c) == 8
    assert c.execute("SELECT nick FROM person").fetchone()[0] == "M"
    assert names(p + ".before-v7") == ["Miles"]


def test_failed_upgrade_restores_earlier_data(tmp_path):  # QUAL-6
    p = str(tmp_path / "a.db")
    make(p)

    def bad(conn):
        conn.execute("DELETE FROM person")
        conn.execute("ALTER TABLE nothing ADD COLUMN x")  # fails after the delete

    with pytest.raises(db.MigrationError):
        db.migrate(p, target=8, migrations={8: bad})
    assert names(p) == ["Miles"]
    assert db.schema_version(db.connect(p)) == 7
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


def v2_database(path, source="receipt", state="final"):
    """Version 2 as it stands on the Green: order 32 saved through record_purchase."""
    c = db.connect(path)
    shop = c.execute("SELECT id FROM shop").fetchone()[0]
    c.execute("INSERT INTO item(id,name,base_unit) VALUES (1,'eggs','each')")
    c.execute("INSERT INTO product(id,shop_id,name) VALUES (1,?, 'Eggs 12')", (shop,))
    for n in range(1, 34):
        st, src = (state, source) if n == 32 else ("final", "import")
        c.execute(
            "INSERT INTO purchase(id,shop_id,source,shop_order_no,bought_on,state)"
            " VALUES (?,?,?,?,?,?)",
            (n, shop, src, f"N{n}", f"2026-{(n - 1) // 4 + 1:02d}-{(n - 1) % 4 * 7 + 1:02d}", st),
        )
        c.execute(
            "INSERT INTO purchase_line(purchase_id,item_id,product_id,name_as_sold,quantity,"
            "base_amount) VALUES (?,1,1,'Eggs 12',1,?)",
            (n, 1 if n == 32 else 12),  # order 32 saved 12 eggs as 1
        )
    c.execute("UPDATE setting SET value='2' WHERE key='schema_version'")
    c.commit()
    c.close()


def test_v3_removes_the_wrongly_saved_order_32_only(tmp_path):
    p = str(tmp_path / "v2.db")
    v2_database(p)
    assert db.migrate(p) is True
    c = db.connect(p)
    ids = [r[0] for r in c.execute("SELECT id FROM purchase ORDER BY id")]
    assert 32 not in ids and len(ids) == 32 and 33 in ids
    assert c.execute("SELECT count(*) FROM purchase_line WHERE purchase_id=32").fetchone()[0] == 0
    note = c.execute("SELECT before_json FROM change_log WHERE kind='deleted'").fetchone()[0]
    assert "N32" in note
    kept = sqlite3.connect(p + ".before-v2")  # the copy still has it
    assert kept.execute("SELECT count(*) FROM purchase WHERE id=32").fetchone()[0] == 1
    assert db.migrate(p) is False  # runs once


def test_v3_leaves_a_different_order_32_alone(tmp_path):
    p = str(tmp_path / "v2.db")
    v2_database(p, source="order", state="placed")
    db.migrate(p, target=3)
    assert db.connect(p).execute("SELECT count(*) FROM purchase WHERE id=32").fetchone()[0] == 1


def v3_database(path, source="receipt", state="final"):
    c = db.connect(path)
    shop = c.execute("SELECT id FROM shop").fetchone()[0]
    c.execute("INSERT INTO item(id,name,base_unit) VALUES (1,'eggs','each')")
    c.execute("INSERT INTO product(id,shop_id,name) VALUES (1,?, 'Eggs 12')", (shop,))
    for n in (31, 32):
        st, src = (state, source) if n == 32 else ("final", "import")
        c.execute(
            "INSERT INTO purchase(id,shop_id,source,shop_order_no,bought_on,state,delivery_p,"
            "checkout_total_p,final_total_p) VALUES (?,?,?,?,?,?,0,300,300)",
            (n, shop, src, f"N{n}", "2027-01-0" + str(n - 29), st),
        )
        c.execute(
            "INSERT INTO purchase_line(purchase_id,item_id,product_id,name_as_sold,quantity,"
            "base_amount,unit_size,pack_unit,units_per_pack,checkout_price_p,final_price_p)"
            " VALUES (?,1,1,'Eggs 12',1,12,1,'each',12,300,300)",
            (n,),
        )
    c.execute("UPDATE setting SET value='3' WHERE key='schema_version'")
    c.commit()
    c.close()


def test_v4_sets_order_32_back_to_placed_so_it_can_be_finalised_or_reopened(tmp_path):
    from datetime import date

    from autoshop import purchases

    p = str(tmp_path / "v3.db")
    v3_database(p)
    assert db.migrate(p, target=4) is True
    c = db.connect(p)
    row = c.execute("SELECT * FROM purchase WHERE id=32").fetchone()
    assert (row["state"], row["source"], row["final_total_p"]) == ("placed", "order", None)
    line = c.execute("SELECT * FROM purchase_line WHERE purchase_id=32").fetchone()
    assert (line["base_amount"], line["units_per_pack"], line["final_price_p"]) == (12, 12, None)
    assert c.execute("SELECT state FROM purchase WHERE id=31").fetchone()[0] == "final"
    # an item that did not arrive can now be recorded
    done = purchases.finalise(
        c,
        32,
        total_p=0,
        receipt_id=receipts.upload(
            c, str(tmp_path / "r"), b"\xff\xd8\xffx", "image/jpeg", today=date(2027, 1, 5)
        )["id"],
        lines=[{"line_id": line["id"], "result": "missing"}],
        today=date(2027, 1, 5),
    )
    assert done["state"] == "final" and done["lines"][0]["result"] == "missing"


def test_v4_reopen_works_on_the_restored_order(tmp_path):
    from autoshop import sessions

    p = str(tmp_path / "v3.db")
    v3_database(p)
    db.migrate(p, target=4)
    c = db.connect(p)
    assert sessions.reopen(c, 32)["amends_purchase_id"] == 32


def test_v4_leaves_other_orders_alone(tmp_path):
    p = str(tmp_path / "v3.db")
    v3_database(p, source="order", state="placed")
    db.migrate(p, target=4)
    c = db.connect(p)
    assert c.execute("SELECT final_total_p FROM purchase WHERE id=32").fetchone()[0] == 300


def test_v5_deletes_order_32_whether_final_or_already_placed(tmp_path):
    for n, (source, state) in enumerate((("receipt", "final"), ("order", "placed"))):
        p = str(tmp_path / f"v4-{n}.db")
        v3_database(p, source=source, state=state)
        db.connect(p).execute(
            "UPDATE setting SET value='4' WHERE key='schema_version'"
        ).connection.commit()
        assert db.migrate(p) is True
        c = db.connect(p)
        assert c.execute("SELECT count(*) FROM purchase WHERE id=32").fetchone()[0] == 0
        assert (
            c.execute("SELECT count(*) FROM purchase_line WHERE purchase_id=32").fetchone()[0] == 0
        )
        assert c.execute("SELECT count(*) FROM purchase WHERE id=31").fetchone()[0] == 1
        assert (
            sqlite3.connect(p + ".before-v4")
            .execute("SELECT count(*) FROM purchase WHERE id=32")
            .fetchone()[0]
            == 1
        )


def test_v5_keeps_an_order_32_made_through_a_session(tmp_path):
    p = str(tmp_path / "v4.db")
    v3_database(p, source="order", state="placed")
    c = db.connect(p)
    shop = c.execute("SELECT shop_id FROM purchase WHERE id=32").fetchone()[0]
    c.execute(
        "INSERT INTO order_session(id,shop_id,state,started_at,draft_json)"
        " VALUES (1,?,'submitted','2027-01-01','{}')",
        (shop,),
    )
    c.execute("UPDATE purchase SET session_id=1 WHERE id=32")
    c.execute("UPDATE setting SET value='4' WHERE key='schema_version'")
    c.commit()
    c.close()
    db.migrate(p)
    assert db.connect(p).execute("SELECT count(*) FROM purchase WHERE id=32").fetchone()[0] == 1


def test_v6_reopens_a_session_left_approved(tmp_path):
    p = str(tmp_path / "v5.db")
    c = db.connect(p)
    shop = c.execute("SELECT id FROM shop").fetchone()[0]
    c.execute(
        "INSERT INTO order_session(id,shop_id,state,started_at,draft_json,approved_at,"
        "approved_total_p) VALUES (1,?,'approved','2027-01-01','{}','2027-01-01',500)",
        (shop,),
    )
    c.execute("UPDATE setting SET value='5' WHERE key='schema_version'")
    c.commit()
    c.close()
    assert db.migrate(p) is True
    row = db.connect(p).execute("SELECT state, approved_total_p FROM order_session").fetchone()
    assert (row[0], row[1]) == ("open", None)
