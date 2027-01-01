"""Frequencies, pauses and the suggestion refresh (PRED-*, LIST-8)."""

import json
from datetime import date

from . import db, predictor


def _d(s):
    return date.fromisoformat(s)


def item_purchases(conn, item_id, *, respect_history_from=True):
    """[(date, base_amount)] for an item, leaving out one-offs, cancelled and missing lines."""
    rows = conn.execute(
        """SELECT p.bought_on, s.history_from,
                  SUM(COALESCE(pl.base_amount, pl.quantity)) AS amt
           FROM purchase_line pl JOIN purchase p ON p.id = pl.purchase_id
           JOIN shop s ON s.id = p.shop_id
           WHERE pl.item_id = ? AND p.is_one_off = 0 AND p.state != 'cancelled'
             AND pl.result NOT IN ('missing','substituted')
           GROUP BY p.bought_on, s.history_from""",
        (item_id,),
    ).fetchall()
    out = []
    for r in rows:
        if respect_history_from and r["history_from"] and r["bought_on"] < r["history_from"]:
            continue
        out.append((_d(r["bought_on"]), r["amt"]))
    return predictor.combine_same_day(out)


def current_frequency(conn, item_id):
    return conn.execute(
        "SELECT * FROM frequency WHERE item_id=? AND valid_to IS NULL", (item_id,)
    ).fetchone()


def set_frequency(
    conn,
    item_id,
    days_per_unit,
    usual_amount,
    confidence,
    source,
    reason,
    today,
    rule_version=predictor.RULE_VERSION,
    person_id=None,
):
    """Close the current frequency and open a new one. Logged (PRED-7, PRED-8)."""
    if source == "claude" and not reason:
        raise db.ApiError(400, "reason_required", "A reason is required for a frequency change.")
    old = current_frequency(conn, item_id)
    with db.tx(conn):
        if old:
            conn.execute(
                "UPDATE frequency SET valid_to=? WHERE id=?", (today.isoformat(), old["id"])
            )
        cur = conn.execute(
            "INSERT INTO frequency(item_id,days_per_unit,usual_amount,confidence,source,"
            "rule_version,reason,valid_from) VALUES (?,?,?,?,?,?,?,?)",
            (
                item_id,
                days_per_unit,
                usual_amount,
                confidence,
                source,
                rule_version,
                reason,
                today.isoformat(),
            ),
        )
        db.log(
            conn,
            actor={"rules": "rules", "claude": "claude", "person": "person"}[source],
            person_id=person_id,
            phase="history",
            kind="frequency",
            record_type="frequency",
            record_id=cur.lastrowid,
            before=dict(old) if old else None,
            after={
                "days_per_unit": days_per_unit,
                "usual_amount": usual_amount,
                "confidence": confidence,
                "source": source,
                "reason": reason,
            },
        )
        return cur.lastrowid


def recalculate_frequency(conn, item_id, today):
    """PRED-6/7: rules-based frequency once there are three purchases; else keep the starting one."""
    pts = item_purchases(conn, item_id)
    if len(pts) < 3:
        return None
    f = predictor.calculate(pts, today)
    if not f:
        return None
    usual = sorted(a for _, a in pts[-3:])[1]
    old = current_frequency(conn, item_id)
    if (
        old
        and old["source"] in ("rules",)
        and abs(old["days_per_unit"] - f.days_per_unit) < 1e-9
        and old["confidence"] == f.confidence
        and abs(old["usual_amount"] - usual) < 1e-9
    ):
        return old["id"]
    if (
        old
        and old["source"] in ("claude", "person")
        and old["valid_from"] >= pts[-1][0].isoformat()
    ):
        return old["id"]  # a deliberate change made since the last purchase stands
    return set_frequency(
        conn,
        item_id,
        f.days_per_unit,
        usual,
        f.confidence,
        "rules",
        f"Recalculated from {len(pts)} purchases",
        today,
    )


def shop_next_order(conn, shop_id, today):
    shop = conn.execute("SELECT * FROM shop WHERE id=?", (shop_id,)).fetchone()
    dates = [
        _d(r[0])
        for r in conn.execute(
            "SELECT bought_on FROM purchase WHERE shop_id=? AND is_one_off=0 AND state!='cancelled'",
            (shop_id,),
        )
    ]
    return predictor.next_order(dates, today, shop["lookahead_days"])


def item_due(conn, item_id, today):
    """(due_on, last_date, last_amount, purchases) using every purchase, or None if no frequency."""
    freq = current_frequency(conn, item_id)
    if not freq:
        return None
    pts = item_purchases(conn, item_id, respect_history_from=False)
    if not pts:
        return today, None, None, pts
    last, amt = pts[-1]
    return predictor.next_due(last, amt, freq["days_per_unit"]), last, amt, pts


def end_at_start(conn, shop_id, today):
    """Pauses that last until the shop's next order starts end when a session starts."""
    _end_pauses(conn, shop_id, "next_start")


