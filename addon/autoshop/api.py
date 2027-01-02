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

from . import catalog, db, importer, purchases, receipts, sessions, suggestions
from .db import ApiError

VERSION = "0.1.15"
MIN_KEY_LEN = 32


class StartSession(BaseModel):
    shop_id: int | None = None
    receipt_id: int | None = None


class ReceiptDetails(BaseModel):
    shop_id: int | None = None
    total_p: int | None = None
    receipt_date: str | None = None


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


class Submit(BaseModel):
    shop_order_no: str | None = None
    bought_on: str | None = None
    total_p: int
    delivery_p: int = 0
    discount_p: int = 0
    confirm_amounts: bool = False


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
    receipt_id: int
    lines: list[dict] = []
    accept_difference: bool = False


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
        "and any items that are due but have no product at the shop. To record shopping done in "
        "person instead, send receipt_id of a waiting receipt (its shop must be saved): the "
        "session starts empty, and submit_order then saves a final purchase with that receipt.",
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
        "dropped (dropped means removed).",
    ),
    "submit": (
        "submit_order",
        "Record the order as placed",
        "Call once the person has agreed and placed the order. For a session started from a "
        "receipt, the order number is not needed, bought_on defaults to the receipt's date, "
        "total_p must equal the receipt's and the purchase is saved as final. total_p is the lines plus "
        "delivery_p less discount_p. Refused with price_missing, pack_missing, amount_check (a "
        "line buys under half or over twice its needed_amount: fix it, or send "
        "confirm_amounts=true if right) or total_mismatch. Send an Idempotency-Key header to make "
        "repeats safe.",
    ),
    "edit_lines": (
        "edit_lines",
        "Change and add many lines in one call",
        "Prefer this to set_line/add_line when changing more than one line, for example "
        "recording every price after filling the basket. edits: [{line_id, product_id, quantity, "
        "price_p, state, unit_size, pack_unit, units_per_pack}] (only the fields to change), adds: "
        "[{product_id, quantity, price_p, ...}]. "
        "All are applied or none. Send ALL the lines in one call, with "
        "?detail=summary so the reply is short: totals, warnings and the ids of lines still "
        "without a price or pack.",
    ),
    "list_receipts": (
        "get_receipts",
        "List receipts waiting to be used",
        "Receipts a person uploaded that are not yet attached to a purchase, each with its "
        "pages, the shop, total_p and receipt_date read so far, and a possible_duplicate warning if they match an earlier purchase. state=done lists attached ones.",
    ),
    "get_receipt_page": (
        "get_receipt_page",
        "Read one page of a receipt",
        "Returns the page as base64 data with its mime_type (image or PDF). A bridge set to save "
        "media writes it to a file and gives you the path: open that file to read the receipt.",
    ),
    "patch_receipt": (
        "save_receipt_details",
        "Save what a receipt shows",
        "After reading the receipt the person showed you: shop_id, total_p (pence) and "
        "receipt_date (YYYY-MM-DD). Only the fields sent change. Refused once it is attached.",
    ),
    "abandon": (
        "abandon_order",
        "Close a session without ordering",
        "The shop's list is left as it was.",
    ),
    "reopen": (
        "reopen_order",
        "Change an order that is submitted but not finalised",
        "Starts a session holding the order's lines. Edit, then submit_order "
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
        "Needs receipt_id: a waiting receipt from get_receipts for this shop, which is then "
        "attached for good. Its total_p must match unless accept_difference=true. "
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
questions are counted. edit_lines changes many lines in one call (all or none): use \
?detail=summary for short replies; set_line for one. state=dropped removes a line (paused until \
the shop's next order); unavailable keeps it for next time. add_line adds anything else.
3. Fill the basket in the browser. Lines hold the need (needed_amount, e.g. 12 cans), not the \
pack: read the pack from the shop's listing, never guess: quantity (packs), unit_size, \
pack_unit, units_per_pack (two 6-packs of 330 ml: 2, 330, ml, 6), price_p for the whole line. \
amount_check means packs do not match the need.
4. Show the person every item and the total with delivery. Continue only when they agree.
5. The person places the order. Then submit_order: order number, delivery date, delivery_p, \
discount_p, the same total_p, a unique idempotency-key. Refusals list the lines to fix.
6. abandon_order if they give up. reopen_order changes an unfinalised order.

Receipts (a person uploads them): get_receipts lists those waiting. get_receipt_page gives a \
page as a file to open; read it, then save_receipt_details (shop_id, total_p, receipt_date). Shopping in person: \
start_order with receipt_id, add lines, submit_order (saved as final). After delivery, read \
the order page, then finalise_order with a receipt_id; mark price_changed, substituted or \
missing lines. Attached receipts cannot change. Explain error codes plainly.
"""


def create_app(
    db_path: str,
    claude_key: str | None = None,
    today: Callable[[], date] = date.today,
    integration_key: str | None = None,
    receipts_dir: str | None = None,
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
    receipts_root = (
        receipts_dir
        or os.environ.get("AUTOSHOP_RECEIPTS")
        or os.path.join(os.path.dirname(os.path.abspath(db_path)), "receipts")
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
                "Only a person can do this. Tell the person what is needed; orders go through "
                "start_order and submit_order.",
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
        return sessions.start(conn, body.shop_id, today(), receipt_id=body.receipt_id)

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

    @app.get(f"{r}/receipts", dependencies=guard)
    def list_receipts(state: str = "waiting", conn=Depends(conn_dep)):
        return receipts.queue(conn, state)

    @app.get(f"{r}/receipts/{{rid}}/pages/{{page_no}}", dependencies=guard)
    def get_receipt_page(rid: int, page_no: int, conn=Depends(conn_dep)):
        return receipts.read_page(conn, receipts_root, rid, page_no)

    @app.patch(f"{r}/receipts/{{rid}}", dependencies=guard)
    def patch_receipt(rid: int, body: ReceiptDetails, conn=Depends(conn_dep)):
        return receipts.set_details(conn, rid, today=today(), **body.model_dump())

    # Uploading, replacing and deleting are for a person (the integration key), not Claude.
    # The body is the file itself; Content-Type says which kind.
    @app.post(
        f"{r}/receipts",
        status_code=201,
        dependencies=[Depends(person_only)],
        include_in_schema=False,
    )
    async def upload_receipt(
        request: Request,
        shop_id: int | None = None,
        total_p: int | None = None,
        receipt_date: str | None = None,
        conn=Depends(conn_dep),
    ):
        return receipts.upload(
            conn,
            receipts_root,
            await request.body(),
            request.headers.get("content-type"),
            today=today(),
            shop_id=shop_id,
            total_p=total_p,
            receipt_date=receipt_date,
        )

    @app.post(
        f"{r}/receipts/{{rid}}/pages",
        status_code=201,
        dependencies=[Depends(person_only)],
        include_in_schema=False,
    )
    async def add_receipt_page(rid: int, request: Request, conn=Depends(conn_dep)):
        return receipts.add_page(
            conn, receipts_root, rid, await request.body(), request.headers.get("content-type")
        )

    @app.put(
        f"{r}/receipts/{{rid}}/pages/{{page_no}}",
        dependencies=[Depends(person_only)],
        include_in_schema=False,
    )
    async def replace_receipt_page(
        rid: int, page_no: int, request: Request, conn=Depends(conn_dep)
    ):
        return receipts.replace_page(
            conn,
            receipts_root,
            rid,
            page_no,
            await request.body(),
            request.headers.get("content-type"),
        )

    @app.delete(
        f"{r}/receipts/{{rid}}", dependencies=[Depends(person_only)], include_in_schema=False
    )
    def delete_receipt(rid: int, conn=Depends(conn_dep)):
        return receipts.remove(conn, receipts_root, rid)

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
