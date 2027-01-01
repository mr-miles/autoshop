"""Ordering sessions (ORD-*): start, edit, approve, submit, abandon."""

import hashlib
import json
from datetime import date

from . import db, suggestions
from .db import ApiError

LIVE = ("open", "approved")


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


def _pack_text(prod):
    """'6 x 330 ml' for a multipack, '2 l' for a single, None when the size is unknown."""
    if not prod or not prod["pack_unit"]:
        return None
    size = f"{prod['unit_size']:g} {prod['pack_unit']}"
    n = prod["units_per_pack"]
    return f"{n:g} x {size}" if n != 1 else size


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
        lines.append(
            {
                "id": ln["id"],
                "suggestion_id": ln["suggestion_id"],
                "item_id": ln["item_id"],
                "product_id": ln["product_id"],
                "name": prod["name"] if prod else None,
                "quantity": ln["quantity"],
                "unit_count": ln["quantity"] * prod["units_per_pack"] if prod else None,
                "pack": _pack_text(prod),
                "price_p": ln["price_p"],
                "last_price_p": last_p,
                "last_bought": last_on,
                "state": ln["state"],
                "reason": why,
                "covered_by": [c[0] for c in cover] or None,
            }
        )
    total = _basket_total(conn, session_id)
    warnings = []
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
        "approved_total_p": s["approved_total_p"],
        "warnings": warnings,
        "lines": lines,
        "waiting": [],
        "questions_asked": s["questions_asked"],
        "amends_purchase_id": s["amends_purchase_id"],
    }


def draft(conn, session_id):  # ORD-2
    return json.loads(_row(conn, "order_session", session_id, "Session")["draft_json"])


