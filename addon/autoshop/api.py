"""HTTP API under /api/v1. Holds no rules: every call goes to a service."""

import hmac
import os
import sqlite3
import tempfile
from collections.abc import Callable
from datetime import date

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import catalog, db, importer, purchases, sessions, suggestions
from .db import ApiError

VERSION = "0.1.12"
MIN_KEY_LEN = 32


class StartSession(BaseModel):
    shop_id: int


class AddLine(BaseModel):
    product_id: int
    quantity: float = 1
    price_p: int | None = None
    item_id: int | None = None
    needed_amount: float | None = None
    unit_size: float | None = None
    pack_unit: str | None = None
    units_per_pack: float | None = None
    version: int | None = None
    asked: bool = False


class PatchLine(BaseModel):
    product_id: int | None = None
    quantity: float | None = None
    price_p: int | None = None
    state: str | None = None
    needed_amount: float | None = None
    unit_size: float | None = None
    pack_unit: str | None = None
    units_per_pack: float | None = None
    version: int | None = None
    asked: bool = False


class LineEdit(BaseModel):
    line_id: int
    product_id: int | None = None
    quantity: float | None = None
    price_p: int | None = None
    state: str | None = None
    needed_amount: float | None = None
    unit_size: float | None = None
    pack_unit: str | None = None
    units_per_pack: float | None = None


class NewLine(BaseModel):
    product_id: int
    quantity: float = 1
    price_p: int | None = None
    item_id: int | None = None
    needed_amount: float | None = None
    unit_size: float | None = None
    pack_unit: str | None = None
    units_per_pack: float | None = None


class EditLines(BaseModel):
    edits: list[LineEdit] = []
    adds: list[NewLine] = []
    version: int | None = None
    asked: bool = False


class Approve(BaseModel):
    person_id: int
    total_p: int
    version: int | None = None
    confirm_amounts: bool = False


class Submit(BaseModel):
    shop_order_no: str | None = None
    bought_on: str
    total_p: int
    delivery_p: int = 0
    discount_p: int = 0


class NewItem(BaseModel):
    name: str
    base_unit: str
    category: str | None = None
    preferred_shop_id: int | None = None
    is_usual: bool = True


class EditItem(BaseModel):
    version: int | None = None
    name: str | None = None
    category: str | None = None
    base_unit: str | None = None
    preferred_shop_id: int | None = None
    is_usual: bool | None = None


class NewProduct(BaseModel):
    shop_id: int
    name: str
    shop_code: str | None = None
    base_amount: float | None = None


class LinkProduct(BaseModel):
    is_default: bool = False


class NewFrequency(BaseModel):
    days_per_unit: float
    usual_amount: float = 1
    reason: str | None = None
    confidence: str = "medium"


class PurchaseLine(BaseModel):
    name_as_sold: str
    item_id: int | None = None
    product_id: int | None = None
    quantity: float = 1
    base_amount: float | None = None
    unit_size: float | None = None
    pack_unit: str | None = None
    units_per_pack: float | None = None
    price_p: int | None = None


class NewPurchase(BaseModel):
    shop_id: int
    bought_on: str
    total_p: int
    lines: list[PurchaseLine]
    delivery_p: int = 0
    discount_p: int = 0
    shop_order_no: str | None = None
    is_one_off: bool = False
    label: str | None = None
    accept_difference: bool = False


class Finalise(BaseModel):
    total_p: int
    lines: list[dict] = []
    receipt_id: int | None = None


