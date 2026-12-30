"""Runs the same JavaScript that is copied into the n8n Code nodes."""
import json
import subprocess
from pathlib import Path

import pytest

RULES = Path(__file__).resolve().parent.parent / "workflows" / "src" / "rules.js"
VALID = {"request_id": "REQ-TEST-1", "client_id": "CL-0001", "channel": "email",
         "subject": "Password reset", "description": "I forgot my password."}
POLICY = {"approver_role": "it", "always_needs_approval": False, "approval_above_amount": None}
ACTIVE = {"client_id": "CL-0001", "tier": "standard", "status": "active"}


def call(function, *args):
    script = f"const r = require({json.dumps(str(RULES))});" \
             f"console.log(JSON.stringify(r.{function}(...{json.dumps(args)})))"
    return json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)


def test_valid_request_has_no_errors():
    assert call("validateRequest", VALID) == []


@pytest.mark.parametrize("change, field", [
    ({"request_id": "abc"}, "request_id"), ({"client_id": "1"}, "client_id"), ({"channel": "fax"}, "channel"),
    ({"subject": ""}, "subject"), ({"description": "short"}, "description"),
    ({"amount": -1}, "amount"), ({"amount": "10"}, "amount")])
def test_invalid_field_is_named(change, field):
    errors = call("validateRequest", {**VALID, **change})
    assert len(errors) == 1 and errors[0].startswith(field)


@pytest.mark.parametrize("body", [None, [], "text"])
def test_non_object_body(body):
    assert call("validateRequest", body) == ["body must be a JSON object"]


@pytest.mark.parametrize("text, category", [
    ("Please delete my personal data", "DATA_DELETION"),
    ("Refund for invoice 12", "REFUND"),              # refund is checked before billing
    ("Mot de passe oublié", "ACCESS"),
    ("Merci de corriger l’adresse", "DATA_CHANGE"),
    ("Hello there", "GENERAL")])
def test_category(text, category):
    assert call("classify", {"subject": text, "description": ""}, ACTIVE)["category"] == category


@pytest.mark.parametrize("text, tier, priority", [
    ("Total outage", "standard", "P1"), ("urgent question", "standard", "P2"),
    ("question", "gold", "P2"), ("question", "standard", "P3")])
def test_priority(text, tier, priority):
    client = {**ACTIVE, "tier": tier}
    assert call("classify", {"subject": text, "description": ""}, client)["priority"] == priority


@pytest.mark.parametrize("request_, client, classification, policy, rules", [
    ({}, {}, {"category": "BILLING"}, {}, []),
    ({}, {}, {"category": "HR_CONFIDENTIAL"}, {"always_needs_approval": True}, ["A1"]),
    ({"amount": 1000}, {}, {"category": "REFUND"}, {"approval_above_amount": 1000}, []),
    ({"amount": 1000.01}, {}, {"category": "REFUND"}, {"approval_above_amount": 1000}, ["A2"]),
    ({}, {}, {"category": "REFUND"}, {"approval_above_amount": 1000}, ["A3"]),
    ({}, {}, {"category": "ACCESS", "privileged": True}, {}, ["A4"]),
    ({}, {"status": "suspended"}, {"category": "BILLING"}, {}, ["A5"])])
def test_approval_rules(request_, client, classification, policy, rules):
    result = call("decideApproval", request_, {**ACTIVE, **client}, classification, {**POLICY, **policy})
    assert [r[:2] for r in result["reasons"]] == rules
    assert result["requires_approval"] is bool(rules)
    assert result["approver_role"] == ("account_manager" if rules == ["A5"] else "it")


def test_retry_schedule():
    down = {"error": {"message": "timeout of 1000ms exceeded"}}
    results = [call("assessApiCall", down, attempt) for attempt in (1, 2, 3, 4)]
    assert [r["delay_seconds"] for r in results] == [0.5, 1, 2, None]
    assert [r["retry"] for r in results] == [True, True, True, False]


@pytest.mark.parametrize("status, outcome, retry", [
    (404, "not_found", None), (400, "failed", False), (429, "failed", True), (503, "failed", True)])
def test_http_status_handling(status, outcome, retry):
    result = call("assessApiCall", {"statusCode": status, "body": {}}, 1)
    assert result["outcome"] == outcome and result.get("retry") == retry
