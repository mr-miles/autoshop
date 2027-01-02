import base64
import os
from datetime import date

import pytest
from fastapi.testclient import TestClient

from autoshop import api, catalog, db, purchases, receipts, sessions

TODAY = date(2027, 1, 10)
JPEG = b"\xff\xd8\xff" + b"x" * 40
KEY, PERSON = "k" * 40, "p" * 40
H = {"Authorization": f"Bearer {KEY}"}
P = {"Authorization": f"Bearer {PERSON}"}


@pytest.fixture
def c():
    return db.connect()


def shop_id(c, name="Sainsbury's"):
    return c.execute("SELECT id FROM shop WHERE name=?", (name,)).fetchone()[0]


def upload(c, tmp_path, n=0, **details):
    data = JPEG + bytes([n])
    return receipts.upload(c, str(tmp_path), data, "image/jpeg", today=TODAY, **details)


def product(c, s, name="Milk"):
    item = catalog.create_item(c, name.lower(), "each", preferred_shop_id=s)
    pid = catalog.add_product(c, s, name)["id"]
    catalog.link_product(c, item, pid, True)
    return item, pid


PACK = dict(unit_size=1, pack_unit="each")


def test_upload_stores_the_page_and_refuses_repeats_and_fakes(c, tmp_path):
    r = upload(c, tmp_path)
    assert r["state"] == "waiting" and len(r["pages"]) == 1
    assert os.path.exists(tmp_path / r["pages"][0]["file_name"])
    with pytest.raises(db.ApiError) as e:
        upload(c, tmp_path)
    assert e.value.code == "duplicate_receipt" and e.value.details["receipt_id"] == r["id"]
    with pytest.raises(db.ApiError):
        receipts.upload(c, str(tmp_path), b"not a jpeg", "image/jpeg", today=TODAY)
    with pytest.raises(db.ApiError):
        receipts.upload(c, str(tmp_path), JPEG, "text/html", today=TODAY)
    assert len(os.listdir(tmp_path)) == 1  # the refused uploads left nothing behind


def test_replace_add_and_delete_while_waiting(c, tmp_path):
    r = upload(c, tmp_path)
    old = r["pages"][0]["file_name"]
    r = receipts.replace_page(c, str(tmp_path), r["id"], 1, JPEG + b"new", "image/jpeg")
    assert r["pages"][0]["file_name"] != old and not os.path.exists(tmp_path / old)
    r = receipts.add_page(c, str(tmp_path), r["id"], JPEG + b"two", "image/jpeg")
    assert [p["page_no"] for p in r["pages"]] == [1, 2]
    receipts.remove(c, str(tmp_path), r["id"])
    assert os.listdir(tmp_path) == [] and receipts.queue(c)["receipts"] == []


def test_details_are_checked(c, tmp_path):
    r = upload(c, tmp_path)
    s = shop_id(c)
    out = receipts.set_details(
        c, r["id"], today=TODAY, shop_id=s, total_p=1234, receipt_date="2027-01-09"
    )
    assert (out["shop_id"], out["total_p"], out["receipt_date"]) == (s, 1234, "2027-01-09")
    for bad in (dict(receipt_date="next week"), dict(receipt_date="2030-01-01"), dict(total_p=0)):
        with pytest.raises(db.ApiError):
            receipts.set_details(c, r["id"], today=TODAY, **bad)


def test_session_from_a_receipt_needs_the_shop_and_submits_final(c, tmp_path):
    s = shop_id(c, "Riverford")
    item, prod = product(c, s)
    r = upload(c, tmp_path)
    with pytest.raises(db.ApiError) as e:
        sessions.start(c, None, TODAY, receipt_id=r["id"])
    assert e.value.code == "receipt_unread"
    receipts.set_details(c, r["id"], today=TODAY, shop_id=s, total_p=300, receipt_date="2027-01-09")
    sess = sessions.start(c, None, TODAY, receipt_id=r["id"])
    assert sess["lines"] == [] and sess["receipt"]["total_p"] == 300
    with pytest.raises(db.ApiError) as e:  # the receipt is in use
        receipts.remove(c, str(tmp_path), r["id"])
    assert e.value.code == "receipt_in_use"
    sessions.add_line(c, sess["id"], prod, 3, 300, item_id=item, **PACK)
    with pytest.raises(db.ApiError) as e:
        sessions.submit(c, sess["id"], total_p=299, today=TODAY)
    assert e.value.code in ("total_mismatch", "receipt_total_mismatch")
    out = sessions.submit(c, sess["id"], total_p=300, today=TODAY)
    p = purchases.get(c, out["purchase_id"])
    assert (p["state"], p["source"], p["bought_on"], p["final_total_p"]) == (
        "final",
        "receipt",
        "2027-01-09",
        300,
    )
    assert p["lines"][0]["final_price_p"] == 300
    done = receipts.queue(c, "done")["receipts"][0]
    assert done["purchase_id"] == p["id"] and receipts.queue(c)["receipts"] == []