# Tool names and descriptions, used as the OpenAPI operationId, summary and description so that
# any OpenAPI-to-MCP bridge presents Claude with the same tools as connector/server.py.
TOOLS = {
    "health": (
        "get_health",
        "Check the add-on is running",
        "Returns status and version. Needs no key.",
    ),
    "shops": ("get_shops", "Read the shops", "Read the shops and their settings."),
    "start_session": (
        "start_order",
        "Start an order for one shop",
        "Start an order session for one shop. Returns that shop's suggested lines, "
        "and any items that are due but have no product at the shop.",
    ),
    "get_session": (
        "get_order",
        "Read an order session",
        "Lines, basket total, warnings. ?detail=summary leaves out the lines and lists the ids "
        "of those without a price or pack; ?only=needs_price or needs_pack returns just those "
        "lines. Use these on long orders.",
    ),
    "get_draft": (
        "get_order_draft",
        "Read the lists as they were at the start",
        "Both lists as they were when the session started.",
    ),
    "add_line": (
        "add_line",
        "Add a product not on the list",
        "Add a product that was on neither list. price_p is pence for the whole line. "
        "needed_amount is what is wanted in base units. quantity is packs; describe the pack with "
        "unit_size + pack_unit (g, kg, ml, cl, l, each) and units_per_pack, e.g. 330, ml, 6. "
        "Set asked=true when a person was asked a question about it.",
    ),
    "patch_line": (
        "set_line",
        "Change a session line",
        "Change a line's product, quantity (packs), pack (unit_size, pack_unit, units_per_pack), "
        "needed_amount, price_p (pence, whole line) or state: ready, in_basket, unavailable or "
        "dropped (dropped means removed). Any change cancels approval.",
    ),
    "approve": (
        "record_approval",
        "Record a person's approval",
        "Record that a person approved the items and total_p (pence) in the chat. The total must "
        "equal the basket total. Refused with amount_check if a line buys under half or over twice "
        "its needed_amount; fix the pack, or send confirm_amounts=true if it is right.",
    ),
    "submit": (
        "submit_order",
        "Record the order as placed",
        "Only after approval. total_p includes delivery_p and less discount_p and must match "
        "the approved total. Send an Idempotency-Key header to make repeats safe.",
    ),
    "edit_lines": (
        "edit_lines",
        "Change and add many lines in one call",
        "Prefer this to set_line/add_line when changing more than one line, for example "
        "recording every price after filling the basket. edits: [{line_id, product_id, quantity, "
        "price_p, state, unit_size, pack_unit, units_per_pack}] (only the fields to change), adds: "
        "[{product_id, quantity, price_p, ...}]. "
        "All are applied or none. Cancels any approval. Send ALL the lines in one call, with "
        "?detail=summary so the reply is short: totals, warnings and the ids of lines still "
        "without a price or pack.",
    ),
    "abandon": (
        "abandon_order",
        "Close a session without ordering",
        "The shop's list is left as it was.",
    ),
    "reopen": (
        "reopen_order",
        "Change an order that is submitted but not finalised",
        "Starts a session holding the order's lines. Edit, get approval and submit_order "
        "again: that updates the same order. Refused once the order is finalised.",
    ),
    "list_purchases": (
        "get_history",
        "List purchases",
        "Filter by shop, item and state. state=placed lists orders with no final prices.",
    ),
    "get_purchase": ("get_purchase", "Read one purchase", "A purchase with its lines."),
    "finalise": (
        "finalise_order",
        "Record what arrived and what was charged",
        "Lines not mentioned were delivered as ordered. A mentioned line has a line_id and "
        "result: price_changed, substituted (with a replacement) or missing.",
    ),
    "items": ("get_items", "Read items", "Items with their frequency and next due date."),
    "new_item": ("create_item", "Create an item", "base_unit is each, g or ml."),
    "edit_item": ("change_item", "Change an item", "For example mark it as not a usual."),
    "item_products": ("get_item_products", "Read an item's products", "Default product first."),
    "new_product": (
        "add_product",
        "Add a product found at a shop",
        "Include the shop's code if it shows one. Returns the existing product if known. Pack "
        "sizes are not kept on the product: record them on the order line.",
    ),
    "link_product": (
        "link_product",
        "Link a product to an item",
        "Optionally as the item's default at that shop.",
    ),
    "new_frequency": (
        "set_frequency",
        "Set an item's frequency",
        "days_per_unit is how many days one base unit lasts. A reason is required.",
    ),
}

