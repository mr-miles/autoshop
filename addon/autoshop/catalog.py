"""Items, products and their links (PROD-*)."""

from . import db, suggestions
from .db import ApiError

ITEM_FIELDS = ("name", "category", "base_unit", "preferred_shop_id", "is_usual")


def _item(conn, item_id):
    r = conn.execute("SELECT * FROM item WHERE id=?", (item_id,)).fetchone()
    if not r:
        raise ApiError(404, "not_found", f"Item {item_id} not found")
    return r


def item_view(conn, row, today):
    freq = suggestions.current_frequency(conn, row["id"])
    due = suggestions.item_due(conn, row["id"], today) if freq else None
    out = dict(row)
    out["frequency"] = dict(freq) if freq else None
    out["next_due"] = due[0].isoformat() if due else None
    pause = conn.execute(
        "SELECT ends, ends_on FROM pause WHERE item_id=? AND ended_at IS NULL", (row["id"],)
    ).fetchone()
    out["paused"] = dict(pause) if pause else None  # not suggested until this ends
    out["overdue"] = bool(due and due[0] < today and not pause)
    return out


def list_items(conn, today, shop_id=None, usual=None):
    q, args = "SELECT * FROM item WHERE 1=1", []
    if shop_id:
        q += " AND preferred_shop_id=?"
        args.append(shop_id)
    if usual is not None:
        q += " AND is_usual=?"
        args.append(int(usual))
    return [item_view(conn, r, today) for r in conn.execute(q + " ORDER BY name", args)]


def get_item(conn, item_id, today):
    return item_view(conn, _item(conn, item_id), today)


def create_item(
    conn, name, base_unit, category=None, preferred_shop_id=None, is_usual=True, actor="claude"
):
    if base_unit not in ("each", "g", "ml"):
        raise ApiError(400, "invalid_request", "base_unit must be each, g or ml.")
    try:
        with db.tx(conn):
            cur = conn.execute(
                "INSERT INTO item(name,category,base_unit,preferred_shop_id,is_usual) "
                "VALUES (?,?,?,?,?)",
                (name, category, base_unit, preferred_shop_id, int(is_usual)),
            )
            db.log(
                conn,
                actor=actor,
                phase="history",
                kind="added",
                record_type="item",
                record_id=cur.lastrowid,
                after={"name": name},
            )
    except db.sqlite3.IntegrityError as e:
        raise ApiError(400, "invalid_request", f"Could not create item: {e}") from e
    return cur.lastrowid


def patch_item(conn, item_id, version, actor="claude", **fields):
    old = _item(conn, item_id)
    if version is not None and version != old["version"]:
        raise ApiError(409, "changed_by_someone_else", "The item changed since it was read.")
    fields = {k: v for k, v in fields.items() if k in ITEM_FIELDS and v is not None}
    if "is_usual" in fields:
        fields["is_usual"] = int(fields["is_usual"])
    if not fields:
        return dict(old)
    with db.tx(conn):
        conn.execute(
            "UPDATE item SET "
            + ",".join(f"{k}=?" for k in fields)
            + ", version=version+1 WHERE id=?",
            (*fields.values(), item_id),
        )
        db.log(
            conn,
            actor=actor,
            phase="history",
            kind="item",
            record_type="item",
            record_id=item_id,
            before={k: old[k] for k in fields},
            after=fields,
        )
    return dict(_item(conn, item_id))


def add_product(conn, shop_id, name, shop_code=None, base_amount=None, actor="claude"):
    """PROD-8: recognise by shop code first, then by name among products with no code."""
    with db.tx(conn):
        if shop_code:
            p = conn.execute(
                "SELECT * FROM product WHERE shop_id=? AND shop_code=?", (shop_id, shop_code)
            ).fetchone()
            if p:
                if p["name"] != name:
                    conn.execute("UPDATE product SET name=? WHERE id=?", (name, p["id"]))
                    db.log(
                        conn,
                        actor=actor,
                        phase="history",
                        kind="renamed",
                        record_type="product",
                        record_id=p["id"],
                        before={"name": p["name"]},
                        after={"name": name},
                    )
                return dict(conn.execute("SELECT * FROM product WHERE id=?", (p["id"],)).fetchone())
        p = conn.execute(
            "SELECT * FROM product WHERE shop_id=? AND name=? AND shop_code IS NULL",
            (shop_id, name),
        ).fetchone()
        if p:
            if shop_code:
                conn.execute("UPDATE product SET shop_code=? WHERE id=?", (shop_code, p["id"]))
            return dict(conn.execute("SELECT * FROM product WHERE id=?", (p["id"],)).fetchone())
        cur = conn.execute(
            "INSERT INTO product(shop_id,shop_code,name,base_amount) VALUES (?,?,?,?)",
            (shop_id, shop_code, name, base_amount),
        )
        db.log(
            conn,
            actor=actor,
            phase="history",
            kind="added",
            record_type="product",
            record_id=cur.lastrowid,
            after={"name": name, "shop_code": shop_code},
        )
        return dict(conn.execute("SELECT * FROM product WHERE id=?", (cur.lastrowid,)).fetchone())


def link_product(conn, item_id, product_id, is_default=False, actor="claude"):
    """PROD-1/2: any number of products per item and shop, at most one default."""
    _item(conn, item_id)
    prod = conn.execute("SELECT * FROM product WHERE id=?", (product_id,)).fetchone()
    if not prod:
        raise ApiError(404, "not_found", f"Product {product_id} not found")
    with db.tx(conn):
        if is_default:
            conn.execute(
                "UPDATE item_product SET is_default=0 WHERE item_id=? AND shop_id=?",
                (item_id, prod["shop_id"]),
            )
        conn.execute(
            "INSERT INTO item_product(item_id,shop_id,product_id,is_default) VALUES (?,?,?,?) "
            "ON CONFLICT(item_id,product_id) DO UPDATE SET is_default=excluded.is_default",
            (item_id, prod["shop_id"], product_id, int(is_default)),
        )
        db.log(
            conn,
            actor=actor,
            phase="history",
            kind="product",
            record_type="item_product",
            record_id=item_id,
            after={"product_id": product_id, "is_default": is_default},
        )


def item_products(conn, item_id, shop_id=None):
    q = (
        "SELECT p.*, ip.is_default FROM item_product ip JOIN product p ON p.id=ip.product_id "
        "WHERE ip.item_id=?"
    )
    args = [item_id]
    if shop_id:
        q += " AND ip.shop_id=?"
        args.append(shop_id)
    return [dict(r) for r in conn.execute(q + " ORDER BY ip.is_default DESC, p.name", args)]


def set_item_frequency(
    conn, item_id, days_per_unit, usual_amount, reason, today, confidence="medium", actor="claude"
):
    _item(conn, item_id)
    if days_per_unit is None or days_per_unit <= 0:
        raise ApiError(400, "invalid_request", "days_per_unit must be positive.")
    return suggestions.set_frequency(
        conn, item_id, days_per_unit, usual_amount, confidence, actor, reason, today
    )
