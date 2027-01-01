import sys
import unittest
from datetime import date
from unittest import mock

sys.path.insert(0, "addon")
from autoshop import db, sessions, suggestions  # noqa: E402

TODAY = date(2027, 1, 1)


def world():
    c = db.connect()
    shop = c.execute('SELECT id FROM shop WHERE name="Sainsbury\'s"').fetchone()[0]
    c.execute("INSERT INTO person(id,name) VALUES (1,'Miles')")
    # oats: bought every 7 days in packs of 1, last on 25 Dec -> due 1 Jan
    c.execute(
        "INSERT INTO item(id,name,base_unit,preferred_shop_id) VALUES (1,'oats','each',?)", (shop,)
    )
    c.execute(
        "INSERT INTO item(id,name,base_unit,preferred_shop_id) VALUES (2,'rice','each',?)", (shop,)
    )
    for pid, iid, name in ((10, 1, "Oats 1kg"), (11, 2, "Rice 1kg")):
        c.execute(
            "INSERT INTO product(id,shop_id,name,base_amount) VALUES (?,?,?,1)", (pid, shop, name)
        )
        c.execute("INSERT INTO item_product VALUES (?,?,?,1)", (iid, shop, pid))
    for d in ("2026-12-11", "2026-12-18", "2026-12-25"):
        c.execute(
            "INSERT INTO purchase(shop_id,source,bought_on,state) VALUES (?, 'import', ?, 'final')",
            (shop, d),
        )
        pur = c.execute("SELECT max(id) FROM purchase").fetchone()[0]
        for iid, pid, n in ((1, 10, "Oats 1kg"), (2, 11, "Rice 1kg")):
            c.execute(
                "INSERT INTO purchase_line(purchase_id,item_id,product_id,name_as_sold,quantity,"
                "base_amount,unit_size,pack_unit,units_per_pack,checkout_price_p)"
                " VALUES (?,?,?,?,1,1,1,'each',1,200)",
                (pur, iid, pid, n),
            )
    for iid in (1, 2):
        suggestions.recalculate_frequency(c, iid, date(2026, 12, 26))
    return c, shop


