"""Purchase history (HIST-*) and receipts read by Claude (RCPT-3, RCPT-5)."""

from datetime import date

from . import db, packs, suggestions
from .db import ApiError


def _purchase(conn, pid):
    r = conn.execute("SELECT * FROM purchase WHERE id=?", (pid,)).fetchone()
    if not r:
        raise ApiError(404, "not_found", f"Purchase {pid} not found")
    return r


def get(conn, pid):
    p = dict(_purchase(conn, pid))
    p["lines"] = [
        dict(r)
        for r in conn.execute("SELECT * FROM purchase_line WHERE purchase_id=? ORDER BY id", (pid,))
    ]
    return p


def list_purchases(conn, shop=None, item=None, state=None, limit=100, after=0):
    q = "SELECT DISTINCT p.* FROM purchase p"
    if item:
        q += " JOIN purchase_line pl ON pl.purchase_id=p.id AND pl.item_id=?"
    q += " WHERE p.id > ?"
    args = ([item] if item else []) + [after]
    for col, val in (("p.shop_id", shop), ("p.state", state)):
        if val:
            q += f" AND {col}=?"
            args.append(val)
    rows = [dict(r) for r in conn.execute(q + " ORDER BY p.id LIMIT ?", (*args, limit + 1))]
    nxt = rows[limit - 1]["id"] if len(rows) > limit else None
    return {"purchases": rows[:limit], "next": nxt}


def _check_pack(conn, item_id, ln):
    if item_id and ln.get("pack_unit"):
        r = conn.execute("SELECT base_unit FROM item WHERE id=?", (item_id,)).fetchone()
        packs.check_unit(ln["pack_unit"], r["base_unit"] if r else None)


def _base_total(ln):
    """Total in base units: the amount given, else packs x the pack size if one was given."""
    if ln.get("base_amount") is not None:
        return ln["base_amount"]
    pack = packs.resolve(ln.get("unit_size"), ln.get("pack_unit"), ln.get("units_per_pack"))
    q = ln.get("quantity", 1)
    return q * pack if pack else q


def line_total(lines):
    return sum(ln.get("price_p") or 0 for ln in lines)


def record(
    conn,
    *,
    shop_id,
    bought_on,
    lines,
    total_p,
    delivery_p=0,
    discount_p=0,
    shop_order_no=None,
    source="receipt",
    is_one_off=False,
    label=None,
    accept_difference=False,
    receipt_id=None,
    today=None,
    actor="claude",
):
    """Save shopping done without a session. Lines must add up to the total (RCPT-3)."""
    today = today or date.today()
    computed = line_total(lines) + delivery_p - discount_p
    diff = total_p - computed
    if diff and not accept_difference:
        raise ApiError(
            409,
            "total_mismatch",
            "The lines do not add up to the total.",
            {"computed_p": computed, "total_p": total_p, "difference_p": diff},
        )
    with db.tx(conn):
        cur = conn.execute(
            "INSERT INTO purchase(shop_id,source,receipt_id,shop_order_no,bought_on,is_one_off,label,"
            "state,delivery_p,discount_p,checkout_total_p,final_total_p) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                shop_id,
                source,
                receipt_id,
                shop_order_no,
                bought_on,
                int(is_one_off),
                label,
                "final" if source != "order" else "placed",
                delivery_p,
                discount_p,
                total_p,
                total_p if source != "order" else None,
            ),
        )
        pid = cur.lastrowid
        bought = set()
        for ln in lines:
            item_id = ln.get("item_id")
            base = _base_total(ln)
            _check_pack(conn, item_id, ln)
            conn.execute(
                "INSERT INTO purchase_line(purchase_id,item_id,product_id,name_as_sold,quantity,"
                "base_amount,unit_size,pack_unit,units_per_pack,checkout_price_p,final_price_p) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    pid,
                    item_id,
                    ln.get("product_id"),
                    ln["name_as_sold"],
                    ln.get("quantity", 1),
                    base,
                    ln.get("unit_size"),
                    ln.get("pack_unit"),
                    ln.get("units_per_pack"),
                    ln.get("price_p"),
                    ln.get("price_p") if source != "order" else None,
                ),
            )
            if item_id:
                bought.add(item_id)
        if diff:
            db.log(
                conn,
                actor=actor,
                phase="history",
                kind="difference_accepted",
                record_type="purchase",
                record_id=pid,
                after={"difference_p": diff},
            )
        db.log(
            conn,
            actor=actor,
            phase="history",
            kind="added",
            record_type="purchase",
            record_id=pid,
            after={"shop_id": shop_id, "bought_on": bought_on, "total_p": total_p},
        )
        _after_purchase(conn, bought, shop_id, today, in_person=source == "receipt")
    return get(conn, pid)


