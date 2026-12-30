import asyncio

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from services import client_api, mcp_server


def test_client_api():
    api = TestClient(client_api.app)
    assert api.get("/clients/CL-0001").json()["client_id"] == "CL-0001"
    assert api.get("/clients/CL-9999").status_code == 404


def test_fault_is_injected_the_requested_number_of_times(monkeypatch):
    monkeypatch.delenv("FAULT_LOG", raising=False)
    monkeypatch.setitem(client_api.faults, "REQ-1", {"mode": "http_503", "times": 2})
    api = TestClient(client_api.app)
    codes = [api.get("/clients/CL-0001", headers={"X-Request-Id": "REQ-1"}).status_code for _ in range(3)]
    assert codes == [503, 503, 200]


def mcp_call(**arguments):
    async def run():
        async with Client(mcp_server.server) as client:
            return await client.call_tool("get_routing_policy", arguments)
    return asyncio.run(run())


@pytest.mark.parametrize("category", list(mcp_server.CATALOGUE))
def test_mcp_policy_for_every_category(category):
    policy = mcp_call(category=category, priority="P1").structured_content
    assert policy["queue"] and policy["sla_hours"] == 4


def test_mcp_rejects_unknown_category():
    assert mcp_call(category="OTHER", priority="P1").is_error
