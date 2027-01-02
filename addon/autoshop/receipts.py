"""Receipts (RCPT-*): pages kept on disk, details read by Claude, and at most one purchase.

A receipt is 'waiting' until it is attached to a purchase, then 'done'. Only a waiting receipt can
be changed, replaced or deleted: once attached it is the record of what was paid.
"""

import hashlib
import os
from datetime import timedelta

from . import db
from .db import ApiError

# content type -> (file extension, the bytes a genuine file starts with)
TYPES = {
    "image/jpeg": (".jpg", b"\xff\xd8\xff"),
    "image/png": (".png", b"\x89PNG"),
    "application/pdf": (".pdf", b"%PDF"),
}
MAX_BYTES = 15_000_000


def _row(conn, rid):
    r = conn.execute("SELECT * FROM receipt WHERE id=?", (rid,)).fetchone()
    if not r:
        raise ApiError(404, "not_found", f"Receipt {rid} not found")
    return r


def possible_duplicates(conn, r):
    """RCPT-4b: earlier purchases with this receipt's shop, date and total. Only a warning: two
    genuine shops can match. Nothing to check until all three are known."""
    if r["state"] != "waiting" or None in (r["shop_id"], r["receipt_date"], r["total_p"]):
        return []
    return [
        {
            "code": "possible_duplicate",
            "purchase_id": p["id"],
            "message": "A purchase from this shop has the same date and total.",
        }
        for p in conn.execute(
            "SELECT id FROM purchase WHERE shop_id=? AND bought_on=? AND state!='cancelled' "
            "AND COALESCE(final_total_p, checkout_total_p)=? ORDER BY id",
            (r["shop_id"], r["receipt_date"], r["total_p"]),
        )
    ]


def view(conn, rid):
    r = _row(conn, rid)
    pages = conn.execute(
        "SELECT page_no, file_name FROM receipt_page WHERE receipt_id=? ORDER BY page_no", (rid,)
    ).fetchall()
    live = conn.execute(
        "SELECT id FROM order_session WHERE receipt_id=? AND state='open'", (rid,)
    ).fetchone()
    return {
        "id": r["id"],
        "state": r["state"],
        "uploaded_at": r["uploaded_at"],
        "pages": [dict(p) for p in pages],
        "shop_id": r["shop_id"],
        "total_p": r["total_p"],
        "receipt_date": r["receipt_date"],
        "purchase_id": r["for_purchase_id"],
        "session_id": live["id"] if live else None,
        "warnings": possible_duplicates(conn, r),
    }


def queue(conn, state="waiting"):
    if state not in ("waiting", "done"):
        raise ApiError(400, "invalid_request", "state must be waiting or done.")
    ids = conn.execute("SELECT id FROM receipt WHERE state=? ORDER BY id", (state,)).fetchall()
    return {"receipts": [view(conn, r["id"]) for r in ids]}


def waiting(conn, rid):
    """The receipt, if it can still be used or changed."""
    r = _row(conn, rid)
    if r["state"] != "waiting":
        raise ApiError(
            409,
            "receipt_attached",
            "That receipt is attached to a purchase, so it can no longer be changed.",
            {"purchase_id": r["for_purchase_id"]},
        )
    return r


def _unused(conn, rid):
    live = conn.execute(
        "SELECT id FROM order_session WHERE receipt_id=? AND state='open'", (rid,)
    ).fetchone()
    if live:
        raise ApiError(
            409,
            "receipt_in_use",
            "A session was started from this receipt. Submit or abandon it first.",
            {"session_id": live["id"]},
        )


def _check_file(data, content_type):
    kind = (content_type or "").split(";")[0].strip().lower()
    if kind not in TYPES:
        raise ApiError(
            400, "invalid_request", "Send a JPEG, PNG or PDF, with its Content-Type header."
        )
    if not data or len(data) > MAX_BYTES:
        raise ApiError(400, "invalid_request", "The file is empty or over 15 MB.")
    ext, magic = TYPES[kind]
    if not data.startswith(magic):
        raise ApiError(400, "invalid_request", f"That is not a genuine {kind} file.")
    return ext


def _write(root, rid, page_no, ext, data):
    digest = hashlib.sha256(data).hexdigest()
    os.makedirs(root, exist_ok=True)
    name = f"{rid}-{page_no}-{digest[:10]}{ext}"
    with open(os.path.join(root, name), "wb") as f:
        f.write(data)
    return name, digest


