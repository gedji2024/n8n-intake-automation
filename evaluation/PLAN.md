# Evaluation plan

Written and committed before the evaluation was run. The rules and the dataset
were not changed afterwards; any mistake the run shows is reported as it is.

## Input

`dataset.jsonl`: 200 synthetic deliveries (seed 20261229), made by `dataset.py`.

| Phase | Group | Deliveries | What happens |
|---|---|---|---|
| 1 | normal | 96 | valid, active client, no fault |
| 1 | sensitive | 30 | must wait for a person: data deletion, HR, admin access, refund above 1,000 or with no amount, suspended client |
| 1 | invalid | 22 | 11 kinds of broken payload, twice each |
| 1 | api_transient | 12 | client API fails 1, 2 or 3 times (HTTP 503 or 3 s stall), then works |
| 1 | api_permanent | 6 | client API fails on all 4 attempts |
| 1 | unknown_client | 4 | client API answers 404 |
| 2 | duplicate | 10 | exact repeat of a phase 1 request |
| 2 | conflict | 4 | known id, different content |
| 3 | concurrent_pair | 6 | 3 new requests, each sent twice at the same moment |
| 4 | api_down | 6 | the API process is really stopped |
| 5 | mcp_down | 4 | the MCP server process is really stopped |

Phase 1 runs with 4 parallel senders. After phase 5 both services are restarted
and the 16 requests that were expected to fail are sent again (phase 6, counted
separately from the 200). Phase 7 submits the approval forms with a **scripted**
approver: every fourth request is rejected, and the first three requests first
receive one attempt from an approver with the wrong role.

## Measures

1. **Routing**: category, queue, priority and approval flag stored in PostgreSQL
   against the expected values, for every distinct valid request.
2. **Missed approvals**: sensitive requests that got a ticket with no approval.
3. **HTTP answer**: status code against the expected one, for all 200 deliveries.
4. **Duplicates written**: requests with more than one ticket. Target 0.
5. **Errors logged against injected**: failed API attempts in `error_log` against
   the API's own fault log, plus 4 refused connections per request in phase 4;
   and one `workflow_failed` row per failed execution.
6. **Recovery**: transient failures that succeed in the same call; failed requests
   that succeed when sent again.
7. **Latency**: p50 and p95 seen by the sender, by group.

## Known bias

The same project wrote the rules and the test sentences. The sentences were
written after the rules and some avoid the obvious keywords, but this is not a
measure of accuracy on real requests.
