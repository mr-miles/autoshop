import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("mcp")
pytest.importorskip("httpx")

from autoshop import api  # noqa: E402

KEY = "k" * 40


def test_tools_pass_api_replies_through_unchanged(tmp_path, monkeypatch):
    import sys

    sys.path.insert(0, "connector")
    import server

    app = api.create_app(str(tmp_path / "c.db"), KEY, today=lambda: date(2027, 1, 1))
    client = TestClient(app)

    def fake(method, url, params=None, json=None, content=None, headers=None, timeout=None):
        return client.request(
            method,
            url.removeprefix("http://test"),
            params=params,
            json=json,
            content=content,
            headers=headers,
        )

    monkeypatch.setenv("AUTOSHOP_URL", "http://test")
    monkeypatch.setenv("AUTOSHOP_KEY", KEY)
    monkeypatch.setattr(server.httpx, "request", fake)
    assert json.loads(server.get_shops())["shops"][0]["name"]
    bad = json.loads(server.get_order(999))
    assert bad["status"] == 404 and bad["error"]["code"] == "not_found"
    monkeypatch.setenv("AUTOSHOP_KEY", "wrong")
    assert json.loads(server.get_shops())["error"]["code"] == "key_cancelled"
