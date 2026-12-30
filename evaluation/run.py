"""Runs the evaluation against the live stack and saves raw outputs in results/raw/.

    python scripts/stack.py init && python scripts/stack.py up
    python evaluation/run.py && python evaluation/report.py
"""
import csv
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import psycopg

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import stack  # noqa: E402

RAW = ROOT / "results" / "raw"
TABLES = {
    "service_requests": "request_id, status, category, priority, queue, rules, requires_approval, runs, execution_id, received_at, updated_at",
    "tickets": "*", "rejected_requests": "id, request_id, errors, received_at", "duplicate_events": "*",
    # form_url is left out: it holds a signed link
    "approvals": "request_id, status, reasons, approver_role, sla_hours, requested_at, expires_at, decided_at, decided_by, comment",
    "error_log": "*",
}
cfg = stack.settings()
http = httpx.Client(timeout=60, limits=httpx.Limits(max_connections=20))
responses = []


def send(row, phase=None):
    started = time.time()
    clock = time.perf_counter()
    reply = http.post(f"http://127.0.0.1:{cfg['N8N_PORT']}/webhook/intake", json=row["payload"],
                      headers={"X-Intake-Token": cfg["WEBHOOK_TOKEN"]})
    latency = (time.perf_counter() - clock) * 1000
    responses.append({"delivery": row["delivery"], "phase": phase or row["phase"], "group": row["group"],
                      "request_id": row["payload"].get("request_id"), "started_at": started,
                      "latency_ms": round(latency, 1), "http_status": reply.status_code, "body": reply.text})


def query(sql, *args):
    with psycopg.connect(cfg["DATABASE_URL"], autocommit=True) as db:
        cur = db.execute(sql, args)
        return cur.fetchall() if cur.description else None


def wait_for(sql, expected, seconds=30):
    """The error workflow and the approval branch finish after the HTTP answer."""
    for _ in range(seconds * 4):
        if query(sql)[0][0] == expected:
            return
        time.sleep(0.25)
    print(f"warning: still not {expected} after {seconds} s: {sql}")


def approve_all():
    roles = {role: approver for approver, role in query("SELECT approver_id, role FROM intake.approvers")}
    log = []
    pending = query("SELECT request_id, approver_role, form_url FROM intake.pending_approvals ORDER BY request_id")
    for i, (request_id, role, url) in enumerate(pending):
        tries = [("reject" if i % 4 == 3 else "approve", roles[role])]
        if i < 3:
            tries.insert(0, ("approve", next(a for r, a in roles.items() if r != role)))
        for n, (decision, approver) in enumerate(tries):
            fields = [decision, approver, "scripted evaluation decision"]
            reply = httpx.post(url, files={f"field-{k}": (None, v) for k, v in enumerate(fields)}, timeout=30)
            log.append({"request_id": request_id, "decision": decision, "approver": approver,
                        "right_role": approver == roles[role], "http_status": reply.status_code})
            if len(tries) == 2 and n == 0:  # wait until the workflow is waiting again
                wait_for(f"SELECT count(*) FROM intake.error_log WHERE request_id = '{request_id}' "
                         "AND kind = 'approval_denied'", 1)
                time.sleep(1)
    wait_for("SELECT count(*) FROM intake.approvals WHERE status = 'pending'", 0)
    return log


def write_jsonl(name, rows):
    with open(RAW / name, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def main():
    if query("SELECT count(*) FROM intake.service_requests")[0][0]:
        sys.exit("The database already holds requests. Run: python scripts/stack.py init --schema-only")
    RAW.mkdir(parents=True, exist_ok=True)
    fault_log = stack.RUNTIME / "faults.jsonl"
    fault_log.unlink(missing_ok=True)
    data = [json.loads(line) for line in open(ROOT / "evaluation" / "dataset.jsonl", encoding="utf-8")]
    phase = {n: [r for r in data if r["phase"] == n] for n in range(1, 6)}
    faults = {r["payload"]["request_id"]: r["fault"] for r in data if "fault" in r}
    http.put(f"http://127.0.0.1:{cfg['API_PORT']}/_faults", json=faults).raise_for_status()

    started = time.time()
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(send, phase[1]))
    for row in phase[2]:
        send(row)
    for pair in range(3):
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(send, [r for r in phase[3] if r["pair"] == pair]))
    stack.stop("api")
    for row in phase[4]:
        send(row)
    stack.start("api")
    stack.stop("mcp")
    for row in phase[5]:
        send(row)
    stack.start("mcp")
    to_replay = [r for r in data if "expected_first_status" in r]
    wait_for("SELECT count(*) FROM intake.error_log WHERE kind = 'workflow_failed'", len(to_replay))
    for row in to_replay:
        send(row, phase=6)
    approvals = approve_all()

    write_jsonl("responses.jsonl", sorted(responses, key=lambda r: r["started_at"]))
    write_jsonl("approval_submissions.jsonl", approvals)
    (RAW / "api_faults.jsonl").write_text(fault_log.read_text() if fault_log.exists() else "")
    with psycopg.connect(cfg["DATABASE_URL"]) as db:
        for table, columns in TABLES.items():
            cur = db.execute(f"SELECT {columns} FROM intake.{table} ORDER BY 1")
            with open(RAW / f"{table}.csv", "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f, lineterminator="\n")
                writer.writerow([c.name for c in cur.description])
                writer.writerows([json.dumps(v) if isinstance(v, list) else v for v in r] for r in cur)
        server = db.execute("SHOW server_version").fetchone()[0]
    (RAW / "run.json").write_text(json.dumps({
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
        "duration_s": round(time.time() - started, 1), "postgresql": server,
        "n8n": json.loads((ROOT / "package.json").read_text())["dependencies"]["n8n"]}, indent=2) + "\n")
    print(f"{len(responses)} deliveries sent, raw outputs in results/raw/")


if __name__ == "__main__":
    main()
