"""Ordering sessions (ORD-*): start, edit, submit, abandon."""

import hashlib
import json
import math
from datetime import date

from . import db, packs, purchases, receipts, suggestions
from .db import ApiError

LIVE = ("open",)


def _row(conn, table, id_, what):
    r = conn.execute(f"SELECT * FROM {table} WHERE id=?", (id_,)).fetchone()
    if not r:
        raise ApiError(404, "not_found", f"{what} {id_} not found")
    return r


def _line_price_lookup(conn, product_id):
    r = conn.execute(
        """SELECT pl.checkout_price_p / pl.quantity AS each_p, p.bought_on FROM purchase_line pl
           JOIN purchase p ON p.id=pl.purchase_id
           WHERE pl.product_id=? AND pl.checkout_price_p IS NOT NULL AND pl.quantity>0
           ORDER BY p.bought_on DESC LIMIT 1""",
        (product_id,),
    ).fetchone()
    return (round(r["each_p"]), r["bought_on"]) if r else (None, None)


def _basket_total(conn, session_id):
    return conn.execute(
        "SELECT COALESCE(SUM(price_p),0) FROM session_line WHERE session_id=? "
        "AND state IN ('ready','in_basket')",
        (session_id,),
    ).fetchone()[0]


PACK = ("unit_size", "pack_unit", "units_per_pack")


def _pack_values(conn, item_id, product_id, unit_size, pack_unit, units_per_pack):
    """The pack chosen for a line, checked; or, if none was given, how the product was last bought."""
    given = (unit_size, pack_unit, units_per_pack)
    if all(v is None for v in given):
        return packs.last_bought(conn, product_id) or dict.fromkeys(PACK)
    return _checked_pack(conn, item_id, dict(zip(PACK, given, strict=True)))


def _checked_pack(conn, item_id, pack):
    if pack["unit_size"] is None and pack["units_per_pack"] is not None:
        raise ApiError(400, "invalid_request", "units_per_pack needs unit_size and pack_unit too.")
    packs.resolve(pack["unit_size"], pack["pack_unit"], pack["units_per_pack"])
    if item_id:
        item = conn.execute("SELECT base_unit FROM item WHERE id=?", (item_id,)).fetchone()
        packs.check_unit(pack["pack_unit"], item["base_unit"] if item else None)
    return pack


def check_shape(detail, only=None):
    if detail not in ("full", "summary"):
        raise ApiError(400, "invalid_request", "detail must be full or summary.")
    if only not in (None, "needs_price", "needs_pack"):
        raise ApiError(400, "invalid_request", "only must be needs_price or needs_pack.")


def shape(v, detail="full", only=None):
    """How much of the order to send back. Long orders make every reply large, so callers doing
    bulk work can ask for 'summary': totals, warnings and which lines still need a price or pack.
    `only` (needs_price or needs_pack) keeps just those lines in a full reply."""
    check_shape(detail, only)
    live = [ln for ln in v["lines"] if ln["state"] in ("ready", "in_basket")]
    no_price = [ln["id"] for ln in live if ln["price_p"] is None]
    no_pack = [ln["id"] for ln in live if not ln["pack_amount"]]
    if detail == "summary":
        keys = ("id", "version", "state", "shop", "basket_total_p")
        out = {k: v[k] for k in keys}
        out.update(
            warnings=v["warnings"],
            line_count=len(v["lines"]),
            lines_without_price=no_price,
            lines_without_pack=no_pack,
        )
        return out
    if only:
        ids = set(no_price if only == "needs_price" else no_pack)
        v = {**v, "lines": [ln for ln in v["lines"] if ln["id"] in ids]}
    return v


