"""Computes results/summary.json and results/summary.md from results/raw/ only."""
import csv
import json
import math
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "results" / "raw"


def jsonl(path):
    return [json.loads(line) for line in open(path, encoding="utf-8")]


def table(name):
    return list(csv.DictReader(open(RAW / f"{name}.csv", encoding="utf-8")))


def percentile(values, p):
    """Nearest-rank percentile."""
    return sorted(values)[math.ceil(p / 100 * len(values)) - 1]


def ratio(ok, total):
    return {"ok": ok, "total": total, "percent": round(100 * ok / total, 1)}


def summarise():
    data = jsonl(ROOT / "evaluation" / "dataset.jsonl")
    by_delivery = {r["delivery"]: r for r in data}
    responses = jsonl(RAW / "responses.jsonl")
    first = [r for r in responses if r["phase"] <= 5]
    replays = [r for r in responses if r["phase"] == 6]
    stored = {r["request_id"]: r for r in table("service_requests")}
    tickets = Counter(t["request_id"] for t in table("tickets"))
    errors = table("error_log")
    approvals = {a["request_id"]: a for a in table("approvals")}
    truth = {r["payload"]["request_id"]: r for r in data if "category" in r["expected"]}

    # 1. Routing
    fields = {"category": "category", "queue": "queue", "priority": "priority"}
    correct, wrong = Counter(), []
    for request_id, row in truth.items():
        got, want = stored.get(request_id, {}), row["expected"]
        checks = {f: got.get(f) == want[f] for f in fields}
        checks["approval_flag"] = got.get("requires_approval") == str(want["requires_approval"])
        checks["all_four"] = all(checks.values())
        correct.update(k for k, ok in checks.items() if ok)
        if not checks["all_four"]:
            wrong.append({
                "request_id": request_id, "group": row["group"], "subject": row["payload"]["subject"],
                "expected": [want["category"], want["queue"], want["priority"], want["requires_approval"]],
                "got": [got.get("category"), got.get("queue"), got.get("priority"),
                        got.get("requires_approval") == "True"]})
    # Added after the run, from the same raw data: where did wrongly routed requests go?
    wrong_queue = [w for w in wrong if w["expected"][1] != w["got"][1]]
    to_triage = sum(w["got"][1] == "Manual-Triage" for w in wrong_queue)

    # 2. Missed approvals
    sensitive = [i for i, r in truth.items() if r["expected"]["requires_approval"]]
    missed = [i for i in sensitive if i not in approvals]

    # 3. HTTP answers. In a concurrent pair one 201 and one 200 are expected.
    http_ok, http_wrong = 0, []
    pairs = {}
    for r in first:
        row = by_delivery[r["delivery"]]
        if row["group"] == "concurrent_pair":
            pairs.setdefault(row["pair"], []).append(r["http_status"])
            continue
        want = row.get("expected_first_status", row["expected"]["http_status"])
        if r["http_status"] == want:
            http_ok += 1
        else:
            http_wrong.append({"request_id": r["request_id"], "group": r["group"],
                               "expected": want, "got": r["http_status"]})
    for pair, codes in pairs.items():
        good = sorted(codes) == [200, 201]
        http_ok += 2 if good else 0
        if not good:
            http_wrong.append({"pair": pair, "group": "concurrent_pair", "expected": [200, 201], "got": sorted(codes)})

    # 5. Errors
    injected = Counter(f["request_id"] for f in jsonl(RAW / "api_faults.jsonl"))
    injected.update({r["payload"]["request_id"]: 4 for r in data if r["group"] == "api_down"})
    logged = Counter(e["request_id"] for e in errors if e["kind"] == "api_attempt_failed")
    failed_executions = [r for r in first if r["http_status"] in (500, 503)]
    workflow_failed = Counter(e["request_id"] for e in errors if e["kind"] == "workflow_failed")
    submissions = jsonl(RAW / "approval_submissions.jsonl")

    # 6. Recovery
    transient = [r for r in first if r["group"] == "api_transient"]
    # 7. Latency
    def latency(rows):
        values = [r["latency_ms"] for r in rows]
        return {"n": len(values), "p50_ms": percentile(values, 50), "p95_ms": percentile(values, 95),
                "max_ms": max(values)}

    return {
        "run": json.loads((RAW / "run.json").read_text()),
        "deliveries": len(first), "distinct_valid_requests": len(truth),
        "routing": {k: ratio(correct[k], len(truth))
                    for k in ("category", "queue", "priority", "approval_flag", "all_four")},
        "wrong_queue": {"total": len(wrong_queue), "sent_to_manual_triage": to_triage,
                        "sent_to_wrong_team": len(wrong_queue) - to_triage},
        "routing_errors": wrong,
        "sensitive_requests": len(sensitive), "sensitive_missed": missed,
        "unneeded_approvals": sorted(set(approvals) - set(sensitive)),
        "http_status": ratio(http_ok, len(first)), "http_errors": http_wrong,
        "duplicates": {
            "repeat_deliveries_detected": Counter(d["kind"] for d in table("duplicate_events")),
            "requests_with_more_than_one_ticket": sum(n > 1 for n in tickets.values()),
            "tickets": sum(tickets.values())},
        "invalid": {"sent": sum(r["group"] == "invalid" for r in data), "logged": len(table("rejected_requests"))},
        "errors": {
            "api_attempts_injected": sum(injected.values()), "api_attempts_logged": sum(logged.values()),
            "requests_where_counts_differ": sorted(k for k in injected | logged if injected[k] != logged[k]),
            "failed_executions": len(failed_executions), "workflow_failures_logged": sum(workflow_failed.values()),
            "failed_executions_without_log": sorted(
                r["request_id"] for r in failed_executions if not workflow_failed[r["request_id"]])},
        "recovery": {
            "transient_same_call": ratio(sum(r["http_status"] in (201, 202) for r in transient), len(transient)),
            "failed_then_sent_again": ratio(sum(r["http_status"] in (201, 202) for r in replays), len(replays))},
        "approvals": {
            "requested": len(approvals), "final_status": Counter(a["status"] for a in approvals.values()),
            "wrong_role_attempts": sum(not s["right_role"] for s in submissions),
            "wrong_role_attempts_logged": sum(e["kind"] == "approval_denied" for e in errors),
            "tickets_for_unapproved": sorted(
                i for i, a in approvals.items() if a["status"] != "approved" and tickets[i])},
        "final_request_status": Counter(r["status"] for r in stored.values()),
        "latency": {
            "no_fault (normal + sensitive)": latency([r for r in first if r["group"] in ("normal", "sensitive")]),
            "api_transient": latency(transient),
            "all first deliveries": latency(first)},
    }