# Sent to Claude as the server's instructions by OpenAPI-to-MCP bridges, which cut them at 2,000
# characters. Put the part that matters first. A test keeps this under the limit.
INSTRUCTIONS = """\
Household shopping app: you prepare orders with a person. \
Never place an order, or change a shop basket or account, without the person's say-so. \
Prices are pence; amounts use base units (g, ml, each).

Order workflow:
1. start_order for one shop. Lines are suggested products with a reason and needed_amount. \
needs_product lists due items with no product here: find one on the shop's site, then \
add_product and link_product (is_default=true).
2. Review with the person. Ask only about unclear items; pass asked=true on the next call so \
questions are counted. Use edit_lines for all changed lines in one call (all or none), with ?detail=summary to keep \
replies short; set_line for one. \
state=dropped removes a line (paused until the shop's next order); state=unavailable keeps it \
for next time. add_line adds anything else; needed_amount is what they want, e.g. 12 cans.
3. Fill the basket in the browser. Lines hold what is needed, not the pack: choose the pack on \
the shop's page and record it: quantity (packs), unit_size, pack_unit, units_per_pack (two \
6-packs of 330 ml: 2, 330, ml, 6) and price_p for the whole line. Never guess a pack: read \
it from the listing, and check a prefilled one. amount_check means packs do not match the need.
4. Show the person every item and the total with delivery. Only when they agree in chat, call \
record_approval with that total; never approve for them. Any change cancels approval.
5. The person places the order. Then submit_order with the order number, delivery date, \
delivery_p, discount_p, the same total_p and a unique idempotency-key.
6. abandon_order if they give up. To change a submitted, unfinalised order: reopen_order, \
edit, approve again, submit_order.

After delivery: get_history state=placed lists orders without final prices; read the order \
page, then finalise_order, marking price_changed, substituted or missing lines. \
In-person shopping is recorded by a person, not you: never record an online order that way. Explain error codes \
plainly.
"""