def test_a_receipt_session_does_not_block_an_online_order_for_the_same_shop(c, tmp_path):
    s = shop_id(c)
    r = upload(c, tmp_path)
    receipts.set_details(c, r["id"], today=TODAY, shop_id=s)
    sessions.start(c, None, TODAY, receipt_id=r["id"])
    assert sessions.start(c, s, TODAY)["receipt"] is None
    with pytest.raises(db.ApiError) as e:  # but one session per receipt
        sessions.start(c, None, TODAY, receipt_id=r["id"])
    assert e.value.code == "session_already_open"


def test_an_abandoned_receipt_session_frees_the_receipt(c, tmp_path):
    s = shop_id(c)
    r = upload(c, tmp_path)
    receipts.set_details(c, r["id"], today=TODAY, shop_id=s)
    sess = sessions.start(c, None, TODAY, receipt_id=r["id"])
    sessions.abandon(c, sess["id"])
    receipts.remove(c, str(tmp_path), r["id"])


def _placed(c, tmp_path):
    s = shop_id(c)
    item, prod = product(c, s)
    sess = sessions.start(c, s, TODAY)
    sessions.add_line(c, sess["id"], prod, 1, 400, item_id=item, **PACK)
    out = sessions.submit(c, sess["id"], shop_order_no="Z", bought_on="2027-01-09", total_p=400)
    return out["purchase_id"], s


def test_finalise_needs_a_waiting_receipt_and_fixes_it(c, tmp_path):
    pid, s = _placed(c, tmp_path)
    with pytest.raises(TypeError):
        purchases.finalise(c, pid, total_p=400, today=TODAY)
    r = upload(c, tmp_path, shop_id=s, total_p=400)
    done = purchases.finalise(c, pid, total_p=400, receipt_id=r["id"], today=TODAY)
    assert done["state"] == "final" and done["receipt_id"] == r["id"]
    assert receipts.queue(c, "done")["receipts"][0]["purchase_id"] == pid
    for action in (
        lambda: receipts.remove(c, str(tmp_path), r["id"]),
        lambda: receipts.replace_page(c, str(tmp_path), r["id"], 1, JPEG + b"z", "image/jpeg"),
        lambda: receipts.add_page(c, str(tmp_path), r["id"], JPEG + b"y", "image/jpeg"),
        lambda: receipts.set_details(c, r["id"], today=TODAY, total_p=5),
    ):
        with pytest.raises(db.ApiError) as e:
            action()
        assert e.value.code == "receipt_attached"


def test_finalise_refuses_the_wrong_shop_or_total_unless_accepted(c, tmp_path):
    pid, s = _placed(c, tmp_path)
    other = shop_id(c, "Riverford")
    wrong_shop = upload(c, tmp_path, 1, shop_id=other)
    with pytest.raises(db.ApiError) as e:
        purchases.finalise(c, pid, total_p=400, receipt_id=wrong_shop["id"], today=TODAY)
    assert e.value.code == "receipt_shop_mismatch"
    wrong_total = upload(c, tmp_path, 2, shop_id=s, total_p=450)
    with pytest.raises(db.ApiError) as e:
        purchases.finalise(c, pid, total_p=400, receipt_id=wrong_total["id"], today=TODAY)
    assert e.value.code == "receipt_total_mismatch"
    purchases.finalise(
        c, pid, total_p=400, receipt_id=wrong_total["id"], accept_difference=True, today=TODAY
    )


