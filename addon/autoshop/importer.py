"""Import the household's spreadsheet (HIST-5). Safe to run twice."""

import re
import sys
from datetime import date

import openpyxl

from . import catalog, db, suggestions

START_DAYS = {"Weekly": 7, "Fortnightly": 14, "Monthly": 30, "Every few months": 90}
SHOP_SHEETS = {  # sheet -> (shop, date col, order col, product col, qty col, price col, item col, code col)
    "Sainsbury's orders": ("Sainsbury's", 0, 1, 2, 3, 4, 6, None),
    "Riverford orders": ("Riverford", 0, 1, 2, 3, 4, 5, None),
    "BWFO orders": ("BuyWholeFoodsOnline", 0, 1, 2, 3, 4, 6, 5),
}
UNIT_FACTOR = {
    "g": ("g", 1),
    "kg": ("g", 1000),
    "ml": ("ml", 1),
    "litre": ("ml", 1000),
    "each": ("each", 1),
}


def pence(x):
    return round(float(x) * 100)


def iso(x):
    return x.date().isoformat() if hasattr(x, "date") else str(x)[:10]


def parse_packs(v, notes, name):
    """'Usual amount' is in packs. '2 x 2L' means 2 packs. Anything unclear is 1 pack."""
    if isinstance(v, int | float):
        return float(v)
    if v is None:
        return 1.0
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*x\b", str(v)) or re.match(
        r"\s*(\d+(?:\.\d+)?)\s*packs?\b", str(v)
    )
    if m:
        return float(m.group(1))
    notes.append(f"{name}: usual amount {v!r} read as 1 pack")
    return 1.0


def rows(wb, name):
    it = wb[name].iter_rows(values_only=True)
    next(it)
    return [r for r in it if any(c is not None for c in r)]