def view(conn, session_id):
    s = _row(conn, "order_session", session_id, "Session")
    shop = conn.execute("SELECT * FROM shop WHERE id=?", (s["shop_id"],)).fetchone()
    lines = []
    for ln in conn.execute(
        "SELECT * FROM session_line WHERE session_id=? ORDER BY id", (session_id,)
    ):
        prod = conn.execute("SELECT * FROM product WHERE id=?", (ln["product_id"],)).fetchone()
        last_p, last_on = _line_price_lookup(conn, ln["product_id"]) if prod else (None, None)
        why = None
        if ln["suggestion_id"]:
            f = conn.execute(
                "SELECT f.* FROM frequency f JOIN suggestion s ON s.frequency_id=f.id WHERE s.id=?",
                (ln["suggestion_id"],),
            ).fetchone()
            why = suggestions.reason(f)
        cover = (
            conn.execute(
                "SELECT covered_by_item_id FROM item_cover WHERE item_id=?", (ln["item_id"],)
            ).fetchall()
            if ln["item_id"]
            else []
        )
        pack_amt = packs.amount(ln)
        lines.append(
            {
                "id": ln["id"],
                "suggestion_id": ln["suggestion_id"],
                "item_id": ln["item_id"],
                "product_id": ln["product_id"],
                "name": prod["name"] if prod else None,
                "needed_amount": ln["needed_amount"],
                "quantity": ln["quantity"],
                "unit_size": ln["unit_size"],
                "pack_unit": ln["pack_unit"],
                "units_per_pack": ln["units_per_pack"],
                "pack": packs.text(ln["unit_size"], ln["pack_unit"], ln["units_per_pack"]),
                "pack_amount": pack_amt,
                "amount": ln["quantity"] * pack_amt if pack_amt else None,
                "packs_for_need": math.ceil(ln["needed_amount"] / pack_amt - 1e-9)
                if pack_amt and ln["needed_amount"]
                else None,
                "price_p": ln["price_p"],
                "last_price_p": last_p,
                "last_bought": last_on,
                "state": ln["state"],
                "reason": why,
                "covered_by": [c[0] for c in cover] or None,
            }
        )
    total = _basket_total(conn, session_id)
    rc = (
        conn.execute("SELECT * FROM receipt WHERE id=?", (s["receipt_id"],)).fetchone()
        if s["receipt_id"]
        else None
    )
    warnings = []
    for ln in lines:
        if ln["state"] in ("ready", "in_basket") and ln["amount"] and ln["needed_amount"]:
            if ln["amount"] < ln["needed_amount"] - 1e-9:
                warnings.append(
                    {
                        "code": "short_of_need",
                        "line_id": ln["id"],
                        "needed_amount": ln["needed_amount"],
                        "amount": ln["amount"],
                    }
                )
    if rc:
        warnings += receipts.possible_duplicates(conn, rc)
    if shop["min_spend_p"] is not None and total < shop["min_spend_p"]:
        warnings.append(
            {
                "code": "below_minimum",
                "min_spend_p": shop["min_spend_p"],
                "shortfall_p": shop["min_spend_p"] - total,
            }
        )
    return {
        "id": s["id"],
        "version": s["version"],
        "state": s["state"],
        "shop": {
            "id": shop["id"],
            "name": shop["name"],
            "min_spend_p": shop["min_spend_p"],
            "amend_rule": shop["amend_rule"],
        },
        "basket_total_p": total,
        "warnings": warnings,
        "lines": lines,
        "waiting": [],
        "questions_asked": s["questions_asked"],
        "amends_purchase_id": s["amends_purchase_id"],
        "receipt": {k: rc[k] for k in ("id", "shop_id", "total_p", "receipt_date")} if rc else None,
    }


def draft(conn, session_id):  # ORD-2
    return json.loads(_row(conn, "order_session", session_id, "Session")["draft_json"])


