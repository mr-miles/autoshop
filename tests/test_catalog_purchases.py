from datetime import date

import pytest

from autoshop import catalog, db, purchases, receipts, sessions, suggestions

TODAY = date(2027, 1, 1)


@pytest.fixture
def c():
    conn = db.connect()
    conn.execute("INSERT INTO person(id,name) VALUES (1,'Miles')")
    return conn


JPEG = b"\xff\xd8\xff" + b"x" * 40


def waiting_receipt(c, tmp_path, n=0, **details):
    return receipts.upload(
        c, str(tmp_path), JPEG + bytes([n]), "image/jpeg", today=TODAY, **details
    )["id"]


def shop_id(c, name="Sainsbury's"):
    return c.execute("SELECT id FROM shop WHERE name=?", (name,)).fetchone()[0]


def test_only_one_default_per_shop(c):  # PROD-2
    s = shop_id(c)
    i = catalog.create_item(c, "sausages", "each")
    a = catalog.add_product(c, s, "Sausages A")["id"]
    b = catalog.add_product(c, s, "Sausages B")["id"]
    catalog.link_product(c, i, a, True)
    catalog.link_product(c, i, b, True)
    prods = catalog.item_products(c, i, s)
    assert [p["id"] for p in prods] == [b, a]
    assert [p["is_default"] for p in prods] == [1, 0]


def test_product_recognition(c):  # PROD-8
    s = shop_id(c, "BuyWholeFoodsOnline")
    p = catalog.add_product(c, s, "Oats", shop_code="X1")
    renamed = catalog.add_product(c, s, "Porridge oats", shop_code="X1")
    assert renamed["id"] == p["id"] and renamed["name"] == "Porridge oats"  # 8a
    by_name = catalog.add_product(c, shop_id(c), "Rice")
    coded = catalog.add_product(c, shop_id(c), "Rice", shop_code="R9")
    assert coded["id"] == by_name["id"] and coded["shop_code"] == "R9"  # 8b
    one = catalog.add_product(c, s, "Organic Thompson Raisins", shop_code="A")
    two = catalog.add_product(c, s, "Organic Thompson Raisins", shop_code="B")
    assert one["id"] != two["id"]  # 8c


def test_frequency_change_needs_reason(c):  # PRED-8b
    i = catalog.create_item(c, "rice", "each")
    with pytest.raises(db.ApiError) as e:
        catalog.set_item_frequency(c, i, 7, 1, None, TODAY)
    assert e.value.code == "reason_required"
    catalog.set_item_frequency(c, i, 7, 1, "weekly", TODAY)
    assert suggestions.current_frequency(c, i)["source"] == "claude"


def test_pack_amounts_recorded_in_base_units(c):  # PROD-5
    s = shop_id(c)
    i = catalog.create_item(c, "raisins", "g", preferred_shop_id=s, is_usual=False)
    p = catalog.add_product(c, s, "Raisins 1.25kg", base_amount=1250)["id"]
    catalog.link_product(c, i, p, True)
    sess = sessions.start(c, s, TODAY)
    ln = sessions.add_line(
        c, sess["id"], p, quantity=7, price_p=5000, unit_size=1.25, pack_unit="kg"
    )["lines"][0]
    r = sessions.submit(
        c, sess["id"], shop_order_no="R1", bought_on="2027-01-02", total_p=5000, today=TODAY
    )
    assert ln["id"]
    assert purchases.get(c, r["purchase_id"])["lines"][0]["base_amount"] == 8750


def _placed_order(c):
    s = shop_id(c)
    i = catalog.create_item(c, "sausages", "each", preferred_shop_id=s, is_usual=False)
    p1 = catalog.add_product(c, s, "Sausages A")["id"]
    p2 = catalog.add_product(c, s, "Beans")["id"]
    sess = sessions.start(c, s, TODAY)
    pack = dict(unit_size=1, pack_unit="each")
    sessions.add_line(c, sess["id"], p1, 1, 400, item_id=i, **pack)
    sessions.add_line(c, sess["id"], p2, 1, 150, **pack)
    r = sessions.submit(
        c, sess["id"], shop_order_no="Z", bought_on="2027-01-02", total_p=550, today=TODAY
    )
    return r["purchase_id"], i


def test_finalise_substitution_and_missing(c, tmp_path):  # HIST-2, HIST-3, HIST-4
    pid, item = _placed_order(c)
    assert purchases.list_purchases(c, state="placed")["purchases"][0]["id"] == pid
    p = purchases.get(c, pid)
    sausages, beans = p["lines"]
    out = purchases.finalise(
        c,
        pid,
        total_p=325,
        receipt_id=waiting_receipt(c, tmp_path),
        lines=[
            {
                "line_id": sausages["id"],
                "result": "substituted",
                "replacement": {
                    "name_as_sold": "Cumberland x8",
                    "quantity": 1,
                    "final_price_p": 325,
                },
            },
            {"line_id": beans["id"], "result": "missing"},
        ],
        today=TODAY,
    )
    results = {ln["name_as_sold"]: ln["result"] for ln in out["lines"]}
    assert results == {"Sausages A": "substituted", "Beans": "missing", "Cumberland x8": "added"}
    assert out["state"] == "final" and out["final_total_p"] == 325
    assert out["lines"][0]["checkout_price_p"] == 400 and out["lines"][0]["final_price_p"] == 0
    assert purchases.list_purchases(c, state="placed")["purchases"] == []


def test_finalise_total_must_match(c, tmp_path):
    pid, _ = _placed_order(c)
    with pytest.raises(db.ApiError) as e:
        purchases.finalise(c, pid, total_p=1, receipt_id=waiting_receipt(c, tmp_path), today=TODAY)
    assert e.value.code == "total_mismatch"


def test_receipt_total_mismatch_and_accept(c):  # RCPT-3
    s = shop_id(c, "In person")
    lines = [{"name_as_sold": "MILK", "price_p": 185}, {"name_as_sold": "BREAD", "price_p": 250}]
    with pytest.raises(db.ApiError) as e:
        purchases.record(
            c, shop_id=s, bought_on="2026-12-31", lines=lines, total_p=535, today=TODAY
        )
    assert e.value.details["difference_p"] == 100
    assert c.execute("SELECT count(*) FROM purchase").fetchone()[0] == 0
    p = purchases.record(
        c,
        shop_id=s,
        bought_on="2026-12-31",
        lines=lines,
        total_p=535,
        accept_difference=True,
        today=TODAY,
    )
    assert p["final_total_p"] == 535


def test_in_person_purchase_closes_suggestion(c):  # RCPT-5
    s = shop_id(c)
    i = catalog.create_item(c, "milk", "each", preferred_shop_id=s)
    p = catalog.add_product(c, s, "Milk 2L")["id"]
    catalog.link_product(c, i, p, True)
    suggestions.set_frequency(c, i, 7, 1, "low", "person", None, date(2026, 12, 1))
    suggestions.refresh(c, TODAY)
    assert c.execute("SELECT count(*) FROM suggestion WHERE outcome='pending'").fetchone()[0] == 1
    purchases.record(
        c,
        shop_id=shop_id(c, "In person"),
        bought_on="2026-12-31",
        total_p=185,
        lines=[{"name_as_sold": "MILK", "item_id": i, "price_p": 185}],
        today=TODAY,
    )
    assert c.execute("SELECT outcome FROM suggestion").fetchone()[0] == "bought_elsewhere"