def end_for_order(conn, shop_id):
    """'Until the next order' pauses end when that order is submitted."""
    _end_pauses(conn, shop_id, "next_order")


def _end_pauses(conn, shop_id, ends):
    conn.execute(
        """UPDATE pause SET ended_at=? WHERE ended_at IS NULL AND ends=? AND item_id IN
           (SELECT id FROM item WHERE preferred_shop_id=?)""",
        (db.now(), ends, shop_id),
    )


def start_pause(conn, item_id, ends, today, ends_on=None, person_id=None):
    with db.tx(conn):
        conn.execute(
            "UPDATE pause SET ended_at=? WHERE item_id=? AND ended_at IS NULL", (db.now(), item_id)
        )
        cur = conn.execute(
            "INSERT INTO pause(item_id,ends,ends_on,started_by,started_at) VALUES (?,?,?,?,?)",
            (item_id, ends, ends_on, person_id, db.now()),
        )
        db.log(
            conn,
            actor="rules",
            kind="paused",
            record_type="pause",
            record_id=cur.lastrowid,
            after={"item_id": item_id, "ends": ends},
        )


def remove(conn, item_ids, today, person_id=None, actor="claude"):
    """Items that were suggested or overdue but deliberately not bought this time (LIST-9).

    Each pending suggestion is closed as removed, and the item is paused until the shop's next
    order starts, exactly as if the line had been removed during an order (ORD-8).
    """
    removed = []
    with db.tx(conn):
        for item_id in dict.fromkeys(item_ids):  # no repeats, keep order
            if not conn.execute("SELECT 1 FROM item WHERE id=?", (item_id,)).fetchone():
                raise db.ApiError(404, "not_found", f"Item {item_id} not found")
            for s in conn.execute(
                "SELECT id FROM suggestion WHERE item_id=? AND outcome='pending'", (item_id,)
            ).fetchall():
                conn.execute(
                    "UPDATE suggestion SET outcome='removed', outcome_at=?, version=version+1"
                    " WHERE id=?",
                    (db.now(), s["id"]),
                )
                db.log(
                    conn,
                    actor=actor,
                    phase="ordering",
                    kind="removed",
                    record_type="suggestion",
                    record_id=s["id"],
                )
            start_pause(conn, item_id, "next_start", today, person_id=person_id)
            removed.append(item_id)
    return {"removed": removed}


def refresh(conn, today, shop_ids=None):
    """PRED-1/2/4: add the default product of each due usual to its preferred shop's list.

    Returns the items that are due but have no product at their shop (Claude must be told).
    """
    need_product = []
    with db.tx(conn):
        shops = shop_ids or [r[0] for r in conn.execute("SELECT id FROM shop WHERE kind='online'")]
        for shop_id in shops:
            horizon, _ = shop_next_order(conn, shop_id, today)
            items = conn.execute(
                """SELECT i.* FROM item i WHERE i.is_usual=1 AND i.preferred_shop_id=?
                   AND NOT EXISTS (SELECT 1 FROM pause p WHERE p.item_id=i.id AND p.ended_at IS NULL)
                   AND NOT EXISTS (SELECT 1 FROM suggestion s WHERE s.item_id=i.id AND s.outcome='pending')
                """,
                (shop_id,),
            ).fetchall()
            for it in items:
                res = item_due(conn, it["id"], today)
                if not res or res[0] > horizon:
                    continue
                due_on, _, _, pts = res
                prod = conn.execute(
                    """SELECT p.* FROM item_product ip JOIN product p ON p.id=ip.product_id
                       WHERE ip.item_id=? AND ip.shop_id=? AND ip.is_default=1 AND p.is_active=1""",
                    (it["id"], shop_id),
                ).fetchone()
                if not prod:
                    need_product.append(it["id"])
                    continue
                freq = current_frequency(conn, it["id"])
                amounts = [a for _, a in pts[-3:]] or [freq["usual_amount"]]
                qty = predictor.suggested_quantity(amounts, prod["base_amount"])
                conn.execute(
                    "INSERT INTO suggestion(item_id,shop_id,product_id,quantity,needed_amount,"
                    "frequency_id,suggested_at,due_on,inputs_json) VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        it["id"],
                        shop_id,
                        prod["id"],
                        qty,
                        predictor.typical_amount(amounts),
                        freq["id"],
                        db.now(),
                        due_on.isoformat(),
                        json.dumps(
                            {
                                "purchases": [[d.isoformat(), a] for d, a in pts[-6:]],
                                "rule_version": predictor.RULE_VERSION,
                                "horizon": horizon.isoformat(),
                            }
                        ),
                    ),
                )
    return need_product


def reason(freq_row):
    days = freq_row["days_per_unit"] * freq_row["usual_amount"]
    return f"Usually every {round(days)} days ({freq_row['confidence']} confidence)"