def start(conn, shop_id, today, person_id=None, actor="claude", receipt_id=None):
    """An order session for a shop, or (receipt_id) a session that records a receipt.

    A receipt session holds no suggestions: the receipt says what was bought. Submitting it
    saves a final purchase, with the receipt attached.
    """
    receipt = None
    if receipt_id is not None:
        receipt = receipts.waiting(conn, receipt_id)
        if shop_id is None:
            shop_id = receipt["shop_id"]
        if shop_id is None:
            raise ApiError(
                409,
                "receipt_unread",
                "Read the receipt first: save its shop with save_receipt_details.",
                {"receipt_id": receipt_id},
            )
        if receipt["shop_id"] is not None and receipt["shop_id"] != shop_id:
            raise ApiError(
                409,
                "receipt_shop_mismatch",
                "That receipt is from another shop.",
                {"receipt_shop_id": receipt["shop_id"], "shop_id": shop_id},
            )
        live = conn.execute(
            "SELECT id FROM order_session WHERE receipt_id=? AND state='open'", (receipt_id,)
        ).fetchone()
    elif shop_id is None:
        raise ApiError(400, "invalid_request", "Send a shop_id or a receipt_id.")
    else:
        live = conn.execute(
            "SELECT id FROM order_session WHERE shop_id=? AND state IN ('open','approved') "
            "AND receipt_id IS NULL",
            (shop_id,),
        ).fetchone()
    shop = _row(conn, "shop", shop_id, "Shop")
    if live:
        raise ApiError(
            409,
            "session_already_open",
            "A session is already open for this " + ("receipt." if receipt else "shop."),
            {"session_id": live["id"]},
        )
    with db.tx(conn):
        if receipt:
            needs, sugg = [], []
        else:
            suggestions.end_at_start(conn, shop_id, today)
            needs = suggestions.refresh(conn, today, [shop_id])
            sugg = conn.execute(
                "SELECT * FROM suggestion WHERE shop_id=? AND outcome='pending' ORDER BY id",
                (shop_id,),
            ).fetchall()
        snap = {"suggestions": [dict(r) for r in sugg], "waiting": [], "needs_product": needs}
        cur = conn.execute(
            "INSERT INTO order_session(shop_id,state,started_by,started_at,draft_json,receipt_id) "
            "VALUES (?,?,?,?,?,?)",
            (shop["id"], "open", person_id, db.now(), json.dumps(snap), receipt_id),
        )
        sid = cur.lastrowid
        for s in sugg:
            last = packs.last_bought(conn, s["product_id"]) or dict.fromkeys(PACK)
            conn.execute(
                "INSERT INTO session_line(session_id,suggestion_id,item_id,product_id,quantity,"
                "needed_amount,unit_size,pack_unit,units_per_pack,state,was_in_draft) "
                "VALUES (?,?,?,?,?,?,?,?,?,'ready',1)",
                (
                    sid,
                    s["id"],
                    s["item_id"],
                    s["product_id"],
                    s["quantity"],
                    s["needed_amount"],
                    *(last[k] for k in PACK),
                ),
            )
    out = view(conn, sid)
    out["needs_product"] = needs
    return out


def reopen(conn, purchase_id, person_id=None):
    """ORD-12: change a submitted order until its prices are final.

    Starts a session holding the order's lines. Submitting it again rewrites that purchase
    instead of creating a second one.
    """
    p = conn.execute("SELECT * FROM purchase WHERE id=?", (purchase_id,)).fetchone()
    if not p:
        raise ApiError(404, "not_found", f"Purchase {purchase_id} not found")
    if p["source"] != "order" or p["state"] != "placed":
        raise ApiError(
            409,
            "order_not_editable",
            "Only an order that has been placed and not yet finalised can be changed.",
            {"state": p["state"], "source": p["source"]},
        )
    live = conn.execute(
        "SELECT id FROM order_session WHERE shop_id=? AND state IN ('open','approved') "
        "AND receipt_id IS NULL",
        (p["shop_id"],),
    ).fetchone()
    if live:
        raise ApiError(
            409,
            "session_already_open",
            "A session is already open for this shop.",
            {"session_id": live["id"]},
        )
    with db.tx(conn):
        cur = conn.execute(
            "INSERT INTO order_session(shop_id,state,started_by,started_at,draft_json,"
            "amends_purchase_id) VALUES (?,?,?,?,?,?)",
            (
                p["shop_id"],
                "open",
                person_id,
                db.now(),
                json.dumps({"suggestions": [], "waiting": [], "needs_product": []}),
                purchase_id,
            ),
        )
        sid = cur.lastrowid
        for ln in conn.execute(
            "SELECT * FROM purchase_line WHERE purchase_id=? ORDER BY id", (purchase_id,)
        ):
            conn.execute(
                "INSERT INTO session_line(session_id,item_id,product_id,quantity,unit_size,"
                "pack_unit,units_per_pack,price_p,state,was_in_draft) "
                "VALUES (?,?,?,?,?,?,?,?,'in_basket',0)",
                (
                    sid,
                    ln["item_id"],
                    ln["product_id"],
                    ln["quantity"],
                    ln["unit_size"],
                    ln["pack_unit"],
                    ln["units_per_pack"],
                    ln["checkout_price_p"],
                ),
            )
        db.log(
            conn,
            actor="claude",
            person_id=person_id,
            phase="ordering",
            session_id=sid,
            kind="reopened",
            record_type="purchase",
            record_id=purchase_id,
        )
    return view(conn, sid)