PACK = ("unit_size", "pack_unit", "units_per_pack")


def correct_lines(conn, pid, edits, today=None, actor="claude"):
    """Fix the quantity or pack on lines of a saved purchase, placed or final.

    Prices and totals are not touched. The amount in base units is worked out again, and the
    frequencies of the items involved are recalculated, so wrong sizes stop distorting due dates.
    """
    today = today or date.today()
    p = _purchase(conn, pid)
    if p["state"] == "cancelled":
        raise ApiError(409, "order_not_editable", "A cancelled order cannot be changed.")
    if not edits:
        raise ApiError(400, "invalid_request", "Send at least one edit.")
    items = set()
    with db.tx(conn):
        for e in edits:
            e = {k: v for k, v in dict(e).items() if v is not None}
            ln = conn.execute(
                "SELECT * FROM purchase_line WHERE id=? AND purchase_id=?",
                (e.get("line_id"), pid),
            ).fetchone()
            if not ln:
                raise ApiError(
                    404, "not_found", f"Line {e.get('line_id')} is not on purchase {pid}"
                )
            merged = {k: e.get(k, ln[k]) for k in PACK}
            q = e.get("quantity", ln["quantity"])
            if q <= 0:
                raise ApiError(400, "invalid_request", "Quantity must be positive.")
            pack = packs.resolve(*merged.values())
            if merged["unit_size"] is None and merged["units_per_pack"] is not None:
                raise ApiError(
                    400, "invalid_request", "units_per_pack needs unit_size and pack_unit."
                )
            _check_pack(conn, ln["item_id"], merged)
            if pack:
                base = q * pack
            elif "base_amount" in e:
                base = e["base_amount"]
            else:  # only the number of packs changed and no pack is known: keep the size per pack
                base = ln["base_amount"] / ln["quantity"] * q if ln["base_amount"] else q
            new = {"quantity": q, "base_amount": base, **merged}
            before = {k: ln[k] for k in new}
            if before == new:
                continue
            conn.execute(
                "UPDATE purchase_line SET " + ",".join(f"{k}=?" for k in new) + " WHERE id=?",
                (*new.values(), ln["id"]),
            )
            db.log(
                conn,
                actor=actor,
                phase="history",
                kind="corrected",
                record_type="purchase_line",
                record_id=ln["id"],
                before=before,
                after=new,
            )
            if ln["item_id"]:
                items.add(ln["item_id"])
        conn.execute("UPDATE purchase SET version=version+1 WHERE id=?", (pid,))
        for item_id in items:
            suggestions.recalculate_frequency(conn, item_id, today)
        suggestions.refresh(conn, today)
    return get(conn, pid)


def _after_purchase(conn, bought, shop_id, today, in_person):
    for item_id in bought:
        if in_person:  # RCPT-5: close suggestions that were bought elsewhere
            for s in conn.execute(
                "SELECT id FROM suggestion WHERE item_id=? AND outcome='pending'", (item_id,)
            ).fetchall():
                conn.execute(
                    "UPDATE suggestion SET outcome='bought_elsewhere', outcome_at=?, version=version+1 "
                    "WHERE id=?",
                    (db.now(), s["id"]),
                )
                db.log(
                    conn,
                    actor="rules",
                    phase="history",
                    kind="bought_elsewhere",
                    record_type="suggestion",
                    record_id=s["id"],
                )
        suggestions.recalculate_frequency(conn, item_id, today)
    suggestions.refresh(conn, today)