def create_app(
    db_path: str,
    claude_key: str | None = None,
    today: Callable[[], date] = date.today,
    integration_key: str | None = None,
) -> FastAPI:
    key = claude_key or os.environ.get("AUTOSHOP_CLAUDE_KEY", "")
    if len(key) < MIN_KEY_LEN:
        raise ValueError(f"The Claude key must be at least {MIN_KEY_LEN} characters.")
    person_key = integration_key or os.environ.get("AUTOSHOP_INTEGRATION_KEY", "")
    if person_key and (len(person_key) < MIN_KEY_LEN or person_key == key):
        raise ValueError(
            f"The integration key must be at least {MIN_KEY_LEN} characters and differ from "
            "the Claude key."
        )
    db.migrate(db_path)  # QUAL-6: back up, upgrade, or restore
    db.connect(db_path).close()  # create the schema once
    app = FastAPI(
        title="Autoshop",
        version=VERSION,
        description=INSTRUCTIONS,
        openapi_url=None,  # served below, under /api/v1
        docs_url=None,
        redoc_url=None,
    )

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, e: ApiError):
        return JSONResponse(e.body(), status_code=e.status)

    @app.exception_handler(sqlite3.IntegrityError)
    async def _integrity(_: Request, e: sqlite3.IntegrityError):
        return JSONResponse(
            ApiError(400, "invalid_request", f"Rejected by the database: {e}").body(),
            status_code=400,
        )

    def who(authorization: str | None) -> str:
        if not authorization or not authorization.startswith("Bearer "):
            raise ApiError(401, "key_missing", "Send the key as 'Authorization: Bearer <key>'.")
        sent = authorization[7:].encode()
        if hmac.compare_digest(sent, key.encode()):
            return "claude"
        if person_key and hmac.compare_digest(sent, person_key.encode()):
            return "person"
        raise ApiError(401, "key_cancelled", "That key is not accepted.")

    def auth(authorization: str | None = Header(default=None)):
        if who(authorization) != "claude":
            raise ApiError(403, "key_not_allowed", "This key cannot use this request.")

    def person_only(authorization: str | None = Header(default=None)):
        """Things only a real person may do: the integration key, never Claude's."""
        if who(authorization) != "person":
            raise ApiError(
                403,
                "person_only",
                "Only a person can record shopping done without a session. Tell the person "
                "what to record; online orders go through start_order and submit_order.",
            )

    def conn_dep():
        conn = db.connect(db_path)
        try:
            yield conn
        finally:
            conn.close()

    r = "/api/v1"
    guard = [Depends(auth)]

    @app.get(f"{r}/openapi.json", include_in_schema=False)  # like /health: no household data
    def spec():
        return app.openapi()

    @app.get(f"{r}/health")
    def health(conn=Depends(conn_dep)):
        conn.execute("SELECT 1")
        return {"status": "ok", "version": VERSION}

    @app.get(f"{r}/shops", dependencies=guard)
    def shops(conn=Depends(conn_dep)):
        return {"shops": [dict(s) for s in conn.execute("SELECT * FROM shop ORDER BY id")]}

    @app.post(f"{r}/sessions", status_code=201, dependencies=guard)
    def start_session(body: StartSession, conn=Depends(conn_dep)):
        return sessions.start(conn, body.shop_id, today())

    @app.get(f"{r}/sessions/{{sid}}", dependencies=guard)
    def get_session(
        sid: int, detail: str = "full", only: str | None = None, conn=Depends(conn_dep)
    ):
        sessions.check_shape(detail, only)
        return sessions.shape(sessions.view(conn, sid), detail, only)

    @app.get(f"{r}/sessions/{{sid}}/draft", dependencies=guard)
    def get_draft(sid: int, conn=Depends(conn_dep)):
        return sessions.draft(conn, sid)

    @app.post(f"{r}/sessions/{{sid}}/lines", status_code=201, dependencies=guard)
    def add_line(sid: int, body: AddLine, detail: str = "full", conn=Depends(conn_dep)):
        sessions.check_shape(detail)  # refuse a bad detail before changing anything
        return sessions.shape(sessions.add_line(conn, sid, **body.model_dump()), detail)

    @app.patch(f"{r}/sessions/{{sid}}/lines/{{line_id}}", dependencies=guard)
    def patch_line(
        sid: int, line_id: int, body: PatchLine, detail: str = "full", conn=Depends(conn_dep)
    ):
        sessions.check_shape(detail)
        return sessions.shape(sessions.set_line(conn, sid, line_id, **body.model_dump()), detail)

    @app.patch(f"{r}/sessions/{{sid}}/lines", dependencies=guard)
    def edit_lines(sid: int, body: EditLines, detail: str = "full", conn=Depends(conn_dep)):
        sessions.check_shape(detail)
        out = sessions.edit_lines(
            conn,
            sid,
            [e.model_dump(exclude_none=True) for e in body.edits],
            [a.model_dump() for a in body.adds],
            body.version,
            body.asked,
        )
        return sessions.shape(out, detail)

    @app.post(f"{r}/sessions/{{sid}}/approve", dependencies=guard)
    def approve(sid: int, body: Approve, detail: str = "full", conn=Depends(conn_dep)):
        sessions.check_shape(detail)
        if not conn.execute("SELECT 1 FROM person WHERE id=?", (body.person_id,)).fetchone():
            raise ApiError(404, "not_found", f"Person {body.person_id} not found")
        out = sessions.approve(
            conn, sid, body.person_id, body.total_p, body.version, body.confirm_amounts
        )
        return sessions.shape(out, detail)

    @app.post(f"{r}/sessions/{{sid}}/submit", status_code=201, dependencies=guard)
    def submit(
        sid: int,
        body: Submit,
        idempotency_key: str | None = Header(default=None),
        conn=Depends(conn_dep),
    ):
        return sessions.submit(
            conn, sid, today=today(), idempotency_key=idempotency_key, **body.model_dump()
        )

    @app.post(f"{r}/sessions/{{sid}}/abandon", dependencies=guard)
    def abandon(sid: int, conn=Depends(conn_dep)):
        return sessions.abandon(conn, sid)

    @app.post(f"{r}/purchases/{{pid}}/reopen", status_code=201, dependencies=guard)
    def reopen(pid: int, conn=Depends(conn_dep)):
        return sessions.reopen(conn, pid)

    @app.get(f"{r}/purchases", dependencies=guard)
    def list_purchases(
        shop: int | None = None,
        item: int | None = None,
        state: str | None = None,
        after: int = 0,
        conn=Depends(conn_dep),
    ):
        return purchases.list_purchases(conn, shop, item, state, after=after)

    @app.get(f"{r}/purchases/{{pid}}", dependencies=guard)
    def get_purchase(pid: int, conn=Depends(conn_dep)):
        return purchases.get(conn, pid)

    @app.post(
        f"{r}/purchases",
        status_code=201,
        dependencies=[Depends(person_only)],
        include_in_schema=False,  # not a tool: Claude cannot use it
    )
    def new_purchase(body: NewPurchase, conn=Depends(conn_dep)):
        data = body.model_dump()
        return purchases.record(conn, today=today(), source="receipt", **data)

    @app.post(f"{r}/purchases/{{pid}}/finalise", dependencies=guard)
    def finalise(pid: int, body: Finalise, conn=Depends(conn_dep)):
        return purchases.finalise(conn, pid, today=today(), **body.model_dump())

    @app.get(f"{r}/items", dependencies=guard)
    def items(shop: int | None = None, usual: bool | None = None, conn=Depends(conn_dep)):
        return {"items": catalog.list_items(conn, today(), shop, usual)}

    @app.post(f"{r}/items", status_code=201, dependencies=guard)
    def new_item(body: NewItem, conn=Depends(conn_dep)):
        return {"id": catalog.create_item(conn, **body.model_dump())}

    @app.patch(f"{r}/items/{{iid}}", dependencies=guard)
    def edit_item(iid: int, body: EditItem, conn=Depends(conn_dep)):
        return catalog.patch_item(conn, iid, **body.model_dump())

    @app.get(f"{r}/items/{{iid}}/products", dependencies=guard)
    def item_products(iid: int, shop: int | None = None, conn=Depends(conn_dep)):
        return {"products": catalog.item_products(conn, iid, shop)}

    @app.post(f"{r}/products", dependencies=guard)
    def new_product(body: NewProduct, conn=Depends(conn_dep)):
        return catalog.add_product(conn, **body.model_dump())

    @app.put(f"{r}/items/{{iid}}/products/{{pid}}", dependencies=guard)
    def link_product(iid: int, pid: int, body: LinkProduct | None = None, conn=Depends(conn_dep)):
        catalog.link_product(conn, iid, pid, body.is_default if body else False)
        return {"products": catalog.item_products(conn, iid)}

    @app.post(f"{r}/items/{{iid}}/frequencies", status_code=201, dependencies=guard)
    def new_frequency(iid: int, body: NewFrequency, conn=Depends(conn_dep)):
        fid = catalog.set_item_frequency(conn, iid, today=today(), **body.model_dump())
        return {"id": fid, "current": dict(suggestions.current_frequency(conn, iid))}

    @app.post(f"{r}/imports/history", dependencies=guard, include_in_schema=False)
    async def import_history(request: Request, conn=Depends(conn_dep)):
        """Body: the household workbook (.xlsx), sent as raw bytes."""
        data = await request.body()
        if not data:
            raise ApiError(400, "invalid_request", "Send the .xlsx file as the request body.")
        with tempfile.NamedTemporaryFile(suffix=".xlsx") as f:
            f.write(data)
            f.flush()
            return importer.load(conn, f.name, today=today())

    for route in app.routes:
        if route.name in TOOLS:
            route.operation_id, route.summary = TOOLS[route.name][:2]
            route.description = TOOLS[route.name][2]
    return app
