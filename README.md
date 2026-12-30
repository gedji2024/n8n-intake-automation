# n8n-intake-automation

Service requests arrive by webhook. An n8n workflow checks them, adds client data,
decides which team handles them, asks a person to approve the sensitive ones, and
writes the result to PostgreSQL.

This is a personal project by Georges Parfait Djimefo Kapen, built with AI
assistance. All data is synthetic. It has never been used in production or for a
client. **There is no LLM in it**: classification uses explicit keyword rules.

![The intake workflow in n8n](docs/images/workflow.png)

## What the workflow does

1. **Validate** the request. A bad one gets HTTP 422 and is logged.
2. **Claim the request id** in PostgreSQL. The same request sent twice gives one
   ticket. The same id with different content gets HTTP 409.
3. **Get the client** from a local REST API (FastAPI). On a timeout or 5xx error it
   tries 4 times, waiting 0.5 s, 1 s, then 2 s. An unknown client goes to manual triage.
4. **Classify** with ordered rules in [`rules.js`](workflows/src/rules.js), then
   **ask the service catalogue** for the queue, the deadline and the approval policy.
   The catalogue is a local MCP server (official Python SDK), called with n8n's own
   MCP Client node.
5. **Normal request:** create the ticket, answer HTTP 201.
   **Sensitive request:** answer HTTP 202 and wait up to 72 hours on an n8n form. Only
   an approver with the right role can decide. No ticket exists before approval.
6. **If anything fails**, a second workflow records it in `error_log` and marks the
   request as failed. Sending the same request again then resumes it.

A one-page process note for business readers is in French:
[docs/note-processus.md](docs/note-processus.md).

## Results

200 synthetic deliveries, first run, in a Linux sandbox with 4 CPUs and 8 GB of RAM.
The [plan](evaluation/PLAN.md), the dataset and the scripts were committed before the
run. The rules were not adjusted afterwards. A second run from a clean clone gave the
same counts; only latency changed (p50 93 ms, p95 316 ms without faults).

**The reliability part held:**

| Measure | Result |
|---|---|
| Requests with more than one ticket | 0 |
| Repeat deliveries caught | 17 of 17 |
| Invalid requests logged | 22 of 22 |
| Failed API attempts logged / injected | 72 / 72 |
| Failed executions logged | 16 of 16 |
| Temporary API failures recovered in the same call | 12 of 12 |
| Failed requests that succeeded when sent again | 16 of 16 |
| Latency without faults (126 requests) | p50 103 ms, p95 319 ms |
| Latency of all 200, waits between retries included | p50 103 ms, p95 3,653 ms |

**The keyword rules are the weak part:**

| Measure | Result |
|---|---|
| Correct queue | 119 of 161 (73.9%) |
| Correct priority | 144 of 161 (89.4%) |
| Category, queue, priority and approval all correct | 100 of 161 (62.1%) |
| **Sensitive requests that skipped approval** | **4 of 30** |

- Of the 42 requests with a wrong queue, 38 fell into manual triage, where a person
  would have to sort them, and 4 went to the wrong team.
- Of the 4 missed approvals, 3 also fell into manual triage. One was worse: "Give me
  access with full control over every account" went straight to IT, because the rule
  looks for words such as "administrator" and not for "full control".
- "As soon as possible" was not recognised as urgent. The rules only know words
  such as "urgent" and "asap".

These rules are not good enough to protect sensitive requests on their own. The next
step would be a required category field on the form, or a text classifier, tested on
**new** sentences: this dataset is no longer a fair test once its mistakes are known.

Every mistake is listed in [results/summary.md](results/summary.md), and the raw
outputs are in [results/raw/](results/raw/). A test recalculates the published summary
from the raw files.

## Run it

You need Linux or macOS, Python 3.12+, Node 24+, PostgreSQL server binaries and about
2.5 GB of disk for n8n. No account or API key is needed. It was only run on Linux.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
npm ci                                  # n8n 2.50.21, pinned

python scripts/stack.py init --env-only # .env with random secrets
bash scripts/local_postgres.sh start    # or set DATABASE_URL in .env to your own server
python scripts/stack.py init            # schema, credentials, workflows
python scripts/stack.py up              # API :8001, MCP :8002, n8n :5678
```

`init` drops and recreates the `intake` schema. Send a request:

```bash
curl -X POST http://127.0.0.1:5678/webhook/intake \
  -H "X-Intake-Token: $(grep WEBHOOK_TOKEN .env | cut -d= -f2)" \
  -H "Content-Type: application/json" \
  -d '{"request_id":"REQ-DEMO-1","client_id":"CL-0007","channel":"email",
       "subject":"Refund request","description":"We cancelled the training session.","amount":2500}'
```

It answers `awaiting_approval`. The form link is in the view `intake.pending_approvals`;
the approver ids are in `intake.approvers` (here, `APP-FINANCE`).

<img src="docs/images/approval-form.png" alt="Approval form" width="360">

Tests and evaluation:

```bash
pytest -m "not e2e"                          # rules, SQL, services, files
pytest -m e2e                                # through the running n8n (about 1 minute)
python scripts/stack.py init --schema-only   # empty the tables first
python evaluation/run.py && python evaluation/report.py
python scripts/stack.py down
```

A new run overwrites `results/`. Expect the same counts and different latency.

## Files

| Path | Content |
|---|---|
| `workflows/*.json` | The two n8n workflows, ready to import. Credentials are references only. |
| `workflows/src/rules.js` | Business rules. `scripts/build_workflows.py` copies them into the JSON. |
| `sql/` | Tables and the functions that do every write |
| `services/` | Client API and MCP server |
| `scripts/stack.py` | Setup, start and stop |
| `evaluation/`, `results/` | Plan, dataset, runner, raw outputs, summary |
| `tests/` | pytest, including tests through the live workflow |

A test exports the workflows from the running n8n and checks that they match the
committed JSON. CI runs all of the tests, n8n included, against a PostgreSQL service.

## Limits

- The rules and the test sentences come from the same project. The routing figures
  describe this dataset, not real requests.
- The approver was a script in the evaluation. No person was timed or observed.
- The approver types their own id on the form. The link is signed, but there is no
  login, so the role check does not prove who is answering.
- Nobody is notified of a pending approval, and a refused approver sees the same
  confirmation page as an accepted one.
- A failed MCP call is retried 3 times, 0.5 s apart, with no increasing delay. Only
  the final failure is logged.
- If PostgreSQL itself is down, the error log is down too. This case was not tested.
- A request with broken JSON is refused by n8n before the workflow starts, so it is
  not in `rejected_requests`.
- An unknown client goes to manual triage without an approval step, even if the text looks
  sensitive.
- One n8n process, light load (4 senders in parallel). This is not a load test.
- n8n's telemetry, version checks and templates are turned off in `stack.py`. Network
  traffic was not audited.

## Licence

This project is under the [MIT licence](LICENSE). n8n is installed separately and has
its own licence, the Sustainable Use License.