def _drop_file(root, name):
    try:
        os.remove(os.path.join(root, name))
    except FileNotFoundError:
        pass


def _unique(conn, digest):
    dup = conn.execute("SELECT receipt_id FROM receipt_page WHERE sha256=?", (digest,)).fetchone()
    if dup:
        raise ApiError(
            409,
            "duplicate_receipt",
            "That page has been uploaded before.",
            {"receipt_id": dup["receipt_id"]},
        )


def _details(conn, shop_id, total_p, receipt_date, today):
    if shop_id is not None:
        if not conn.execute("SELECT 1 FROM shop WHERE id=?", (shop_id,)).fetchone():
            raise ApiError(404, "not_found", f"Shop {shop_id} not found")
    if total_p is not None and total_p <= 0:
        raise ApiError(400, "invalid_request", "total_p must be more than zero (pence).")
    if receipt_date is not None:
        d = db.check_date(receipt_date, "receipt_date")
        if d > today + timedelta(days=1):
            raise ApiError(400, "invalid_date", "A receipt cannot be dated in the future.")


def upload(
    conn,
    root,
    data,
    content_type,
    *,
    today,
    shop_id=None,
    total_p=None,
    receipt_date=None,
    person_id=None,
):
    """A new receipt with its first page. The details are optional: Claude can read them later."""
    ext = _check_file(data, content_type)
    _details(conn, shop_id, total_p, receipt_date, today)
    name = None
    try:
        with db.tx(conn):
            name, digest = _write(root, 0, 1, ext, data)  # renamed below, once the id is known
            _unique(conn, digest)
            cur = conn.execute(
                "INSERT INTO receipt(uploaded_by,uploaded_at,state,shop_id,total_p,receipt_date) "
                "VALUES (?,?,'waiting',?,?,?)",
                (person_id, db.now(), shop_id, total_p, receipt_date),
            )
            rid = cur.lastrowid
            final = f"{rid}-1-{digest[:10]}{ext}"
            os.replace(os.path.join(root, name), os.path.join(root, final))
            name = final
            conn.execute(
                "INSERT INTO receipt_page(receipt_id,page_no,file_name,sha256) VALUES (?,?,?,?)",
                (rid, 1, final, digest),
            )
            db.log(
                conn,
                actor="person",
                person_id=person_id,
                phase="history",
                kind="uploaded",
                record_type="receipt",
                record_id=rid,
            )
    except Exception:
        if name:
            _drop_file(root, name)
        raise
    return view(conn, rid)


def add_page(conn, root, rid, data, content_type, *, person_id=None):
    waiting(conn, rid)
    _unused(conn, rid)
    ext = _check_file(data, content_type)
    name = None
    try:
        with db.tx(conn):
            n = conn.execute(
                "SELECT COALESCE(MAX(page_no),0)+1 FROM receipt_page WHERE receipt_id=?", (rid,)
            ).fetchone()[0]
            name, digest = _write(root, rid, n, ext, data)
            _unique(conn, digest)
            conn.execute(
                "INSERT INTO receipt_page(receipt_id,page_no,file_name,sha256) VALUES (?,?,?,?)",
                (rid, n, name, digest),
            )
            db.log(
                conn,
                actor="person",
                person_id=person_id,
                phase="history",
                kind="page_added",
                record_type="receipt",
                record_id=rid,
                after={"page_no": n},
            )
    except Exception:
        if name:
            _drop_file(root, name)
        raise
    return view(conn, rid)


def replace_page(conn, root, rid, page_no, data, content_type, *, person_id=None):
    waiting(conn, rid)
    _unused(conn, rid)
    old = conn.execute(
        "SELECT file_name FROM receipt_page WHERE receipt_id=? AND page_no=?", (rid, page_no)
    ).fetchone()
    if not old:
        raise ApiError(404, "not_found", f"Receipt {rid} has no page {page_no}")
    ext = _check_file(data, content_type)
    name = None
    try:
        with db.tx(conn):
            name, digest = _write(root, rid, page_no, ext, data)
            conn.execute(
                "DELETE FROM receipt_page WHERE receipt_id=? AND page_no=?", (rid, page_no)
            )
            _unique(conn, digest)
            conn.execute(
                "INSERT INTO receipt_page(receipt_id,page_no,file_name,sha256) VALUES (?,?,?,?)",
                (rid, page_no, name, digest),
            )
            db.log(
                conn,
                actor="person",
                person_id=person_id,
                phase="history",
                kind="page_replaced",
                record_type="receipt",
                record_id=rid,
                after={"page_no": page_no},
            )
    except Exception:
        if name and name != old["file_name"]:
            _drop_file(root, name)
        raise
    if name != old["file_name"]:
        _drop_file(root, old["file_name"])
    return view(conn, rid)


