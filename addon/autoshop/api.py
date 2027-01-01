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

VERSION = "0.1.0"
MIN_KEY_LEN = 32


class StartSession(BaseModel):
    shop_id: int


class AddLine(BaseModel):
    product_id: int
    quantity: float = 1
    price_p: int | None = None
    item_id: int | None = None
    version: int | None = None
    asked: bool = False


class PatchLine(BaseModel):
    product_id: int | None = None
    quantity: float | None = None
    price_p: int | None = None
    state: str | None = None
    version: int | None = None
    asked: bool = False


class Approve(BaseModel):
    person_id: int
    total_p: int
    version: int | None = None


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


def create_app(
    db_path: str, claude_key: str | None = None, today: Callable[[], date] = date.today
) -> FastAPI:
    key = claude_key or os.environ.get("AUTOSHOP_CLAUDE_KEY", "")
    if len(key) < MIN_KEY_LEN:
        raise ValueError(f"The Claude key must be at least {MIN_KEY_LEN} characters.")
    db.migrate(db_path)  # QUAL-6: back up, upgrade, or restore
    db.connect(db_path).close()  # create the schema once
    app = FastAPI(title="Autoshop", version=VERSION)

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, e: ApiError):
        return JSONResponse(e.body(), status_code=e.status)

    @app.exception_handler(sqlite3.IntegrityError)
    async def _integrity(_: Request, e: sqlite3.IntegrityError):
        return JSONResponse(
            ApiError(400, "invalid_request", f"Rejected by the database: {e}").body(),
            status_code=400,
        )

    def auth(authorization: str | None = Header(default=None)):
        if not authorization or not authorization.startswith("Bearer "):
            raise ApiError(401, "key_missing", "Send the key as 'Authorization: Bearer <key>'.")
        if not hmac.compare_digest(authorization[7:].encode(), key.encode()):
            raise ApiError(401, "key_cancelled", "That key is not accepted.")

    def conn_dep():
        conn = db.connect(db_path)
        try:
            yield conn
        finally:
            conn.close()

    r = "/api/v1"
    guard = [Depends(auth)]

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
    def get_session(sid: int, conn=Depends(conn_dep)):
        return sessions.view(conn, sid)

    @app.get(f"{r}/sessions/{{sid}}/draft", dependencies=guard)
    def get_draft(sid: int, conn=Depends(conn_dep)):
        return sessions.draft(conn, sid)

    @app.post(f"{r}/sessions/{{sid}}/lines", status_code=201, dependencies=guard)
    def add_line(sid: int, body: AddLine, conn=Depends(conn_dep)):
        return sessions.add_line(conn, sid, **body.model_dump())

    @app.patch(f"{r}/sessions/{{sid}}/lines/{{line_id}}", dependencies=guard)
    def patch_line(sid: int, line_id: int, body: PatchLine, conn=Depends(conn_dep)):
        return sessions.set_line(conn, sid, line_id, **body.model_dump())

    @app.post(f"{r}/sessions/{{sid}}/approve", dependencies=guard)
    def approve(sid: int, body: Approve, conn=Depends(conn_dep)):
        if not conn.execute("SELECT 1 FROM person WHERE id=?", (body.person_id,)).fetchone():
            raise ApiError(404, "not_found", f"Person {body.person_id} not found")
        return sessions.approve(conn, sid, body.person_id, body.total_p, body.version)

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

    @app.post(f"{r}/purchases", status_code=201, dependencies=guard)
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
    def link_product(iid: int, pid: int, body: LinkProduct, conn=Depends(conn_dep)):
        catalog.link_product(conn, iid, pid, body.is_default)
        return {"products": catalog.item_products(conn, iid)}

    @app.post(f"{r}/items/{{iid}}/frequencies", status_code=201, dependencies=guard)
    def new_frequency(iid: int, body: NewFrequency, conn=Depends(conn_dep)):
        fid = catalog.set_item_frequency(conn, iid, today=today(), **body.model_dump())
        return {"id": fid, "current": dict(suggestions.current_frequency(conn, iid))}

    @app.post(f"{r}/imports/history", dependencies=guard)
    async def import_history(request: Request, conn=Depends(conn_dep)):
        """Body: the household workbook (.xlsx), sent as raw bytes."""
        data = await request.body()
        if not data:
            raise ApiError(400, "invalid_request", "Send the .xlsx file as the request body.")
        with tempfile.NamedTemporaryFile(suffix=".xlsx") as f:
            f.write(data)
            f.flush()
            return importer.load(conn, f.name, today=today())

    return app
