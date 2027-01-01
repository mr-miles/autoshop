"""Pack sizes. They belong to order and purchase lines, not to products: the person says how much
they need (12 cans), and the pack actually chosen is recorded when the order is made."""

from .db import ApiError

# unit -> (base unit it measures, how many of that base unit it holds)
UNITS = {
    "g": ("g", 1),
    "kg": ("g", 1000),
    "ml": ("ml", 1),
    "cl": ("ml", 10),
    "l": ("ml", 1000),
    "each": ("each", 1),
}


def resolve(unit_size, pack_unit, units_per_pack=None):
    """Base units in one pack, or None when no size was given."""
    if unit_size is None and pack_unit is None:
        return None
    if unit_size is None or pack_unit is None:
        raise ApiError(400, "invalid_request", "Send unit_size and pack_unit together.")
    if pack_unit not in UNITS:
        raise ApiError(400, "invalid_request", f"pack_unit must be one of {', '.join(UNITS)}.")
    per = 1 if units_per_pack is None else units_per_pack
    if unit_size <= 0 or per <= 0:
        raise ApiError(400, "invalid_request", "Sizes and counts must be positive.")
    return unit_size * UNITS[pack_unit][1] * per


def check_unit(pack_unit, item_base_unit):
    if pack_unit and item_base_unit and UNITS[pack_unit][0] != item_base_unit:
        raise ApiError(
            409,
            "unit_mismatch",
            f"A pack measured in {pack_unit} cannot be counted against an item in {item_base_unit}.",
            {"pack_unit": pack_unit, "item_base_unit": item_base_unit},
        )


def amount(line, product=None):
    """Base units in one pack: the line's own pack, else the product's known size, else None."""
    a = resolve(line["unit_size"], line["pack_unit"], line["units_per_pack"])
    if a is None and product is not None and product["base_amount"]:
        return product["base_amount"]
    return a


def text(unit_size, pack_unit, units_per_pack):
    """'6 x 330 ml' for a multipack, '2 l' for a single, None when the size is unknown."""
    if not pack_unit or unit_size is None:
        return None
    size = f"{unit_size:g} {pack_unit}"
    n = units_per_pack or 1
    return f"{n:g} x {size}" if n != 1 else size


def last_bought(conn, product_id):
    """The pack this product was last bought as: a starting point, to check against the listing."""
    r = conn.execute(
        """SELECT pl.unit_size, pl.pack_unit, pl.units_per_pack FROM purchase_line pl
           JOIN purchase p ON p.id=pl.purchase_id
           WHERE pl.product_id=? AND pl.unit_size IS NOT NULL AND pl.pack_unit IS NOT NULL
           ORDER BY p.bought_on DESC, pl.id DESC LIMIT 1""",
        (product_id,),
    ).fetchone()
    return dict(r) if r else None
