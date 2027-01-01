import os
import shutil
from datetime import date

import openpyxl
import pytest

from autoshop import db, importer, suggestions

SAMPLE = os.environ.get("AUTOSHOP_SAMPLE_XLSX", "data/grocery-usuals-and-orders.xlsx")
pytestmark = pytest.mark.skipif(not os.path.exists(SAMPLE), reason="household workbook not present")
TODAY = date(2027, 1, 1)


def count(c, sql):
    return c.execute(sql).fetchone()[0]


def test_import_history_and_rerun():  # HIST-5a, HIST-5b
    c = db.connect()
    r = importer.load(c, SAMPLE, today=TODAY)
    assert r["orders_imported"] == 31 and r["orders_rejected"] == []
    # the one dated after today was never delivered, so it is left out rather than "placed"
    assert [o["date"] for o in r["orders_not_yet_delivered"]] == ["2027-01-04"]
    assert count(c, "SELECT count(*) FROM purchase WHERE state='placed'") == 0
    assert count(c, "SELECT count(*) FROM purchase_line") == 543
    for p in c.execute("SELECT * FROM purchase"):  # HIST-1
        lines = count(
            c, f"SELECT sum(checkout_price_p) FROM purchase_line WHERE purchase_id={p['id']}"
        )
        assert lines + p["delivery_p"] - p["discount_p"] == p["checkout_total_p"]
    again = importer.load(c, SAMPLE, today=TODAY)
    assert again["orders_imported"] == 0 and again["orders_already_there"] == 31
    assert count(c, "SELECT count(*) FROM purchase") == 31


def test_changed_price_is_reported_not_saved(tmp_path):  # HIST-5c
    path = tmp_path / "changed.xlsx"
    shutil.copy(SAMPLE, path)
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb["Riverford orders"]
    ws["E2"] = ws["E2"].value + 1
    order_no = ws["B2"].value
    wb.save(path)
    c = db.connect()
    r = importer.load(c, str(path), today=TODAY)
    assert [o["order_no"] for o in r["orders_rejected"]] == [order_no]
    assert r["orders_imported"] == 30


def test_sainsburys_history_ignored_until_app_in_use():  # PRED-6c
    c = db.connect()
    importer.load(c, SAMPLE, today=TODAY)
    hf = c.execute('SELECT history_from FROM shop WHERE name="Sainsbury\'s"').fetchone()[0]
    assert hf == "2027-01-01"
    eggs = c.execute("SELECT id FROM item WHERE name LIKE '%egg%' AND is_usual=1").fetchall()
    for e in eggs:
        f = suggestions.current_frequency(c, e["id"])
        assert f is None or f["source"] in ("person", "rules")


def test_not_usual_items_are_never_suggested():
    c = db.connect()
    importer.load(c, SAMPLE, today=TODAY)
    suggestions.refresh(c, TODAY)
    bad = count(
        c, "SELECT count(*) FROM suggestion s JOIN item i ON i.id=s.item_id WHERE i.is_usual=0"
    )
    assert bad == 0