def finalise(conn, pid, *, total_p, lines=(), receipt_id=None, today=None, actor="claude"):
    """Record what arrived and what was charged (HIST-2, HIST-3, RCPT-7)."""
    today = today or date.today()
    p = _purchase(conn, pid)
    if p["state"] != "placed":
        raise ApiError(409, "receipt_already_processed", "This order already has final prices.")
    changes = {ln["line_id"]: ln for ln in lines}
    own = {
        r["id"]: r for r in conn.execute("SELECT * FROM purchase_line WHERE purchase_id=?", (pid,))
    }
    unknown = set(changes) - set(own)
    if unknown:
        raise ApiError(404, "not_found", f"Lines not in this purchase: {sorted(unknown)}")
    finals, replacements = {}, []
    for lid, row in own.items():
        ch = changes.get(lid, {})
        result = ch.get("result", "as_ordered")
        if result == "missing":
            finals[lid] = (0, "missing")
        elif result == "substituted":
            finals[lid] = (0, "substituted")
            if ch.get("replacement"):
                replacements.append((row, ch["replacement"]))
        elif result in ("price_changed", "as_ordered"):
            price = ch.get("final_price_p", row["checkout_price_p"])
            if price != row["checkout_price_p"] and result == "as_ordered":
                result = "price_changed"
            finals[lid] = (price or 0, result)
        else:
            raise ApiError(400, "invalid_request", f"Unknown result {result!r}")
    for extra in changes.values():
        if extra.get("result") == "added" and extra.get("line_id") is None:
            replacements.append((None, extra))
    computed = (
        sum(v[0] for v in finals.values())
        + sum(r[1].get("final_price_p", 0) for r in replacements)
        + p["delivery_p"]
        - p["discount_p"]
    )
    if computed != total_p:
        raise ApiError(
            409,
            "total_mismatch",
            "The final lines do not add up to the total.",
            {"computed_p": computed, "total_p": total_p},
        )
    with db.tx(conn):
        for lid, (price, result) in finals.items():
            conn.execute(
                "UPDATE purchase_line SET final_price_p=?, result=? WHERE id=?",
                (price, result, lid),
            )
            if result != "as_ordered":
                db.log(
                    conn,
                    actor=actor,
                    phase="history",
                    kind=result,
                    record_type="purchase_line",
                    record_id=lid,
                    before={"checkout_price_p": own[lid]["checkout_price_p"]},
                    after={"final_price_p": price},
                )
        bought = set()
        for orig, rep in replacements:
            item_id = orig["item_id"] if orig else rep.get("item_id")
            _check_pack(conn, item_id, rep)
            conn.execute(
                "INSERT INTO purchase_line(purchase_id,item_id,product_id,name_as_sold,quantity,"
                "base_amount,unit_size,pack_unit,units_per_pack,final_price_p,result,"
                "replaces_line_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    pid,
                    item_id,
                    rep.get("product_id"),
                    rep["name_as_sold"],
                    rep.get("quantity", 1),
                    _base_total(rep),
                    rep.get("unit_size"),
                    rep.get("pack_unit"),
                    rep.get("units_per_pack"),
                    rep.get("final_price_p"),
                    "added",
                    orig["id"] if orig else None,
                ),
            )
            if item_id:
                bought.add(item_id)
        conn.execute(
            "UPDATE purchase SET state='final', final_total_p=?, version=version+1 WHERE id=?",
            (total_p, pid),
        )
        if receipt_id:
            conn.execute(
                "UPDATE receipt SET for_purchase_id=?, state='done' WHERE id=?", (pid, receipt_id)
            )
        db.log(
            conn,
            actor=actor,
            phase="history",
            kind="finalised",
            record_type="purchase",
            record_id=pid,
            after={"total_p": total_p},
        )
        for r in conn.execute(
            "SELECT DISTINCT item_id FROM purchase_line WHERE purchase_id=? AND item_id IS NOT NULL",
            (pid,),
        ):
            bought.add(r[0])
        for item_id in bought:
            suggestions.recalculate_frequency(conn, item_id, today)
    return get(conn, pid)