def _live(conn, session_id):
    s = _row(conn, "order_session", session_id, "Session")
    if s["state"] not in LIVE:
        raise ApiError(409, "not_found", "Session is closed.")
    return s


def _touch(conn, s, actor="claude"):
    """Any change bumps the version, so a reader can tell the order moved on."""
    conn.execute("UPDATE order_session SET version=version+1 WHERE id=?", (s["id"],))


def _check_version(s, version):
    if version is not None and version != s["version"]:
        raise ApiError(
            409,
            "changed_by_someone_else",
            "The session changed since it was read.",
            {"current_version": s["version"]},
        )


def _asked(conn, s, asked):
    if asked:
        conn.execute(
            "UPDATE order_session SET questions_asked=questions_asked+1 WHERE id=?", (s["id"],)
        )


def add_line(
    conn,
    session_id,
    product_id,
    quantity=1,
    price_p=None,
    item_id=None,
    needed_amount=None,
    unit_size=None,
    pack_unit=None,
    units_per_pack=None,
    version=None,
    asked=False,
    actor="claude",
    respond=True,
):
    s = _live(conn, session_id)
    _check_version(s, version)
    prod = _row(conn, "product", product_id, "Product")
    if prod["shop_id"] != s["shop_id"]:
        raise ApiError(400, "invalid_request", "That product is sold by a different shop.")
    if item_id is None:
        r = conn.execute(
            "SELECT item_id FROM item_product WHERE product_id=?", (product_id,)
        ).fetchone()
        item_id = r[0] if r else None
    pack = _pack_values(conn, item_id, product_id, unit_size, pack_unit, units_per_pack)
    with db.tx(conn):
        cur = conn.execute(
            "INSERT INTO session_line(session_id,item_id,product_id,quantity,needed_amount,"
            "unit_size,pack_unit,units_per_pack,price_p,state,was_in_draft)"
            " VALUES (?,?,?,?,?,?,?,?,?,'in_basket',0)",
            (
                session_id,
                item_id,
                product_id,
                quantity,
                needed_amount,
                *(pack[k] for k in PACK),
                price_p,
            ),
        )
        db.log(
            conn,
            actor=actor,
            phase="ordering",
            session_id=session_id,
            kind="added",
            record_type="session_line",
            record_id=cur.lastrowid,
            after={"product_id": product_id, "quantity": quantity, "price_p": price_p, **pack},
        )
        _asked(conn, s, asked)
        _touch(conn, s)
    return view(conn, session_id) if respond else None


