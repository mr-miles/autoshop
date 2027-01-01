"""Claude's connector: one MCP tool per API call. No logic, no state.

Configuration (environment): AUTOSHOP_URL (e.g. http://homeassistant.local:8100),
AUTOSHOP_KEY (Claude's key). Errors from the API are passed back unchanged.
"""

import json
import os

import httpx
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("autoshop")
PREFIX = "/api/v1"


def call(method: str, path: str, *, params=None, body=None, headers=None, content=None):
    base = os.environ.get("AUTOSHOP_URL", "http://localhost:8100").rstrip("/")
    hdrs = {"Authorization": f"Bearer {os.environ.get('AUTOSHOP_KEY', '')}", **(headers or {})}
    r = httpx.request(
        method,
        base + PREFIX + path,
        params=params,
        json=body,
        content=content,
        headers=hdrs,
        timeout=60,
    )
    try:
        data = r.json()
    except ValueError:
        data = {"error": {"code": "bad_reply", "message": r.text[:500]}}
    return (
        json.dumps(data) if r.status_code < 400 else json.dumps({"status": r.status_code, **data})
    )


@mcp.tool()
def get_shops() -> str:
    """Read the shops and their settings."""
    return call("GET", "/shops")


@mcp.tool()
def start_order(shop_id: int) -> str:
    """Start an order session for one shop. Returns that shop's suggested lines."""
    return call("POST", "/sessions", body={"shop_id": shop_id})


@mcp.tool()
def get_order(session_id: int) -> str:
    """Read an order session: lines, total, warnings."""
    return call("GET", f"/sessions/{session_id}")


@mcp.tool()
def get_order_draft(session_id: int) -> str:
    """Read the lists as they were when the session started."""
    return call("GET", f"/sessions/{session_id}/draft")


@mcp.tool()
def add_line(
    session_id: int,
    product_id: int,
    quantity: float = 1,
    price_p: int | None = None,
    item_id: int | None = None,
    asked: bool = False,
) -> str:
    """Add a product that was not on the list. Prices are pence. asked=true counts a question."""
    return call(
        "POST",
        f"/sessions/{session_id}/lines",
        body={
            "product_id": product_id,
            "quantity": quantity,
            "price_p": price_p,
            "item_id": item_id,
            "asked": asked,
        },
    )


@mcp.tool()
def set_line(
    session_id: int,
    line_id: int,
    product_id: int | None = None,
    quantity: float | None = None,
    price_p: int | None = None,
    state: str | None = None,
    asked: bool = False,
) -> str:
    """Change a line. state is ready, in_basket, unavailable or dropped (dropped = removed)."""
    return call(
        "PATCH",
        f"/sessions/{session_id}/lines/{line_id}",
        body={
            "product_id": product_id,
            "quantity": quantity,
            "price_p": price_p,
            "state": state,
            "asked": asked,
        },
    )


@mcp.tool()
def record_approval(session_id: int, person_id: int, total_p: int) -> str:
    """Record that a person approved the items and total (pence) in the chat."""
    return call(
        "POST", f"/sessions/{session_id}/approve", body={"person_id": person_id, "total_p": total_p}
    )


@mcp.tool()
def submit_order(
    session_id: int,
    bought_on: str,
    total_p: int,
    shop_order_no: str | None = None,
    delivery_p: int = 0,
    discount_p: int = 0,
    idempotency_key: str | None = None,
) -> str:
    """Record the order as placed. Total includes delivery and discount."""
    return call(
        "POST",
        f"/sessions/{session_id}/submit",
        body={
            "shop_order_no": shop_order_no,
            "bought_on": bought_on,
            "total_p": total_p,
            "delivery_p": delivery_p,
            "discount_p": discount_p,
        },
        headers={"Idempotency-Key": idempotency_key} if idempotency_key else None,
    )


@mcp.tool()
def abandon_order(session_id: int) -> str:
    """Close a session without ordering. The shop's list is left as it was."""
    return call("POST", f"/sessions/{session_id}/abandon")


@mcp.tool()
def get_history(
    shop: int | None = None, item: int | None = None, state: str | None = None, after: int = 0
) -> str:
    """List purchases. state=placed lists orders with no final prices yet."""
    params = {
        k: v
        for k, v in dict(shop=shop, item=item, state=state, after=after).items()
        if v is not None
    }
    return call("GET", "/purchases", params=params)


