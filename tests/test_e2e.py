"""Real calls to the running stack: webhook -> n8n -> API / MCP -> PostgreSQL."""
import json
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import psycopg
import pytest
import stack

pytestmark = pytest.mark.e2e
ROOT = stack.ROOT


def payload(**changes):
    return {"request_id": f"REQ-E2E-{secrets.token_hex(5).upper()}", "client_id": "CL-0001", "channel": "portal",
            "subject": "Mot de passe oublié", "description": "I forgot my password, please help.", **changes}


@pytest.fixture
def send(cfg):
    def _send(body, token=None):
        return httpx.post(f"http://127.0.0.1:{cfg['N8N_PORT']}/webhook/intake", json=body, timeout=60,
                          headers={"X-Intake-Token": token or cfg["WEBHOOK_TOKEN"]})
    return _send


@pytest.fixture
def query(cfg):
    def _query(sql, *args):
        with psycopg.connect(cfg["DATABASE_URL"], autocommit=True) as db:
            return db.execute(sql, args).fetchall()
    return _query


@pytest.fixture
def fault(cfg):
    def _fault(body, mode, times):
        httpx.put(f"http://127.0.0.1:{cfg['API_PORT']}/_faults",
                  json={body["request_id"]: {"mode": mode, "times": times}}).raise_for_status()
    return _fault


def eventually(check, seconds=15):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if check():
            return True
        time.sleep(0.25)
    return False


def submit(query, request_id, decision, approver):
    url = query("SELECT form_url FROM intake.approvals WHERE request_id = %s", request_id)[0][0]
    values = [decision, approver, "test"]
    return httpx.post(url, files={f"field-{i}": (None, v) for i, v in enumerate(values)}, timeout=30)


def status(query, request_id):
    return query("SELECT status FROM intake.service_requests WHERE request_id = %s", request_id)[0][0]


def test_wrong_token_is_refused(send):
    assert send(payload(), token="wrong").status_code == 403


def test_normal_request_then_duplicate_then_conflict(send, query):
    body = payload()
    first = send(body)
    assert first.status_code == 201 and first.json()["queue"] == "IT-Access"
    assert send(body).json()["status"] == "duplicate"
    assert send({**body, "subject": "Something else"}).status_code == 409
    assert query("SELECT count(*) FROM intake.tickets WHERE request_id = %s", body["request_id"]) == [(1,)]


def test_ten_simultaneous_copies_write_one_ticket(send, query):
    body = payload()
    with ThreadPoolExecutor(10) as pool:
        codes = sorted(r.status_code for r in pool.map(send, [body] * 10))
    assert codes == [200] * 9 + [201]
    assert query("SELECT count(*) FROM intake.tickets WHERE request_id = %s", body["request_id"]) == [(1,)]


def test_invalid_request_is_logged(send, query):
    body = payload(channel="fax")
    assert send(body).status_code == 422
    assert query("SELECT count(*) FROM intake.rejected_requests WHERE request_id = %s", body["request_id"]) == [(1,)]


def test_unknown_client_goes_to_manual_triage(send):
    reply = send(payload(client_id="CL-9999")).json()
    assert (reply["status"], reply["queue"]) == ("manual_review", "Manual-Triage")


def test_retry_recovers_from_a_timeout(send, query, fault):
    body = payload()
    fault(body, "timeout", 1)
    assert send(body).status_code == 201
    assert query("SELECT kind, attempt FROM intake.error_log WHERE request_id = %s",
                 body["request_id"]) == [("api_attempt_failed", 1)]


def test_exhausted_retries_then_resend(send, query, fault):
    body = payload()
    fault(body, "http_503", 4)
    assert send(body).status_code == 503
    count = "SELECT count(*) FROM intake.error_log WHERE request_id = %s AND kind = %s"
    assert query(count, body["request_id"], "api_attempt_failed") == [(4,)]
    assert eventually(lambda: query(count, body["request_id"], "workflow_failed") == [(1,)])
    assert status(query, body["request_id"]) == "failed"
    assert send(body).status_code == 201


def test_sensitive_request_waits_for_the_right_person(send, query):
    body = payload(subject="Refund", amount=5000)
    i = body["request_id"]
    assert send(body).status_code == 202
    assert query("SELECT count(*) FROM intake.tickets WHERE request_id = %s", i) == [(0,)]
    submit(query, i, "approve", "APP-HR")
    assert eventually(lambda: query("SELECT count(*) FROM intake.error_log WHERE request_id = %s "
                                    "AND kind = 'approval_denied'", i) == [(1,)])
    time.sleep(1)  # let the execution go back to waiting
    submit(query, i, "approve", "APP-FINANCE")
    assert eventually(lambda: status(query, i) == "routed")
    assert query("SELECT count(*) FROM intake.tickets WHERE request_id = %s", i) == [(1,)]


def test_form_needs_its_signature(send, query):
    body = payload(subject="Refund", amount=5000)
    send(body)
    url = query("SELECT form_url FROM intake.approvals WHERE request_id = %s", body["request_id"])[0][0]
    assert httpx.get(url).status_code == 200
    assert httpx.get(url.split("?")[0]).status_code == 401


def test_mcp_server_down_triggers_the_error_workflow(send, query):
    body = payload()
    stack.stop("mcp")
    try:
        assert send(body).status_code == 500
    finally:
        stack.start("mcp")
    assert eventually(lambda: status(query, body["request_id"]) == "failed")
    assert query("SELECT node FROM intake.error_log WHERE request_id = %s AND kind = 'workflow_failed'",
                 body["request_id"]) == [("Get policy from MCP",)]
    assert send(body).status_code == 201


def test_approval_expires(send, query):
    stack.stop("mcp")
    stack.start("mcp", {"APPROVAL_TIMEOUT_SECONDS": "3"})
    try:
        body = payload(subject="Refund", amount=5000)
        assert send(body).status_code == 202
        # n8n checks waiting executions once a minute
        assert eventually(lambda: status(query, body["request_id"]) == "approval_expired", 90)
    finally:
        stack.stop("mcp")
        stack.start("mcp")
    assert query("SELECT count(*) FROM intake.tickets WHERE request_id = %s", body["request_id"]) == [(0,)]


@pytest.mark.parametrize("name", ["intake", "errors"])
def test_running_workflow_is_the_committed_one(cfg, name):
    committed = json.loads((ROOT / "workflows" / f"{name}.json").read_text("utf-8"))
    output = stack.n8n_cli(cfg, "export:workflow", f"--id={committed['id']}")
    exported = json.loads(re.search(r"^\[.*\]$", output, re.S | re.M).group(0))[0]
    for part in ("nodes", "connections", "settings"):
        assert exported[part] == committed[part]