def start(conn, shop_id, today, person_id=None, actor="claude"):
    shop = _row(conn, "shop", shop_id, "Shop")
    live = conn.execute(
        "SELECT id FROM order_session WHERE shop_id=? AND state IN ('open','approved')", (shop_id,)
    ).fetchone()
    if live:
        raise ApiError(
            409,
            "session_already_open",
            "A session is already open for this shop.",
            {"session_id": live["id"]},
        )
    with db.tx(conn):
        suggestions.end_at_start(conn, shop_id, today)
        needs = suggestions.refresh(conn, today, [shop_id])
        sugg = conn.execute(
            "SELECT * FROM suggestion WHERE shop_id=? AND outcome='pending' ORDER BY id", (shop_id,)
        ).fetchall()
        snap = {"suggestions": [dict(r) for r in sugg], "waiting": [], "needs_product": needs}
        cur = conn.execute(
            "INSERT INTO order_session(shop_id,state,started_by,started_at,draft_json) "
            "VALUES (?,?,?,?,?)",
            (shop["id"], "open", person_id, db.now(), json.dumps(snap)),
        )
        sid = cur.lastrowid
        for s in sugg:
            conn.execute(
                "INSERT INTO session_line(session_id,suggestion_id,item_id,product_id,quantity,"
                "state,was_in_draft) VALUES (?,?,?,?,?,'ready',1)",
                (sid, s["id"], s["item_id"], s["product_id"], s["quantity"]),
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
        "SELECT id FROM order_session WHERE shop_id=? AND state IN ('open','approved')",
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
                "INSERT INTO session_line(session_id,item_id,product_id,quantity,price_p,state,"
                "was_in_draft) VALUES (?,?,?,?,?,'in_basket',0)",
                (sid, ln["item_id"], ln["product_id"], ln["quantity"], ln["checkout_price_p"]),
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
    """Any change bumps the version and cancels an approval (ORD-7b)."""
    conn.execute(
        "UPDATE order_session SET version=version+1, state='open', approved_at=NULL, "
        "approved_total_p=NULL WHERE id=?",
        (s["id"],),
    )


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
    with db.tx(conn):
        cur = conn.execute(
            "INSERT INTO session_line(session_id,item_id,product_id,quantity,price_p,state,was_in_draft)"
            " VALUES (?,?,?,?,?,'in_basket',0)",
            (session_id, item_id, product_id, quantity, price_p),
        )
        db.log(
            conn,
            actor=actor,
            phase="ordering",
            session_id=session_id,
            kind="added",
            record_type="session_line",
            record_id=cur.lastrowid,
            after={"product_id": product_id, "quantity": quantity, "price_p": price_p},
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
            product_id=product_id, quantity=quantity, price_p=price_p, state=state
        ).items()
        if v is not None
    }
    if not changes and not asked:
        return view(conn, session_id) if respond else None
    with db.tx(conn):
        before = {k: line[k] for k in changes}
        if changes:
            conn.execute(
                "UPDATE session_line SET " + ",".join(f"{k}=?" for k in changes) + " WHERE id=?",
                (*changes.values(), line_id),
            )
            for k in changes:
                kind = {
                    "product_id": "product",
                    "quantity": "amount",
                    "price_p": "price",
                    "state": "removed" if changes[k] == "dropped" else "state",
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


def approve(conn, session_id, person_id, total_p, version=None):
    s = _live(conn, session_id)
    _check_version(s, version)
    current = _basket_total(conn, session_id)
    if total_p != current:
        raise ApiError(
            409,
            "approval_out_of_date",
            "The basket total differs from the total approved.",
            {"approved_p": total_p, "current_p": current},
        )
    with db.tx(conn):
        conn.execute(
            "UPDATE order_session SET state='approved', approved_at=?, approved_total_p=?,"
            " version=version+1 WHERE id=?",
            (db.now(), total_p, session_id),
        )
        db.log(
            conn,
            actor="claude",
            person_id=person_id,
            phase="ordering",
            session_id=session_id,
            kind="approved",
            record_type="order_session",
            record_id=session_id,
            after={"total_p": total_p},
        )
    return view(conn, session_id)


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
    shop_order_no,
    bought_on,
    total_p,
    delivery_p=0,
    discount_p=0,
    today=None,
    idempotency_key=None,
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
    if s["state"] == "submitted":
        pid = (
            s["amends_purchase_id"]
            or conn.execute("SELECT id FROM purchase WHERE session_id=?", (session_id,)).fetchone()[
                "id"
            ]
        )
        return {"purchase_id": pid, "repeat": True}
    if s["state"] != "approved":
        raise ApiError(409, "not_approved", "A person must approve the items and total first.")
    basket = _basket_total(conn, session_id)
    if basket + delivery_p - discount_p != total_p:
        raise ApiError(
            409,
            "total_mismatch",
            "Lines plus delivery less discount must equal the total.",
            {"computed_p": basket + delivery_p - discount_p, "submitted_p": total_p},
        )
    if total_p != s["approved_total_p"]:
        raise ApiError(
            409,
            "approval_out_of_date",
            "The total differs from the approved total.",
            {"approved_p": s["approved_total_p"], "current_p": total_p},
        )
    today = today or date.today()
    amends = s["amends_purchase_id"]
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
                "delivery_p,discount_p,checkout_total_p) VALUES (?,?,?,?,?,'placed',?,?,?)",
                (
                    s["shop_id"],
                    "order",
                    session_id,
                    shop_order_no,
                    bought_on,
                    delivery_p,
                    discount_p,
                    total_p,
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
            base = ln["quantity"] * prod["base_amount"] if prod["base_amount"] else ln["quantity"]
            conn.execute(
                "INSERT INTO purchase_line(purchase_id,item_id,product_id,name_as_sold,quantity,"
                "base_amount,unit_count,checkout_price_p) VALUES (?,?,?,?,?,?,?,?)",
                (
                    pid,
                    ln["item_id"],
                    ln["product_id"],
                    prod["name"],
                    ln["quantity"],
                    base,
                    ln["quantity"] * prod["units_per_pack"],
                    ln["price_p"],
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
        suggestions.end_for_order(conn, s["shop_id"])
        for item_id in removed_items:  # paused until the shop's next order starts
            suggestions.start_pause(conn, item_id, "next_start", today)
        conn.execute(
            "UPDATE order_session SET state='submitted', ended_at=? WHERE id=?",
            (db.now(), session_id),
        )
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
        resp = {"purchase_id": pid, "lines": lines_n, "waiting_closed": [], "paused": removed_items}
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