@mcp.tool()
def get_purchase(purchase_id: int) -> str:
    """Read one purchase with its lines."""
    return call("GET", f"/purchases/{purchase_id}")


@mcp.tool()
def record_purchase(
    shop_id: int,
    bought_on: str,
    total_p: int,
    lines: list[dict],
    delivery_p: int = 0,
    discount_p: int = 0,
    accept_difference: bool = False,
    is_one_off: bool = False,
    label: str | None = None,
) -> str:
    """Save shopping done without a session, e.g. a receipt. Each line: name_as_sold, price_p,
    and optionally item_id, product_id, quantity, base_amount. If the lines do not add up the API
    refuses with total_mismatch; send accept_difference=true only after a person accepts it."""
    return call(
        "POST",
        "/purchases",
        body={
            "shop_id": shop_id,
            "bought_on": bought_on,
            "total_p": total_p,
            "lines": lines,
            "delivery_p": delivery_p,
            "discount_p": discount_p,
            "accept_difference": accept_difference,
            "is_one_off": is_one_off,
            "label": label,
        },
    )


@mcp.tool()
def finalise_order(
    purchase_id: int, total_p: int, lines: list[dict] | None = None, receipt_id: int | None = None
) -> str:
    """Record what arrived and what was charged. Lines not mentioned were delivered as ordered.
    Each mentioned line: line_id, result (price_changed, substituted, missing), final_price_p,
    and for substituted: replacement {name_as_sold, quantity, final_price_p}."""
    return call(
        "POST",
        f"/purchases/{purchase_id}/finalise",
        body={"total_p": total_p, "lines": lines or [], "receipt_id": receipt_id},
    )


@mcp.tool()
def get_items(shop: int | None = None, usual: bool | None = None) -> str:
    """Read items with their frequency and next due date."""
    params = {k: v for k, v in dict(shop=shop, usual=usual).items() if v is not None}
    return call("GET", "/items", params=params)


@mcp.tool()
def create_item(
    name: str,
    base_unit: str,
    category: str | None = None,
    preferred_shop_id: int | None = None,
    is_usual: bool = True,
) -> str:
    """Create an item. base_unit is each, g or ml."""
    return call(
        "POST",
        "/items",
        body={
            "name": name,
            "base_unit": base_unit,
            "category": category,
            "preferred_shop_id": preferred_shop_id,
            "is_usual": is_usual,
        },
    )


@mcp.tool()
def change_item(
    item_id: int,
    version: int | None = None,
    name: str | None = None,
    category: str | None = None,
    preferred_shop_id: int | None = None,
    is_usual: bool | None = None,
) -> str:
    """Change an item, for example mark it as not a usual."""
    return call(
        "PATCH",
        f"/items/{item_id}",
        body={
            "version": version,
            "name": name,
            "category": category,
            "preferred_shop_id": preferred_shop_id,
            "is_usual": is_usual,
        },
    )


@mcp.tool()
def get_item_products(item_id: int, shop: int | None = None) -> str:
    """Possible products for an item, default first."""
    return call("GET", f"/items/{item_id}/products", params={"shop": shop} if shop else None)


@mcp.tool()
def add_product(
    shop_id: int, name: str, shop_code: str | None = None, base_amount: float | None = None
) -> str:
    """Add a product found at a shop, with the shop's code if shown. Returns the existing one if known."""
    return call(
        "POST",
        "/products",
        body={"shop_id": shop_id, "name": name, "shop_code": shop_code, "base_amount": base_amount},
    )


@mcp.tool()
def link_product(item_id: int, product_id: int, is_default: bool = False) -> str:
    """Link a product to an item, optionally as its default at that shop."""
    return call("PUT", f"/items/{item_id}/products/{product_id}", body={"is_default": is_default})


@mcp.tool()
def set_frequency(
    item_id: int, days_per_unit: float, usual_amount: float, reason: str, confidence: str = "medium"
) -> str:
    """Set an item's frequency (days one base unit lasts). A reason is required."""
    return call(
        "POST",
        f"/items/{item_id}/frequencies",
        body={
            "days_per_unit": days_per_unit,
            "usual_amount": usual_amount,
            "reason": reason,
            "confidence": confidence,
        },
    )


@mcp.tool()
def import_history(workbook_path: str) -> str:
    """Import the household workbook (.xlsx) from this PC. Safe to repeat."""
    with open(workbook_path, "rb") as f:
        return call("POST", "/imports/history", content=f.read())


if __name__ == "__main__":
    mcp.run()