class Order(unittest.TestCase):
    def test_suggests_due_items_with_reason(self):
        c, shop = world()
        s = sessions.start(c, shop, TODAY)
        self.assertEqual(len(s["lines"]), 2)
        self.assertIn("Usually every 7 days", s["lines"][0]["reason"])

    def test_second_session_refused(self):
        c, shop = world()
        s = sessions.start(c, shop, TODAY)
        with self.assertRaises(db.ApiError) as e:
            sessions.start(c, shop, TODAY)
        self.assertEqual(e.exception.code, "session_already_open")
        self.assertEqual(e.exception.details["session_id"], s["id"])

    def test_submit_needs_approval_and_matching_total(self):
        c, shop = world()
        s = sessions.start(c, shop, TODAY)
        for ln in s["lines"]:
            sessions.set_line(c, s["id"], ln["id"], price_p=300, state="in_basket")
        kw = dict(shop_order_no="A1", bought_on="2027-01-04", total_p=600, today=TODAY)
        with self.assertRaises(db.ApiError) as e:
            sessions.submit(c, s["id"], **kw)
        self.assertEqual(e.exception.code, "not_approved")
        sessions.approve(c, s["id"], 1, 600)
        sessions.set_line(
            c, s["id"], s["lines"][0]["id"], quantity=2, price_p=400
        )  # cancels approval
        with self.assertRaises(db.ApiError) as e:
            sessions.submit(c, s["id"], **kw)
        self.assertEqual(e.exception.code, "not_approved")
        sessions.approve(c, s["id"], 1, 700)
        with self.assertRaises(db.ApiError) as e:
            sessions.submit(c, s["id"], **kw)
        self.assertEqual(e.exception.code, "total_mismatch")

    def test_submit_removed_item_is_paused_then_returns(self):
        c, shop = world()
        s = sessions.start(c, shop, TODAY)
        rice = next(ln for ln in s["lines"] if ln["item_id"] == 2)
        oats = next(ln for ln in s["lines"] if ln["item_id"] == 1)
        sessions.set_line(c, s["id"], rice["id"], state="dropped")
        sessions.set_line(c, s["id"], oats["id"], price_p=300)
        sessions.approve(c, s["id"], 1, 300)
        r = sessions.submit(
            c,
            s["id"],
            shop_order_no="A1",
            bought_on="2027-01-04",
            total_p=300,
            today=TODAY,
            idempotency_key="k1",
        )
        self.assertEqual(r["paused"], [2])
        self.assertEqual(
            c.execute("SELECT outcome FROM suggestion WHERE item_id=2").fetchone()[0], "removed"
        )
        self.assertEqual(
            c.execute("SELECT count(*) FROM pause WHERE ended_at IS NULL").fetchone()[0], 1
        )
        # ORD-11: same key, same reply, one purchase
        self.assertEqual(
            sessions.submit(
                c,
                s["id"],
                shop_order_no="A1",
                bought_on="2027-01-04",
                total_p=300,
                today=TODAY,
                idempotency_key="k1",
            ),
            r,
        )
        self.assertEqual(
            c.execute("SELECT count(*) FROM purchase WHERE source='order'").fetchone()[0], 1
        )
        # next session start ends the pause, and rice is suggested again (ORD-8c)
        s2 = sessions.start(c, shop, date(2027, 1, 11))
        self.assertIn(2, [ln["item_id"] for ln in s2["lines"]])

    def test_failure_halfway_changes_nothing(self):  # ORD-8b
        c, shop = world()
        s = sessions.start(c, shop, TODAY)
        sessions.set_line(c, s["id"], s["lines"][0]["id"], price_p=300)
        sessions.approve(c, s["id"], 1, 300)
        with mock.patch.object(suggestions, "refresh", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                sessions.submit(
                    c, s["id"], shop_order_no="A1", bought_on="2027-01-04", total_p=300, today=TODAY
                )
        self.assertEqual(
            c.execute("SELECT count(*) FROM purchase WHERE source='order'").fetchone()[0], 0
        )
        self.assertEqual(c.execute("SELECT state FROM order_session").fetchone()[0], "approved")
        self.assertEqual(
            c.execute("SELECT count(*) FROM suggestion WHERE outcome='pending'").fetchone()[0], 2
        )

    def test_unavailable_stays_and_abandon_keeps_list(self):  # ORD-9, ORD-10
        c, shop = world()
        s = sessions.start(c, shop, TODAY)
        sessions.abandon(c, s["id"])
        self.assertEqual(
            c.execute("SELECT count(*) FROM suggestion WHERE outcome='pending'").fetchone()[0], 2
        )
        s = sessions.start(c, shop, TODAY)
        sessions.set_line(c, s["id"], s["lines"][0]["id"], state="unavailable")
        sessions.set_line(c, s["id"], s["lines"][1]["id"], price_p=300)
        sessions.approve(c, s["id"], 1, 300)
        unavailable = s["lines"][0]["suggestion_id"]
        sessions.submit(
            c, s["id"], shop_order_no="A2", bought_on="2027-01-04", total_p=300, today=TODAY
        )
        self.assertEqual(
            c.execute("SELECT outcome FROM suggestion WHERE id=?", (unavailable,)).fetchone()[0],
            "pending",
        )

    def test_draft_unchanged(self):  # ORD-2
        c, shop = world()
        s = sessions.start(c, shop, TODAY)
        sessions.set_line(c, s["id"], s["lines"][0]["id"], quantity=5)
        self.assertEqual(sessions.draft(c, s["id"])["suggestions"][0]["quantity"], 1)


if __name__ == "__main__":
    unittest.main()


class Reopen(unittest.TestCase):  # ORD-12
    def placed(self):
        c, shop = world()
        s = sessions.start(c, shop, TODAY)
        for ln in s["lines"]:
            sessions.set_line(c, s["id"], ln["id"], price_p=300)
        sessions.approve(c, s["id"], 1, 600)
        r = sessions.submit(
            c, s["id"], shop_order_no="A1", bought_on="2027-01-04", total_p=600, today=TODAY
        )
        return c, shop, r["purchase_id"]

    def test_reopen_change_and_submit_updates_same_order(self):
        c, shop, pid = self.placed()
        s = sessions.reopen(c, pid)
        self.assertEqual(s["amends_purchase_id"], pid)
        self.assertEqual(len(s["lines"]), 2)
        self.assertEqual(s["basket_total_p"], 600)
        sessions.add_line(c, s["id"], 10, quantity=1, price_p=250)
        sessions.set_line(c, s["id"], s["lines"][1]["id"], state="dropped")
        s = sessions.view(c, s["id"])
        sessions.approve(c, s["id"], 1, 550)
        r = sessions.submit(
            c,
            s["id"],
            shop_order_no="A1",
            bought_on="2027-01-05",
            total_p=550,
            today=TODAY,
            idempotency_key="k",
        )
        self.assertEqual(r["purchase_id"], pid)
        n = c.execute("SELECT count(*) FROM purchase WHERE source='order'").fetchone()[0]
        self.assertEqual(n, 1)
        p = c.execute("SELECT * FROM purchase WHERE id=?", (pid,)).fetchone()
        self.assertEqual(
            (p["bought_on"], p["checkout_total_p"], p["version"]), ("2027-01-05", 550, 2)
        )
        self.assertEqual(
            c.execute("SELECT count(*) FROM purchase_line WHERE purchase_id=?", (pid,)).fetchone()[
                0
            ],
            2,
        )
        self.assertEqual(
            sessions.submit(  # repeat is safe
                c,
                s["id"],
                shop_order_no="A1",
                bought_on="2027-01-05",
                total_p=550,
                today=TODAY,
                idempotency_key="k",
            )["purchase_id"],
            pid,
        )

    def test_abandoned_amendment_leaves_order_alone(self):
        c, shop, pid = self.placed()
        s = sessions.reopen(c, pid)
        sessions.set_line(c, s["id"], s["lines"][0]["id"], quantity=5)
        sessions.abandon(c, s["id"])
        q = c.execute("SELECT quantity FROM purchase_line WHERE purchase_id=?", (pid,)).fetchall()
        self.assertEqual([r[0] for r in q], [1, 1])

    def test_refused_when_session_open_or_order_final(self):
        c, shop, pid = self.placed()
        s = sessions.reopen(c, pid)
        with self.assertRaises(db.ApiError) as e:
            sessions.reopen(c, pid)
        self.assertEqual(e.exception.code, "session_already_open")
        sessions.abandon(c, s["id"])
        c.execute("UPDATE purchase SET state='final' WHERE id=?", (pid,))
        with self.assertRaises(db.ApiError) as e:
            sessions.reopen(c, pid)
        self.assertEqual(e.exception.code, "order_not_editable")


class BatchEdit(unittest.TestCase):
    def test_many_changes_one_version_and_all_or_nothing(self):
        c, shop = world()
        s = sessions.start(c, shop, TODAY)
        a, b = s["lines"]
        sessions.approve(c, s["id"], 1, 0)
        v = sessions.view(c, s["id"])["version"]
        out = sessions.edit_lines(
            c,
            s["id"],
            edits=[
                {"line_id": a["id"], "price_p": 300, "state": "in_basket"},
                {"line_id": b["id"], "price_p": 250, "quantity": 2},
            ],
            adds=[{"product_id": 10, "quantity": 1, "price_p": 100}],
            asked=True,
        )
        self.assertEqual(out["basket_total_p"], 300 + 250 + 100)
        self.assertEqual(len(out["lines"]), 3)
        self.assertEqual(out["state"], "open")
        self.assertEqual(out["questions_asked"], 1)
        before = sessions.view(c, s["id"])
        with self.assertRaises(db.ApiError):  # second edit is bad: the first must not stick
            sessions.edit_lines(
                c,
                s["id"],
                edits=[{"line_id": a["id"], "price_p": 999}, {"line_id": 99999, "price_p": 1}],
            )
        self.assertEqual(sessions.view(c, s["id"]), before)
        with self.assertRaises(db.ApiError) as e:
            sessions.edit_lines(c, s["id"], edits=[{"line_id": a["id"], "price_p": 1}], version=v)
        self.assertEqual(e.exception.code, "changed_by_someone_else")


class WrongAmounts(unittest.TestCase):
    """12 eggs must not be saved as 1 egg, or 1 kg as 1 g, without someone saying so."""

    def test_pack_of_one_against_a_need_of_twelve_is_refused(self):
        c, shop = world()
        c.execute("UPDATE product SET base_amount=1")  # the old imported size: the trap
        s = sessions.start(c, shop, TODAY)
        ln = s["lines"][0]
        c.execute("UPDATE session_line SET needed_amount=12")
        c.execute("UPDATE session_line SET unit_size=NULL, pack_unit=NULL, units_per_pack=NULL")
        with self.assertRaises(db.ApiError) as e:  # no pack stated: the product's size is ignored
            sessions.approve(c, s["id"], 1, 0)
        self.assertEqual(e.exception.code, "pack_missing")
        sessions.edit_lines(
            c,
            s["id"],
            edits=[
                {"line_id": x["id"], "quantity": 1, "unit_size": 1, "pack_unit": "each"}
                for x in s["lines"]
            ],
        )
        with self.assertRaises(db.ApiError) as e:  # 1 against 12
            sessions.approve(c, s["id"], 1, 0)
        self.assertEqual(e.exception.code, "amount_check")
        self.assertEqual(e.exception.details["lines"][0]["needed_amount"], 12)
        sessions.edit_lines(  # two 6-packs is what was meant
            c,
            s["id"],
            edits=[
                {
                    "line_id": x["id"],
                    "quantity": 2,
                    "unit_size": 1,
                    "pack_unit": "each",
                    "units_per_pack": 6,
                }
                for x in s["lines"]
            ],
        )
        self.assertEqual(sessions.approve(c, s["id"], 1, 0)["state"], "approved")
        self.assertEqual(ln["id"], s["lines"][0]["id"])

    def test_repairing_a_submitted_order_by_reopening(self):
        c, shop = world()
        s = sessions.start(c, shop, TODAY)
        sessions.approve(c, s["id"], 1, 0)
        pid = sessions.submit(
            c, s["id"], shop_order_no="Q", bought_on="2027-01-04", total_p=0, today=TODAY
        )["purchase_id"]
        c.execute("UPDATE purchase_line SET base_amount=1, unit_size=NULL, pack_unit=NULL")
        r = sessions.reopen(c, pid)
        for x in r["lines"]:  # the wrong size is blank, so it cannot be approved until fixed
            sessions.set_line(c, r["id"], x["id"], unit_size=6, pack_unit="each", quantity=2)
        sessions.approve(c, r["id"], 1, 0)
        sessions.submit(
            c, r["id"], shop_order_no="Q", bought_on="2027-01-04", total_p=0, today=TODAY
        )
        amounts = {x["base_amount"] for x in purchases_lines(c, pid)}
        self.assertEqual(amounts, {12})


def purchases_lines(c, pid):
    return c.execute("SELECT * FROM purchase_line WHERE purchase_id=?", (pid,)).fetchall()


class LeftOut(unittest.TestCase):
    def test_removed_items_stop_being_overdue_until_the_next_order_starts(self):
        from autoshop import catalog, purchases

        c, shop = world()
        suggestions.refresh(c, TODAY)  # oats and rice both due and suggested
        self.assertEqual(
            c.execute("SELECT count(*) FROM suggestion WHERE outcome='pending'").fetchone()[0], 2
        )
        # the order is recorded without a session, and rice is left out on purpose
        purchases.record(
            c,
            shop_id=shop,
            bought_on="2027-01-04",
            total_p=300,
            shop_order_no="L1",
            lines=[
                {
                    "name_as_sold": "Oats 1kg",
                    "item_id": 1,
                    "product_id": 10,
                    "quantity": 1,
                    "price_p": 300,
                    "unit_size": 1,
                    "pack_unit": "each",
                }
            ],
            source="order",
            today=TODAY,
        )
        later = date(2027, 1, 3)  # rice was due on 1 Jan
        rice = catalog.get_item(c, 2, later)
        self.assertTrue(rice["overdue"] and rice["paused"] is None)
        out = suggestions.remove(c, [2, 2], TODAY)  # repeats are ignored
        self.assertEqual(out["removed"], [2])
        rice = catalog.get_item(c, 2, later)
        self.assertFalse(rice["overdue"])
        self.assertEqual(rice["paused"]["ends"], "next_start")
        self.assertEqual(
            c.execute("SELECT outcome FROM suggestion WHERE item_id=2").fetchone()[0], "removed"
        )
        suggestions.refresh(c, TODAY)  # not suggested again meanwhile
        self.assertEqual(
            c.execute(
                "SELECT count(*) FROM suggestion WHERE item_id=2 AND outcome='pending'"
            ).fetchone()[0],
            0,
        )
        s = sessions.start(c, shop, TODAY)  # the shop's next order starts: checked again
        self.assertIn(2, [ln["item_id"] for ln in s["lines"]])
        with self.assertRaises(db.ApiError):
            suggestions.remove(c, [999], TODAY)
