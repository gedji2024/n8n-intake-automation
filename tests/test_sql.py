import json
from concurrent.futures import ThreadPoolExecutor
from itertools import count

import psycopg
import pytest

pytestmark = pytest.mark.db
ids = (f"REQ-SQL-{n}" for n in count(1000))


@pytest.fixture
def db(test_db_url):
    with psycopg.connect(test_db_url, autocommit=True) as conn:
        yield conn


def one(db, sql, *args):
    return db.execute(sql, args).fetchone()


def claim(db, request_id, payload=None, execution="1"):
    return one(db, "SELECT * FROM intake.claim_request(%s, %s::jsonb, %s)",
               request_id, json.dumps(payload or {"a": 1}), execution)


def route(db, request_id):
    return one(db, "SELECT * FROM intake.route_request(%s,'routed','ACCESS','P3','IT-Access','[\"C5\"]'::jsonb,72)",
               request_id)


def ask_approval(db, request_id, timeout=60):
    claim(db, request_id)
    one(db, "SELECT * FROM intake.request_approval(%s,'REFUND','P3','Finance-Refunds','[\"C3\"]'::jsonb,72,"
            "'[\"A2\"]'::jsonb,'finance_manager','http://x',%s)", request_id, timeout)


def decide(db, request_id, decision, approver):
    return one(db, "SELECT * FROM intake.decide_approval(%s,%s,%s,'','1')", request_id, decision, approver)[0]


def tickets(db, request_id):
    return one(db, "SELECT count(*) FROM intake.tickets WHERE request_id=%s", request_id)[0]


def test_claim_outcomes(db):
    i = next(ids)
    assert claim(db, i, {"a": 1, "b": 2}) == ("new", "processing")
    assert claim(db, i, {"b": 2, "a": 1}) == ("duplicate", "processing")  # key order does not matter
    assert claim(db, i, {"a": 2}) == ("conflict", "processing")


def test_failed_request_can_be_resumed_only_with_same_content(db):
    i = next(ids)
    claim(db, i)
    assert one(db, "SELECT intake.record_workflow_failure('no-such-execution','n','m')") == (None,)
    db.execute("SELECT intake.fail_request(%s)", (i,))
    assert claim(db, i, {"a": 2})[0] == "conflict"
    assert claim(db, i)[0] == "resumed"
    assert one(db, "SELECT runs FROM intake.service_requests WHERE request_id=%s", i) == (2,)


def test_abandoned_request_can_be_resumed_after_ten_minutes(db):
    i = next(ids)
    claim(db, i)
    db.execute("UPDATE intake.service_requests SET updated_at = now() - interval '11 minutes' WHERE request_id=%s", (i,))
    assert claim(db, i)[0] == "resumed"


def test_twenty_simultaneous_claims_give_one_winner(test_db_url):
    i = next(ids)

    def attempt(_):
        with psycopg.connect(test_db_url, autocommit=True) as conn:
            return claim(conn, i)[0]
    with ThreadPoolExecutor(20) as pool:
        outcomes = list(pool.map(attempt, range(20)))
    assert outcomes.count("new") == 1 and outcomes.count("duplicate") == 19


def test_routing_twice_writes_one_ticket(db):
    i = next(ids)
    claim(db, i)
    assert route(db, i)[0] == route(db, i)[0]
    assert tickets(db, i) == 1


def test_failure_never_overwrites_a_finished_request(db):
    i = next(ids)
    claim(db, i)
    route(db, i)
    db.execute("SELECT intake.fail_request(%s)", (i,))
    assert one(db, "SELECT status FROM intake.service_requests WHERE request_id=%s", i) == ("routed",)


def test_only_the_right_role_can_approve(db):
    i = next(ids)
    ask_approval(db, i)
    assert tickets(db, i) == 0
    assert decide(db, i, "approve", "APP-HR") == "denied"
    assert decide(db, i, "approve", "NOBODY") == "denied"
    assert tickets(db, i) == 0
    assert decide(db, i, "approve", "APP-FINANCE") == "approved"
    assert decide(db, i, "reject", "APP-FINANCE") == "already_decided"
    assert tickets(db, i) == 1


def test_rejection_and_expiry_write_no_ticket(db):
    rejected, expired, late = next(ids), next(ids), next(ids)
    ask_approval(db, rejected)
    assert decide(db, rejected, "reject", "APP-FINANCE") == "rejected"
    ask_approval(db, expired)
    assert decide(db, expired, None, None) == "expired"
    ask_approval(db, late, timeout=0)
    assert decide(db, late, "approve", "APP-FINANCE") == "expired"
    assert [tickets(db, i) for i in (rejected, expired, late)] == [0, 0, 0]
