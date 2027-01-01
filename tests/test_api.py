from datetime import date

import pytest
from fastapi.testclient import TestClient

from autoshop import api, db

KEY = "k" * 40
H = {"Authorization": f"Bearer {KEY}"}


PERSON = "p" * 40


@pytest.fixture
def client(tmp_path):
    path = str(tmp_path / "t.db")
    app = api.create_app(path, KEY, today=lambda: date(2027, 1, 1), integration_key=PERSON)
    conn = db.connect(path)
    conn.execute("INSERT INTO person(id,name) VALUES (1,'Miles')")
    conn.close()
    return TestClient(app)


def test_health_needs_no_key_but_data_does(client):
    assert client.get("/api/v1/health").json()["status"] == "ok"
    assert client.get("/api/v1/shops").json()["error"]["code"] == "key_missing"
    bad = client.get("/api/v1/shops", headers={"Authorization": "Bearer nope"})
    assert bad.status_code == 401 and bad.json()["error"]["code"] == "key_cancelled"


def test_short_key_refused(tmp_path):
    with pytest.raises(ValueError):
        api.create_app(str(tmp_path / "x.db"), "short")


def test_full_order_cycle_over_http(client):
    s = client.get("/api/v1/shops", headers=H).json()["shops"][0]["id"]
    item = client.post(
        "/api/v1/items",
        headers=H,
        json={"name": "oats", "base_unit": "each", "preferred_shop_id": s},
    ).json()["id"]
    prod = client.post(
        "/api/v1/products", headers=H, json={"shop_id": s, "name": "Oats 1kg", "base_amount": 1}
    ).json()["id"]
    assert (
        client.put(
            f"/api/v1/items/{item}/products/{prod}", headers=H, json={"is_default": True}
        ).status_code
        == 200
    )
    no_reason = client.post(
        f"/api/v1/items/{item}/frequencies", headers=H, json={"days_per_unit": 7}
    )
    assert no_reason.status_code == 400 and no_reason.json()["error"]["code"] == "reason_required"
    assert (
        client.post(
            f"/api/v1/items/{item}/frequencies",
            headers=H,
            json={"days_per_unit": 7, "reason": "weekly"},
        ).status_code
        == 201
    )

    sess = client.post("/api/v1/sessions", headers=H, json={"shop_id": s})
    assert sess.status_code == 201
    sess = sess.json()
    assert len(sess["lines"]) == 1  # never bought, has a frequency -> suggested
    again = client.post("/api/v1/sessions", headers=H, json={"shop_id": s})
    assert again.status_code == 409 and again.json()["error"]["code"] == "session_already_open"

    line = sess["lines"][0]["id"]
    url = f"/api/v1/sessions/{sess['id']}/lines/{line}"
    client.patch(url, headers=H, json={"price_p": 350})
    need_pack = client.post(
        f"/api/v1/sessions/{sess['id']}/approve", headers=H, json={"person_id": 1, "total_p": 350}
    )  # the product's own old size is not trusted: the pack must be stated
    assert need_pack.status_code == 409 and need_pack.json()["error"]["code"] == "pack_missing"
    client.patch(url, headers=H, json={"unit_size": 1, "pack_unit": "each"})
    sub = {"shop_order_no": "N1", "bought_on": "2027-01-03", "total_p": 350}
    r = client.post(
        f"/api/v1/sessions/{sess['id']}/submit", headers={**H, "Idempotency-Key": "a"}, json=sub
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_approved"
    assert (
        client.post(
            f"/api/v1/sessions/{sess['id']}/approve",
            headers=H,
            json={"person_id": 1, "total_p": 350},
        ).status_code
        == 200
    )
    r1 = client.post(
        f"/api/v1/sessions/{sess['id']}/submit", headers={**H, "Idempotency-Key": "a"}, json=sub
    )
    r2 = client.post(
        f"/api/v1/sessions/{sess['id']}/submit", headers={**H, "Idempotency-Key": "a"}, json=sub
    )
    assert r1.status_code == 201 and r1.json() == r2.json()
    purchases = client.get("/api/v1/purchases?state=placed", headers=H).json()["purchases"]
    assert len(purchases) == 1 and purchases[0]["checkout_total_p"] == 350


def test_unknown_person_cannot_approve(client):
    s = client.get("/api/v1/shops", headers=H).json()["shops"][0]["id"]
    sess = client.post("/api/v1/sessions", headers=H, json={"shop_id": s}).json()
    r = client.post(
        f"/api/v1/sessions/{sess['id']}/approve", headers=H, json={"person_id": 99, "total_p": 0}
    )
    assert r.status_code == 404


def test_import_over_http(client):
    import os

    path = os.environ.get("AUTOSHOP_SAMPLE_XLSX", "data/grocery-usuals-and-orders.xlsx")
    if not os.path.exists(path):
        pytest.skip("household workbook not present")
    with open(path, "rb") as f:
        r = client.post("/api/v1/imports/history", headers=H, content=f.read())
    assert r.status_code == 200 and r.json()["orders_imported"] == 31
    assert client.post("/api/v1/imports/history", headers=H, content=b"").status_code == 400


def test_spec_is_public_and_names_every_tool(client):
    assert client.get("/docs").status_code == 404
    spec = client.get("/api/v1/openapi.json").json()  # public, like /health
    ops = {
        op["operationId"]: (method, path)
        for path, item in spec["paths"].items()
        for method, op in item.items()
    }
    assert len(ops) == sum(len(v) for v in spec["paths"].values())  # unique
    expected = {
        "start_order",
        "get_order",
        "add_line",
        "set_line",
        "record_approval",
        "submit_order",
        "abandon_order",
        "get_history",
        "finalise_order",
        "get_items",
        "add_product",
        "link_product",
        "set_frequency",
    }
    assert expected <= set(ops)
    assert "import_history" not in ops and "/api/v1/imports/history" not in spec["paths"]
    for item in spec["paths"].values():
        for op in item.values():
            assert op["summary"] and op["description"]


def test_instructions_fit_the_bridge_limit_and_name_real_tools(client):
    import re

    assert len(api.INSTRUCTIONS) <= 2000
    spec = client.get("/api/v1/openapi.json").json()
    assert spec["info"]["description"] == api.INSTRUCTIONS
    ids = {op["operationId"] for item in spec["paths"].values() for op in item.values()}
    named = set(re.findall(r"\b([a-z]+(?:_[a-z]+)+)\b", api.INSTRUCTIONS))
    args = {
        "needs_product",
        "total_mismatch",
        "price_changed",
        "is_default",
        "price_p",
        "total_p",
        "delivery_p",
        "discount_p",
        "accept_difference",
        "needed_amount",
        "unit_size",
        "pack_unit",
        "units_per_pack",
        "amount_check",
        "confirm_amounts",
    }
    unknown = {n for n in named if n not in ids and n not in args and not n.startswith("state")}
    assert not unknown, unknown


def test_link_product_body_is_optional(client):
    s = client.get("/api/v1/shops", headers=H).json()["shops"][0]["id"]
    item = client.post(
        "/api/v1/items", headers=H, json={"name": "oats", "base_unit": "each"}
    ).json()["id"]
    prod = client.post(
        "/api/v1/products", headers=H, json={"shop_id": s, "name": "Oats 1kg", "base_amount": 1}
    ).json()["id"]
    url = f"/api/v1/items/{item}/products/{prod}"
    assert client.put(url, headers=H).status_code == 200  # no body at all
    assert client.put(url, headers=H, json={}).status_code == 200
    spec = client.get("/api/v1/openapi.json").json()
    op = spec["paths"]["/api/v1/items/{iid}/products/{pid}"]["put"]
    assert not op["requestBody"].get("required")


def test_need_first_then_pack_on_the_line(client):
    s = client.get("/api/v1/shops", headers=H).json()["shops"][0]["id"]
    cola = client.post(
        "/api/v1/items", headers=H, json={"name": "cola cans", "base_unit": "ml"}
    ).json()["id"]
    p = client.post("/api/v1/products", headers=H, json={"shop_id": s, "name": "Cola cans"}).json()
    assert "unit_size" not in p  # pack sizes are not kept on products
    sid = client.post("/api/v1/sessions", headers=H, json={"shop_id": s}).json()["id"]
    url = f"/api/v1/sessions/{sid}/lines"
    # the need is stated as an amount; no pack chosen yet, so it cannot be approved
    v = client.post(
        url,
        headers=H,
        json={"product_id": p["id"], "item_id": cola, "needed_amount": 3960, "price_p": 500},
    ).json()
    line = v["lines"][-1]
    assert line["needed_amount"] == 3960 and line["pack"] is None and line["amount"] is None
    no_pack = client.post(
        f"/api/v1/sessions/{sid}/approve", headers=H, json={"person_id": 1, "total_p": 500}
    )
    assert no_pack.status_code == 409 and no_pack.json()["error"]["code"] == "pack_missing"
    # a pack of the wrong kind of unit is refused
    bad = client.patch(f"{url}/{line['id']}", headers=H, json={"unit_size": 1, "pack_unit": "each"})
    assert bad.status_code == 409 and bad.json()["error"]["code"] == "unit_mismatch"
    # one 6-pack is short of the need; two is enough
    v = client.patch(
        f"{url}/{line['id']}",
        headers=H,
        json={"quantity": 1, "unit_size": 330, "pack_unit": "ml", "units_per_pack": 6},
    ).json()
    line = v["lines"][-1]
    assert (line["pack"], line["pack_amount"], line["amount"]) == ("6 x 330 ml", 1980, 1980)
    assert line["packs_for_need"] == 2
    assert [w["code"] for w in v["warnings"]] == ["short_of_need"]
    v = client.patch(f"{url}/{line['id']}", headers=H, json={"quantity": 2}).json()
    assert v["warnings"] == [] and v["lines"][-1]["amount"] == 3960
    client.post(f"/api/v1/sessions/{sid}/approve", headers=H, json={"person_id": 1, "total_p": 500})
    r = client.post(
        f"/api/v1/sessions/{sid}/submit",
        headers=H,
        json={"shop_order_no": "Z1", "bought_on": "2027-01-05", "total_p": 500},
    ).json()
    pl = client.get(f"/api/v1/purchases/{r['purchase_id']}", headers=H).json()["lines"][0]
    assert (pl["quantity"], pl["units_per_pack"], pl["unit_size"], pl["pack_unit"]) == (
        2,
        6,
        330,
        "ml",
    )
    assert pl["base_amount"] == 3960
    # next time the same product starts from how it was last bought
    sid2 = client.post("/api/v1/sessions", headers=H, json={"shop_id": s}).json()["id"]
    v = client.post(
        f"/api/v1/sessions/{sid2}/lines", headers=H, json={"product_id": p["id"], "item_id": cola}
    ).json()
    assert v["lines"][-1]["pack"] == "6 x 330 ml"


def test_only_a_person_can_record_a_purchase(client, tmp_path):
    s = client.get("/api/v1/shops", headers=H).json()["shops"][0]["id"]
    body = {
        "shop_id": s,
        "bought_on": "2027-01-02",
        "total_p": 300,
        "lines": [{"name_as_sold": "Milk", "price_p": 300}],
    }
    by_claude = client.post("/api/v1/purchases", headers=H, json=body)
    assert by_claude.status_code == 403 and by_claude.json()["error"]["code"] == "person_only"
    assert client.post("/api/v1/purchases", json=body).json()["error"]["code"] == "key_missing"
    person = {"Authorization": f"Bearer {PERSON}"}
    assert client.post("/api/v1/purchases", headers=person, json=body).status_code == 201
    # the person's key opens nothing else, and the endpoint is not a tool
    other = client.get("/api/v1/shops", headers=person)
    assert other.status_code == 403 and other.json()["error"]["code"] == "key_not_allowed"
    spec = client.get("/api/v1/openapi.json").json()
    assert "post" not in spec["paths"].get("/api/v1/purchases", {})
    assert "record_purchase" not in api.INSTRUCTIONS


def test_without_an_integration_key_nobody_can_record_a_purchase(tmp_path):
    app = api.create_app(str(tmp_path / "n.db"), KEY, today=lambda: date(2027, 1, 1))
    c = TestClient(app)
    r = c.post("/api/v1/purchases", headers=H, json={})
    assert r.status_code == 403 and r.json()["error"]["code"] == "person_only"


def test_integration_key_must_be_long_and_different(tmp_path):
    for bad in ("short", KEY):
        with pytest.raises(ValueError):
            api.create_app(str(tmp_path / "b.db"), KEY, integration_key=bad)


def test_summary_replies_stay_short_on_long_orders(client):
    s = client.get("/api/v1/shops", headers=H).json()["shops"][0]["id"]
    item = client.post(
        "/api/v1/items", headers=H, json={"name": "tin", "base_unit": "each"}
    ).json()["id"]
    sid = client.post("/api/v1/sessions", headers=H, json={"shop_id": s}).json()["id"]
    lines = []
    for n in range(80):
        p = client.post(
            "/api/v1/products", headers=H, json={"shop_id": s, "name": f"Tin {n}"}
        ).json()["id"]
        lines.append({"product_id": p, "item_id": item, "quantity": 1})
    base = f"/api/v1/sessions/{sid}"
    full = client.patch(f"{base}/lines", headers=H, json={"adds": lines}).json()
    assert len(full["lines"]) == 80
    short = client.patch(f"{base}/lines?detail=summary", headers=H, json={"adds": lines[:1]})
    body = short.json()
    assert "lines" not in body and body["line_count"] == 81
    assert len(body["lines_without_price"]) == 81 and len(body["lines_without_pack"]) == 81
    assert len(short.content) < len(client.get(base, headers=H).content) / 10
    # fix one line's price and pack: the lists shrink, and only lines needing work can be asked for
    first = full["lines"][0]["id"]
    body = client.patch(
        f"{base}/lines/{first}?detail=summary",
        headers=H,
        json={"price_p": 100, "unit_size": 1, "pack_unit": "each"},
    ).json()
    assert first not in body["lines_without_price"] and first not in body["lines_without_pack"]
    only = client.get(f"{base}?only=needs_price", headers=H).json()
    assert len(only["lines"]) == 80 and all(ln["price_p"] is None for ln in only["lines"])
    bad = client.get(f"{base}?detail=tiny", headers=H)
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_request"
