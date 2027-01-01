from datetime import date

import pytest
from fastapi.testclient import TestClient

from autoshop import api, db

KEY = "k" * 40
H = {"Authorization": f"Bearer {KEY}"}


@pytest.fixture
def client(tmp_path):
    path = str(tmp_path / "t.db")
    app = api.create_app(path, KEY, today=lambda: date(2027, 1, 1))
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
    client.patch(f"/api/v1/sessions/{sess['id']}/lines/{line}", headers=H, json={"price_p": 350})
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
        "record_purchase",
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


def test_multipack_sizes_units_and_mismatch(client):
    s = client.get("/api/v1/shops", headers=H).json()["shops"][0]["id"]
    cola = client.post("/api/v1/items", headers=H, json={"name": "cola", "base_unit": "ml"}).json()[
        "id"
    ]
    eggs = client.post(
        "/api/v1/items", headers=H, json={"name": "eggs", "base_unit": "each"}
    ).json()["id"]
    p = client.post(
        "/api/v1/products",
        headers=H,
        json={
            "shop_id": s,
            "name": "Cola 6 x 330ml",
            "unit_size": 330,
            "pack_unit": "ml",
            "units_per_pack": 6,
        },
    ).json()
    assert p["base_amount"] == 1980 and p["units_per_pack"] == 6
    two_l = client.post(
        "/api/v1/products",
        headers=H,
        json={"shop_id": s, "name": "Milk 2L", "unit_size": 2, "pack_unit": "l"},
    ).json()
    assert two_l["base_amount"] == 2000
    bad = client.put(f"/api/v1/items/{eggs}/products/{p['id']}", headers=H)
    assert bad.status_code == 409 and bad.json()["error"]["code"] == "unit_mismatch"
    assert client.put(f"/api/v1/items/{cola}/products/{p['id']}", headers=H).status_code == 200
    clash = client.post(
        "/api/v1/products",
        headers=H,
        json={"shop_id": s, "name": "x", "unit_size": 1, "pack_unit": "l", "base_amount": 5},
    )
    assert clash.status_code == 400
    # two 6-packs: 2 packs, 12 cans, 3960 ml
    sid = client.post("/api/v1/sessions", headers=H, json={"shop_id": s}).json()["id"]
    v = client.post(
        f"/api/v1/sessions/{sid}/lines",
        headers=H,
        json={"product_id": p["id"], "quantity": 2, "price_p": 500},
    ).json()
    line = v["lines"][-1]
    assert (line["quantity"], line["units_per_pack"], line["pack"]) == (2, 6, "6 x 330 ml")
    client.post(f"/api/v1/sessions/{sid}/approve", headers=H, json={"person_id": 1, "total_p": 500})
    r = client.post(
        f"/api/v1/sessions/{sid}/submit",
        headers=H,
        json={"shop_order_no": "Z1", "bought_on": "2027-01-05", "total_p": 500},
    ).json()
    pl = client.get(f"/api/v1/purchases/{r['purchase_id']}", headers=H).json()["lines"][0]
    assert (pl["quantity"], pl["units_per_pack"], pl["base_amount"]) == (2, 6, 3960)