def set_line(
    conn,
    session_id,
    line_id,
    *,
    product_id=None,
    quantity=None,
    price_p=None,
    state=None,
    needed_amount=None,
    unit_size=None,
    pack_unit=None,
    units_per_pack=None,
    version=None,
    asked=False,
    actor="claude",
    respond=True,
):
    s = _live(conn, session_id)
    _check_version(s, version)
    line = conn.execute(
        "SELECT * FROM session_line WHERE id=? AND session_id=?", (line_id, session_id)
    ).fetchone()
    if not line:
        raise ApiError(404, "not_found", f"Line {line_id} not found")
    if state is not None and state not in ("ready", "in_basket", "unavailable", "dropped"):
        raise ApiError(400, "invalid_request", "Unknown line state.")
    if quantity is not None and quantity <= 0:
        raise ApiError(400, "invalid_request", "Quantity must be positive.")
    if product_id is not None:
        prod = _row(conn, "product", product_id, "Product")
        if prod["shop_id"] != s["shop_id"]:
            raise ApiError(400, "invalid_request", "That product is sold by a different shop.")
    changes = {
        k: v
        for k, v in dict(
            product_id=product_id,
            quantity=quantity,
            price_p=price_p,
            state=state,
            needed_amount=needed_amount,
        ).items()
        if v is not None
    }
    pack_update = {}
    if any(v is not None for v in (unit_size, pack_unit, units_per_pack)):
        given = dict(zip(PACK, (unit_size, pack_unit, units_per_pack), strict=True))
        pack_update = _checked_pack(
            conn, line["item_id"], {k: v if v is not None else line[k] for k, v in given.items()}
        )
    elif product_id is not None and product_id != line["product_id"]:
        # the old pack belonged to the old product
        pack_update = packs.last_bought(conn, product_id) or dict.fromkeys(PACK)
    if not changes and not pack_update and not asked:
        return view(conn, session_id) if respond else None
    with db.tx(conn):
        before = {k: line[k] for k in (*changes, *pack_update)}
        changes = {**changes, **pack_update}
        if changes:
            conn.execute(
                "UPDATE session_line SET " + ",".join(f"{k}=?" for k in changes) + " WHERE id=?",
                (*changes.values(), line_id),
            )
            for k in changes:
                if k in pack_update and before[k] == changes[k]:
                    continue
                kind = {
                    "product_id": "product",
                    "quantity": "amount",
                    "price_p": "price",
                    "state": "removed" if changes[k] == "dropped" else "state",
                    "needed_amount": "need",
                    "unit_size": "pack",
                    "pack_unit": "pack",
                    "units_per_pack": "pack",
                }[k]
                db.log(
                    conn,
                    actor=actor,
                    phase="ordering",
                    session_id=session_id,
                    kind=kind,
                    record_type="session_line",
                    record_id=line_id,
                    before={k: before[k]},
                    after={k: changes[k]},
                )
        _asked(conn, s, asked)
        _touch(conn, s)
    return view(conn, session_id) if respond else None


def edit_lines(conn, session_id, edits=(), adds=(), version=None, asked=False, actor="claude"):
    """Many line changes in one call: all applied, or none. Returns the order once."""
    s = _live(conn, session_id)
    _check_version(s, version)
    if not edits and not adds:
        raise ApiError(400, "invalid_request", "Send at least one edit or add.")
    with db.tx(conn):
        for e in edits:
            e = dict(e)
            set_line(conn, session_id, e.pop("line_id"), respond=False, actor=actor, **e)
        for a in adds:
            add_line(conn, session_id, respond=False, actor=actor, **dict(a))
        _asked(conn, s, asked)
    return view(conn, session_id)


def check_ready(conn, session_id, confirm_amounts=False):
    """What must be true before an order is recorded: every line priced, with its pack, and buying
    roughly what is needed. Raises on the first kind of problem, listing the lines."""
    lines = [ln for ln in view(conn, session_id)["lines"] if ln["state"] in ("ready", "in_basket")]
    if not lines:
        raise ApiError(409, "empty_order", "There are no lines to order.")
    for code, msg, bad in (
        (
            "price_missing",
            "Every line needs its price_p (for the whole line) from the shop's basket.",
            [ln["id"] for ln in lines if ln["price_p"] is None],
        ),
        (
            "pack_missing",
            "Every line needs the pack it is bought in (unit_size, pack_unit, units_per_pack).",
            [ln["id"] for ln in lines if not ln["pack_amount"]],
        ),
    ):
        if bad:
            raise ApiError(409, code, msg, {"line_ids": bad})
    odd = [
        {
            "line_id": ln["id"],
            "name": ln["name"],
            "needed_amount": ln["needed_amount"],
            "amount": ln["amount"],
        }
        for ln in lines
        if ln["needed_amount"]
        and ln["amount"]
        and not 0.5 <= ln["amount"] / ln["needed_amount"] <= 2
    ]
    if odd and not confirm_amounts:
        raise ApiError(
            409,
            "amount_check",
            "These lines buy much more or less than is needed. Check the pack sizes and "
            "quantities; if they are right, submit again with confirm_amounts=true.",
            {"lines": odd},
        )


