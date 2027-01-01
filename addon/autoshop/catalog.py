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


# unit -> (base unit it measures, how many of that base unit it holds)
UNITS = {
    "g": ("g", 1),
    "kg": ("g", 1000),
    "ml": ("ml", 1),
    "cl": ("ml", 10),
    "l": ("ml", 1000),
    "each": ("each", 1),
}


def pack_fields(base_amount, unit_size, pack_unit, units_per_pack):
    """Work out the whole pack in base units from the size of one unit and how many there are."""
    if unit_size is None and pack_unit is None:
        if units_per_pack not in (None, 1) and base_amount is None:
            raise ApiError(
                400, "invalid_request", "units_per_pack needs unit_size and pack_unit too."
            )
        return base_amount, None, None, units_per_pack or 1
    if unit_size is None or pack_unit is None:
        raise ApiError(400, "invalid_request", "Send unit_size and pack_unit together.")
    if pack_unit not in UNITS:
        raise ApiError(400, "invalid_request", f"pack_unit must be one of {', '.join(UNITS)}.")
    per = units_per_pack or 1
    if unit_size <= 0 or per <= 0:
        raise ApiError(400, "invalid_request", "Sizes and counts must be positive.")
    whole = unit_size * UNITS[pack_unit][1] * per
    if base_amount is not None and abs(base_amount - whole) > 1e-6 * whole:
        raise ApiError(
            400,
            "invalid_request",
            "base_amount does not match unit_size x units_per_pack. Leave base_amount out.",
            {"computed_base_amount": whole, "base_amount": base_amount},
        )
    return whole, unit_size, pack_unit, per


def add_product(
    conn,
    shop_id,
    name,
    shop_code=None,
    base_amount=None,
    unit_size=None,
    pack_unit=None,
    units_per_pack=None,
    actor="claude",
):
    """PROD-8: recognise by shop code first, then by name among products with no code.

    Pack size (PROD-5): send unit_size and pack_unit (and units_per_pack for a multipack), for
    example 330 ml x 6. base_amount is then worked out. Sending them for a product that exists
    already updates its pack size.
    """
    pack = pack_fields(base_amount, unit_size, pack_unit, units_per_pack)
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
                _set_pack(conn, p["id"], pack)
                return dict(conn.execute("SELECT * FROM product WHERE id=?", (p["id"],)).fetchone())
        p = conn.execute(
            "SELECT * FROM product WHERE shop_id=? AND name=? AND shop_code IS NULL",
            (shop_id, name),
        ).fetchone()
        if p:
            if shop_code:
                conn.execute("UPDATE product SET shop_code=? WHERE id=?", (shop_code, p["id"]))
            _set_pack(conn, p["id"], pack)
            return dict(conn.execute("SELECT * FROM product WHERE id=?", (p["id"],)).fetchone())
        cur = conn.execute(
            "INSERT INTO product(shop_id,shop_code,name,base_amount,unit_size,pack_unit,"
            "units_per_pack) VALUES (?,?,?,?,?,?,?)",
            (shop_id, shop_code, name, *pack),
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


def _set_pack(conn, product_id, pack):
    base, size, unit, per = pack
    if base is None and unit is None:
        return
    conn.execute(
        "UPDATE product SET base_amount=?, unit_size=?, pack_unit=?, units_per_pack=? WHERE id=?",
        (base, size, unit, per, product_id),
    )


def link_product(conn, item_id, product_id, is_default=False, actor="claude"):
    """PROD-1/2: any number of products per item and shop, at most one default."""
    _item(conn, item_id)
    prod = conn.execute("SELECT * FROM product WHERE id=?", (product_id,)).fetchone()
    if not prod:
        raise ApiError(404, "not_found", f"Product {product_id} not found")
    item = conn.execute("SELECT base_unit FROM item WHERE id=?", (item_id,)).fetchone()
    if prod["pack_unit"] and UNITS[prod["pack_unit"]][0] != item["base_unit"]:
        raise ApiError(
            409,
            "unit_mismatch",
            f"This product is measured in {prod['pack_unit']} but the item is counted in "
            f"{item['base_unit']}.",
            {"pack_unit": prod["pack_unit"], "item_base_unit": item["base_unit"]},
        )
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