def test_a_receipt_session_closes_suggestions_bought_in_person(tmp_path):
    from test_sessions import TODAY as DAY
    from test_sessions import world

    c, shop = world()
    sessions.start(c, shop, DAY)  # due items become pending suggestions
    sessions.abandon(c, c.execute("SELECT max(id) FROM order_session").fetchone()[0])
    assert c.execute("SELECT count(*) FROM suggestion WHERE outcome='pending'").fetchone()[0] == 2
    r = receipts.upload(
        c,
        str(tmp_path),
        JPEG,
        "image/jpeg",
        today=DAY,
        shop_id=shop,
        total_p=200,
        receipt_date="2027-01-01",
    )
    sess = sessions.start(c, None, DAY, receipt_id=r["id"])
    assert sess["lines"] == []  # the receipt, not the suggestions, says what was bought
    sessions.add_line(c, sess["id"], 10, 1, 200, item_id=1, **PACK)
    out = sessions.submit(c, sess["id"], total_p=200, today=DAY)
    assert out["state"] == "final" and out["receipt_id"] == r["id"]
    oats = c.execute("SELECT outcome FROM suggestion WHERE item_id=1").fetchall()
    assert "bought_elsewhere" in [o[0] for o in oats]  # a later one may be suggested afresh
    assert c.execute("SELECT outcome FROM suggestion WHERE item_id=2").fetchone()[0] == "pending"


def test_a_receipt_matching_an_earlier_purchase_is_flagged(c, tmp_path):  # RCPT-4b
    pid, s = _placed(c, tmp_path)  # Sainsbury's, 2027-01-09, 400
    r = upload(c, tmp_path, shop_id=s, total_p=400)
    assert r["warnings"] == []  # the date is not known yet
    r = receipts.set_details(c, r["id"], today=TODAY, receipt_date="2027-01-09")
    assert [w["purchase_id"] for w in r["warnings"]] == [pid]
    assert receipts.queue(c)["receipts"][0]["warnings"][0]["code"] == "possible_duplicate"
    sess = sessions.start(c, None, TODAY, receipt_id=r["id"])
    assert "possible_duplicate" in [w["code"] for w in sess["warnings"]]
    other = receipts.set_details(c, r["id"], today=TODAY, total_p=401)  # different total
    assert other["warnings"] == []


@pytest.fixture
def client(tmp_path):
    path = str(tmp_path / "t.db")
    app = api.create_app(
        path,
        KEY,
        today=lambda: date(2027, 1, 10),
        integration_key=PERSON,
        receipts_dir=str(tmp_path / "files"),
    )
    return TestClient(app)


def test_over_http_a_person_uploads_and_claude_reads_and_saves_details(client):
    base = "/api/v1/receipts"
    assert (
        client.post(base, content=JPEG, headers={**H, "Content-Type": "image/jpeg"}).json()[
            "error"
        ]["code"]
        == "person_only"
    )
    up = client.post(base, content=JPEG, headers={**P, "Content-Type": "image/jpeg"})
    assert up.status_code == 201
    rid = up.json()["id"]
    assert client.get(base, headers=P).status_code == 403  # the person key reads nothing else
    page = client.get(f"{base}/{rid}/pages/1", headers=H).json()
    assert page["mime_type"] == "image/jpeg" and base64.b64decode(page["data"]) == JPEG
    assert client.get(f"{base}/{rid}/pages/9", headers=H).status_code == 404
    queue = client.get(base, headers=H).json()["receipts"]
    assert [r["id"] for r in queue] == [rid]
    shop = client.get("/api/v1/shops", headers=H).json()["shops"][0]["id"]
    saved = client.patch(
        f"{base}/{rid}",
        json={"shop_id": shop, "total_p": 850, "receipt_date": "2027-01-09"},
        headers=H,
    )
    assert saved.json()["total_p"] == 850
    started = client.post("/api/v1/sessions", json={"receipt_id": rid}, headers=H)
    assert started.status_code == 201 and started.json()["shop"]["id"] == shop
    assert client.delete(f"{base}/{rid}", headers=P).json()["error"]["code"] == "receipt_in_use"
    paths = client.get("/api/v1/openapi.json").json()["paths"]
    ops = {op["operationId"] for item in paths.values() for op in item.values()}
    assert {"get_receipts", "get_receipt_page", "save_receipt_details"} <= ops
    assert not any(m in paths.get(base, {}) for m in ("post", "delete"))  # uploading is not a tool


def test_a_date_that_is_not_a_date_is_refused_cleanly(client):
    s = client.get("/api/v1/shops", headers=H).json()["shops"][0]["id"]
    sid = client.post("/api/v1/sessions", json={"shop_id": s}, headers=H).json()["id"]
    bad = client.post(
        f"/api/v1/sessions/{sid}/submit",
        json={"bought_on": "next tuesday", "total_p": 0},
        headers=H,
    )
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_date"