def abandon(conn, session_id):
    _live(conn, session_id)
    with db.tx(conn):
        conn.execute(
            "UPDATE order_session SET state='abandoned', ended_at=? WHERE id=?",
            (db.now(), session_id),
        )
        db.log(
            conn,
            actor="claude",
            phase="ordering",
            session_id=session_id,
            kind="abandoned",
            record_type="order_session",
            record_id=session_id,
        )
    return view(conn, session_id)


def submit(
    conn,
    session_id,
    *,
    shop_order_no=None,
    bought_on=None,
    total_p,
    delivery_p=0,
    discount_p=0,
    today=None,
    idempotency_key=None,
    confirm_amounts=False,
):
    body = {
        "session": session_id,
        "no": shop_order_no,
        "on": bought_on,
        "total": total_p,
        "d": delivery_p,
        "disc": discount_p,
    }
    h = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    if idempotency_key:  # ORD-11
        k = conn.execute("SELECT * FROM request_key WHERE key=?", (idempotency_key,)).fetchone()
        if k:
            if k["body_hash"] != h:
                raise ApiError(
                    400, "invalid_request", "That Idempotency-Key was used for another request."
                )
            return json.loads(k["response_json"])
    s = _row(conn, "order_session", session_id, "Session")
    receipt = (
        conn.execute("SELECT * FROM receipt WHERE id=?", (s["receipt_id"],)).fetchone()
        if s["receipt_id"]
        else None
    )
    if receipt and not bought_on:
        bought_on = receipt["receipt_date"]
    db.check_date(bought_on, "bought_on")
    if s["state"] == "submitted":
        pid = (
            s["amends_purchase_id"]
            or conn.execute("SELECT id FROM purchase WHERE session_id=?", (session_id,)).fetchone()[
                "id"
            ]
        )
        return {"purchase_id": pid, "repeat": True}
    if s["state"] != "open":
        raise ApiError(409, "not_found", "Session is closed.")
    check_ready(conn, session_id, confirm_amounts)
    basket = _basket_total(conn, session_id)
    if basket + delivery_p - discount_p != total_p:
        raise ApiError(
            409,
            "total_mismatch",
            "Lines plus delivery less discount must equal the total.",
            {"computed_p": basket + delivery_p - discount_p, "submitted_p": total_p},
        )
    today = today or date.today()
    amends = s["amends_purchase_id"]
    if receipt:
        receipts.check_before_attach(conn, receipt["id"], shop_id=s["shop_id"], total_p=total_p)
    with db.tx(conn):
        before_items = set()
        if amends:
            old = conn.execute("SELECT state FROM purchase WHERE id=?", (amends,)).fetchone()
            if old["state"] != "placed":
                raise ApiError(
                    409,
                    "order_not_editable",
                    "That order has been finalised, so it can no longer be changed.",
                )
            before_items = {
                r[0]
                for r in conn.execute(
                    "SELECT item_id FROM purchase_line WHERE purchase_id=? AND item_id IS NOT NULL",
                    (amends,),
                )
            }
            conn.execute(
                "UPDATE purchase SET shop_order_no=?, bought_on=?, delivery_p=?, discount_p=?,"
                " checkout_total_p=?, version=version+1 WHERE id=?",
                (shop_order_no, bought_on, delivery_p, discount_p, total_p, amends),
            )
            conn.execute("DELETE FROM purchase_line WHERE purchase_id=?", (amends,))
            pid = amends
        else:
            cur = conn.execute(
                "INSERT INTO purchase(shop_id,source,session_id,shop_order_no,bought_on,state,"
                "delivery_p,discount_p,checkout_total_p,final_total_p) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    s["shop_id"],
                    "receipt" if receipt else "order",
                    session_id,
                    shop_order_no,
                    bought_on,
                    "final" if receipt else "placed",
                    delivery_p,
                    discount_p,
                    total_p,
                    total_p if receipt else None,
                ),
            )
            pid = cur.lastrowid
        bought_items, lines_n, removed_items = set(), 0, []
        for ln in conn.execute(
            "SELECT * FROM session_line WHERE session_id=?", (session_id,)
        ).fetchall():
            sugg = (
                conn.execute(
                    "SELECT * FROM suggestion WHERE id=?", (ln["suggestion_id"],)
                ).fetchone()
                if ln["suggestion_id"]
                else None
            )
            if ln["state"] == "dropped":
                if sugg:
                    _close(conn, sugg, "removed")
                    removed_items.append(sugg["item_id"])
                continue
            if ln["state"] == "unavailable":  # ORD-10: stays pending for next time
                continue
            prod = conn.execute("SELECT * FROM product WHERE id=?", (ln["product_id"],)).fetchone()
            pack_amt = packs.amount(ln)
            base = ln["quantity"] * pack_amt if pack_amt else ln["quantity"]
            conn.execute(
                "INSERT INTO purchase_line(purchase_id,item_id,product_id,name_as_sold,quantity,"
                "base_amount,unit_size,pack_unit,units_per_pack,checkout_price_p,final_price_p) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    pid,
                    ln["item_id"],
                    ln["product_id"],
                    prod["name"],
                    ln["quantity"],
                    base,
                    ln["unit_size"],
                    ln["pack_unit"],
                    ln["units_per_pack"],
                    ln["price_p"],
                    ln["price_p"] if receipt else None,
                ),
            )
            lines_n += 1
            if ln["item_id"]:
                bought_items.add(ln["item_id"])
            if sugg:
                changed = (
                    sugg["product_id"] != ln["product_id"] or sugg["quantity"] != ln["quantity"]
                )
                _close(conn, sugg, "ordered_changed" if changed else "ordered")
        conn.execute(
            "UPDATE order_session SET state='submitted', ended_at=? WHERE id=?",
            (db.now(), session_id),
        )
        if receipt:  # RCPT-5: in person, so anything pending for these items was bought here
            receipts.attach(conn, receipt["id"], pid, shop_id=s["shop_id"], total_p=total_p)
            purchases._after_purchase(conn, bought_items, s["shop_id"], today, in_person=True)
        else:
            suggestions.end_for_order(conn, s["shop_id"])
            for item_id in removed_items:  # paused until the shop's next order starts
                suggestions.start_pause(conn, item_id, "next_start", today)
            for item_id in bought_items | before_items:
                suggestions.recalculate_frequency(conn, item_id, today)
            suggestions.refresh(conn, today)
        db.log(
            conn,
            actor="claude",
            phase="ordering",
            session_id=session_id,
            kind="amended" if amends else "submitted",
            record_type="purchase",
            record_id=pid,
            after=body,
        )
        resp = {
            "purchase_id": pid,
            "lines": lines_n,
            "waiting_closed": [],
            "paused": removed_items,
            "state": "final" if receipt else "placed",
            "receipt_id": receipt["id"] if receipt else None,
        }
        if idempotency_key:
            conn.execute(
                "INSERT INTO request_key(key,body_hash,response_json,at) VALUES (?,?,?,?)",
                (idempotency_key, h, json.dumps(resp), db.now()),
            )
    return resp


def _close(conn, sugg, outcome):
    conn.execute(
        "UPDATE suggestion SET outcome=?, outcome_at=?, version=version+1 WHERE id=?",
        (outcome, db.now(), sugg["id"]),
    )
    db.log(
        conn,
        actor="claude",
        phase="ordering",
        kind=outcome,
        record_type="suggestion",
        record_id=sugg["id"],
    )