def load(conn, path, today=None, app_start=None):
    today = today or date.today()
    app_start = app_start or today
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    report = {
        "orders_imported": 0,
        "orders_already_there": 0,
        "orders_rejected": [],
        "orders_not_yet_delivered": [],
        "lines": 0,
        "items": 0,
        "products": 0,
        "starting_frequencies": 0,
        "notes": [],
    }
    shops = {r["name"]: r["id"] for r in conn.execute("SELECT id,name FROM shop")}
    products_sheet = rows(wb, "Products")
    unit_of = {}
    for item, _prod, _shop, _amt, unit, _chk, _code in products_sheet:
        if unit in UNIT_FACTOR:
            unit_of.setdefault(item, UNIT_FACTOR[unit][0])
    cat = {r[0]: r[5] for r in rows(wb, "Usuals")}
    amount = {r[0]: r[4] for r in rows(wb, "Usuals")}

    with db.tx(conn):
        for shop in ("Sainsbury's", "Riverford"):  # PRED-6: their early history has gaps
            conn.execute(
                "UPDATE shop SET history_from=? WHERE id=? AND history_from IS NULL",
                (app_start.isoformat(), shops[shop]),
            )
        item_ids, freq_from = {}, {}
        for name, usual, shop, often, *_ in rows(wb, "Items"):
            row = conn.execute("SELECT id FROM item WHERE name=?", (name,)).fetchone()
            if row:
                item_ids[name] = row["id"]
            else:
                item_ids[name] = catalog.create_item(
                    conn,
                    name,
                    unit_of.get(name, "each"),
                    cat.get(name),
                    shops.get(shop),
                    usual == "Yes",
                    actor="person",
                )
                report["items"] += 1
            if usual == "Yes" and often in START_DAYS:
                freq_from[name] = START_DAYS[often]
        prod_ids, default_cand = {}, {}
        for item, product, shop, amt, unit, _chk, key in products_sheet:
            sid = shops[shop]
            base = amt * UNIT_FACTOR[unit][1] if amt is not None and unit in UNIT_FACTOR else None
            code = key if shop == "BuyWholeFoodsOnline" else None
            name = product if shop == "BuyWholeFoodsOnline" else key
            p = catalog.add_product(conn, sid, name, code, base, actor="person")
            if p["base_amount"] is None and base is not None:
                conn.execute("UPDATE product SET base_amount=? WHERE id=?", (base, p["id"]))
            prod_ids[(shop, key)] = p["id"]
            default_cand.setdefault((item, sid), []).append(p["id"])
            catalog.link_product(conn, item_ids[item], p["id"], False, actor="person")
            report["products"] += 1

    order_meta = {}
    for d, shop, no, typ, _n, items_total, delivery, discount, total in rows(wb, "All orders"):
        order_meta[(shop, str(no))] = dict(
            date=iso(d),
            type=typ,
            delivery=pence(delivery or 0),
            discount=pence(-(discount or 0)),
            total=pence(total),
            items_total=items_total,
        )
    lines_by_order = {}
    for sheet, (shop, _dc, oc, pc, qc, prc, ic, cc) in SHOP_SHEETS.items():
        for r in rows(wb, sheet):
            key = r[cc] if cc is not None else r[pc]
            lines_by_order.setdefault((shop, str(r[oc])), []).append(
                dict(name=r[pc], qty=r[qc], price=pence(r[prc]), item=r[ic], key=key)
            )
    last_bought = {}
    for (shop, no), meta in sorted(order_meta.items(), key=lambda kv: kv[1]["date"]):
        lines = lines_by_order.get((shop, no), [])
        computed = sum(ln["price"] for ln in lines) + meta["delivery"] - meta["discount"]
        if computed != meta["total"] or not lines:
            report["orders_rejected"].append(
                {
                    "shop": shop,
                    "order_no": no,
                    "computed_p": computed,
                    "printed_p": meta["total"],
                    "code": "import_total_mismatch",
                }
            )
            continue
        if conn.execute(
            "SELECT 1 FROM purchase WHERE shop_id=? AND shop_order_no=?", (shops[shop], no)
        ).fetchone():
            report["orders_already_there"] += 1
            continue
        if (
            meta["date"] > today.isoformat()
        ):  # not delivered yet, and the sheet cannot say it was placed
            report["orders_not_yet_delivered"].append(
                {"shop": shop, "order_no": no, "date": meta["date"]}
            )
            continue
        one_off = meta["type"] != "Home"
        state = "final"
        with db.tx(conn):
            pid = conn.execute(
                "INSERT INTO purchase(shop_id,source,shop_order_no,bought_on,is_one_off,label,state,"
                "delivery_p,discount_p,checkout_total_p,final_total_p) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    shops[shop],
                    "import",
                    no,
                    meta["date"],
                    int(one_off),
                    meta["type"] if one_off else None,
                    state,
                    meta["delivery"],
                    meta["discount"],
                    meta["total"],
                    meta["total"],
                ),
            ).lastrowid
            for ln in lines:
                prod_id = prod_ids.get((shop, ln["key"]))
                if prod_id is None:
                    report["notes"].append(f"{shop} {no}: unknown product {ln['name']!r}; created")
                    code = ln["key"] if shop == "BuyWholeFoodsOnline" else None
                    prod_id = catalog.add_product(
                        conn, shops[shop], ln["name"], code, actor="person"
                    )["id"]
                    prod_ids[(shop, ln["key"])] = prod_id
                item_id = item_ids.get(ln["item"])
                base = conn.execute(
                    "SELECT base_amount FROM product WHERE id=?", (prod_id,)
                ).fetchone()[0]
                conn.execute(
                    "INSERT INTO purchase_line(purchase_id,item_id,product_id,name_as_sold,quantity,"
                    "base_amount,unit_count,checkout_price_p,final_price_p) VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        pid,
                        item_id,
                        prod_id,
                        ln["name"],
                        ln["qty"],
                        ln["qty"] * base if base else None,
                        ln["qty"],
                        ln["price"],
                        ln["price"],
                    ),
                )
                report["lines"] += 1
                if item_id and not one_off:
                    last_bought[(item_id, shops[shop])] = prod_id
        report["orders_imported"] += 1

    with db.tx(
        conn
    ):  # defaults: the product the household bought most recently, else the first known
        for (item, sid), cands in default_cand.items():
            pick = last_bought.get((item_ids[item], sid), cands[0])
            if not conn.execute(
                "SELECT 1 FROM item_product WHERE item_id=? AND shop_id=? AND is_default=1",
                (item_ids[item], sid),
            ).fetchone():
                catalog.link_product(conn, item_ids[item], pick, True, actor="person")
        for name, days in freq_from.items():
            iid = item_ids[name]
            if suggestions.current_frequency(conn, iid):
                continue
            packs = parse_packs(amount.get(name), report["notes"], name)
            d = conn.execute(
                "SELECT p.base_amount FROM item_product ip JOIN product p ON p.id=ip.product_id"
                " WHERE ip.item_id=? AND ip.is_default=1 LIMIT 1",
                (iid,),
            ).fetchone()
            base_amt = packs * d[0] if d and d[0] else packs
            suggestions.set_frequency(
                conn,
                iid,
                days / base_amt,
                base_amt,
                "low",
                "person",
                "Starting frequency from the household's list",
                today,
            )
            report["starting_frequencies"] += 1
        for iid in item_ids.values():
            suggestions.recalculate_frequency(conn, iid, today)
    return report


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: python -m autoshop.importer <workbook.xlsx> <database>")
    c = db.connect(sys.argv[2])
    print(load(c, sys.argv[1]))