def markdown(s):
    def r(x):
        return f"{x['ok']}/{x['total']} ({x['percent']}%)"
    e, d, a = s["errors"], s["duplicates"], s["approvals"]
    lines = [
        "# Evaluation results", "",
        "Generated by `evaluation/report.py` from `results/raw/`. Do not edit by hand.", "",
        f"Run started {s['run']['started_at']}, n8n {s['run']['n8n']}, PostgreSQL {s['run']['postgresql']}, "
        f"{s['run']['duration_s']} s in total.", "",
        "| Measure | Result |", "|---|---|",
        f"| Deliveries sent | {s['deliveries']} |",
        f"| Expected HTTP answer | {r(s['http_status'])} |",
        *(f"| Correct {k.replace('_', ' ')} | {r(v)} |" for k, v in s["routing"].items()),
        f"| Wrong queue: left in manual triage / sent to another team | "
        f"{s['wrong_queue']['sent_to_manual_triage']} / {s['wrong_queue']['sent_to_wrong_team']} |",
        f"| Sensitive requests that skipped approval | {len(s['sensitive_missed'])} of {s['sensitive_requests']} |",
        f"| Normal requests sent to approval by mistake | {len(s['unneeded_approvals'])} |",
        f"| Requests with more than one ticket | {d['requests_with_more_than_one_ticket']} |",
        f"| Repeat deliveries caught (same content / different content) | "
        f"{d['repeat_deliveries_detected'].get('duplicate', 0)} / {d['repeat_deliveries_detected'].get('conflict', 0)} |",
        f"| Invalid requests logged / sent | {s['invalid']['logged']}/{s['invalid']['sent']} |",
        f"| Failed API attempts logged / injected | {e['api_attempts_logged']}/{e['api_attempts_injected']} |",
        f"| Failed executions logged / occurred | {e['workflow_failures_logged']}/{e['failed_executions']} |",
        f"| Recovered by retry in the same call | {r(s['recovery']['transient_same_call'])} |",
        f"| Failed, then succeeded when sent again | {r(s['recovery']['failed_then_sent_again'])} |",
        f"| Approvals: {', '.join(f'{k} {v}' for k, v in sorted(a['final_status'].items()))} | {a['requested']} requested |",
        f"| Wrong-role approval attempts blocked and logged | {a['wrong_role_attempts_logged']}/{a['wrong_role_attempts']} |",
        "", "| Latency seen by the sender | n | p50 | p95 | max |", "|---|---|---|---|---|",
        *(f"| {k} | {v['n']} | {v['p50_ms']:.0f} ms | {v['p95_ms']:.0f} ms | {v['max_ms']:.0f} ms |"
          for k, v in s["latency"].items()),
        "", "## Every routing mistake", "",
        "Order of values: category, queue, priority, needs approval.", "",
        "| Request | Group | Subject | Expected | Got |", "|---|---|---|---|---|",
        *(f"| {w['request_id']} | {w['group']} | {w['subject']} | {', '.join(map(str, w['expected']))} "
          f"| {', '.join(map(str, w['got']))} |" for w in s["routing_errors"]),
    ]
    if s["http_errors"]:
        lines += ["", "## Every unexpected HTTP answer", "", "| Request | Group | Expected | Got |", "|---|---|---|---|",
                  *(f"| {h.get('request_id') or 'pair ' + str(h.get('pair'))} | {h['group']} | {h['expected']} | {h['got']} |"
                    for h in s["http_errors"])]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    summary = summarise()
    (ROOT / "results" / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (ROOT / "results" / "summary.md").write_text(markdown(summary), encoding="utf-8")
    print(markdown(summary))