def remove(conn, root, rid, *, person_id=None):
    waiting(conn, rid)
    _unused(conn, rid)
    files = [
        p["file_name"]
        for p in conn.execute("SELECT file_name FROM receipt_page WHERE receipt_id=?", (rid,))
    ]
    with db.tx(conn):
        conn.execute("UPDATE order_session SET receipt_id=NULL WHERE receipt_id=?", (rid,))
        conn.execute("DELETE FROM receipt_page WHERE receipt_id=?", (rid,))
        conn.execute("DELETE FROM receipt WHERE id=?", (rid,))
        db.log(
            conn,
            actor="person",
            person_id=person_id,
            phase="history",
            kind="removed",
            record_type="receipt",
            record_id=rid,
        )
    for f in files:
        _drop_file(root, f)
    return {"removed": rid}


def read_page(conn, root, rid, page_no):
    """One page as base64 with its mime type: a bridge set to save media writes it to a file."""
    import base64

    row = conn.execute(
        "SELECT file_name FROM receipt_page WHERE receipt_id=? AND page_no=?", (rid, page_no)
    ).fetchone()
    if not row:
        raise ApiError(404, "not_found", f"Receipt {rid} has no page {page_no}")
    ext = os.path.splitext(row["file_name"])[1]
    mime = next(k for k, (e, _) in TYPES.items() if e == ext)
    with open(os.path.join(root, row["file_name"]), "rb") as f:
        data = base64.b64encode(f.read()).decode()
    return {"receipt_id": rid, "page_no": page_no, "mime_type": mime, "data": data}


def set_details(conn, rid, *, today, shop_id=None, total_p=None, receipt_date=None):
    """What was read from the receipt's pages. Only the fields sent are changed."""
    waiting(conn, rid)
    _details(conn, shop_id, total_p, receipt_date, today)
    with db.tx(conn):
        for col, val in (
            ("shop_id", shop_id),
            ("total_p", total_p),
            ("receipt_date", receipt_date),
        ):
            if val is not None:
                conn.execute(f"UPDATE receipt SET {col}=? WHERE id=?", (val, rid))  # noqa: S608
        db.log(
            conn,
            actor="claude",
            phase="history",
            kind="read",
            record_type="receipt",
            record_id=rid,
            after={"shop_id": shop_id, "total_p": total_p, "receipt_date": receipt_date},
        )
    return view(conn, rid)


def attach(conn, rid, purchase_id, *, shop_id, total_p, accept_difference=False):
    """Fix a waiting receipt to a purchase. Its shop and total must agree with the purchase."""
    check_before_attach(
        conn, rid, shop_id=shop_id, total_p=total_p, accept_difference=accept_difference
    )
    conn.execute(
        "UPDATE receipt SET for_purchase_id=?, state='done', shop_id=COALESCE(shop_id,?), "
        "total_p=COALESCE(total_p,?) WHERE id=?",
        (purchase_id, shop_id, total_p, rid),
    )
    conn.execute("UPDATE purchase SET receipt_id=? WHERE id=?", (rid, purchase_id))


def check_before_attach(conn, rid, *, shop_id, total_p, accept_difference=False):
    """The same checks as attach, before anything is written."""
    r = waiting(conn, rid)
    if r["shop_id"] is not None and r["shop_id"] != shop_id:
        raise ApiError(
            409,
            "receipt_shop_mismatch",
            "That receipt is from another shop.",
            {"receipt_shop_id": r["shop_id"], "shop_id": shop_id},
        )
    if r["total_p"] is not None and r["total_p"] != total_p and not accept_difference:
        raise ApiError(
            409,
            "receipt_total_mismatch",
            "The total does not match the receipt's.",
            {
                "receipt_total_p": r["total_p"],
                "total_p": total_p,
                "difference_p": total_p - r["total_p"],
            },
        )
    return r
