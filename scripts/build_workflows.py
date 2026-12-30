"""Generates the two importable n8n workflow files from src/rules.js and the
node definitions below. Run it after changing a rule; a test fails if the JSON
files are out of date.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "workflows"
RULES = (OUT / "src" / "rules.js").read_text(encoding="utf-8").split("if (typeof module")[0].strip()

PG = {"postgres": {"id": "intakePostgres01", "name": "Intake PostgreSQL"}}
WEBHOOK_AUTH = {"httpHeaderAuth": {"id": "intakeWebhook001", "name": "Intake webhook token"}}
API_URL = "http://127.0.0.1:8001"
MCP_URL = "http://127.0.0.1:8002/mcp"


class Workflow:
    def __init__(self, wf_id, name, settings):
        self.data = {"id": wf_id, "name": name, "nodes": [], "connections": {},
                     "settings": {"executionOrder": "v1", **settings}, "active": False}

    def node(self, name, kind, version, pos, params, **extra):
        slug = name.lower().replace(" ", "-").replace("?", "")
        if "." not in kind:
            kind = f"n8n-nodes-base.{kind}"
        self.data["nodes"].append({"id": slug, "name": name, "type": kind, "typeVersion": version,
                                   "position": [pos[0] * 220, pos[1] * 180], "parameters": params, **extra})

    def code(self, name, pos, js, with_rules=False):
        source = f"{RULES}\n\n// ---- node ----\n{js}" if with_rules else js
        self.node(name, "code", 2, pos, {"jsCode": source})

    def sql(self, name, pos, query, values):
        self.node(name, "postgres", 2.9, pos, {
            "operation": "executeQuery", "query": query,
            "options": {"queryReplacement": "={{ [" + ", ".join(values) + "] }}"},
        }, credentials=PG)

    def respond(self, name, pos, code, body):
        self.node(name, "respondToWebhook", 1.5, pos, {
            "respondWith": "json", "responseBody": "={{ JSON.stringify(" + body + ") }}",
            "options": {"responseCode": code}})

    def if_(self, name, pos, expr):
        self.node(name, "if", 2.2, pos, {"conditions": conditions(expr), "options": {}})

    def switch(self, name, pos, expr, values):
        self.node(name, "switch", 3.2, pos, {"rules": {"values": [
            {"conditions": conditions(f"{expr} === '{v}'"), "renameOutput": True, "outputKey": v}
            for v in values]}, "options": {}})

    def link(self, source, *targets):
        """One target per output, in output order. None leaves an output empty."""
        self.data["connections"][source] = {"main": [
            [] if t is None else [{"node": t, "type": "main", "index": 0}] for t in targets]}

    def save(self, filename):
        OUT.joinpath(filename).write_text(
            json.dumps(self.data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def conditions(expr):
    return {"combinator": "and",
            "options": {"caseSensitive": True, "leftValue": "", "typeValidation": "strict", "version": 2},
            "conditions": [{"id": "c1", "leftValue": "={{ " + expr + " }}", "rightValue": "",
                            "operator": {"type": "boolean", "operation": "true", "singleValue": True}}]}


def build_intake():
    w = Workflow("intakeMain000001", "Service request intake", {
        "errorWorkflow": "intakeErrors0001",
        "saveDataErrorExecution": "all", "saveDataSuccessExecution": "all"})
    req = "$('Validate').first().json.request"
    exe = "$execution.id"

    # 1. Receive and validate
    w.node("Request received", "webhook", 2, (0, 0), {
        "httpMethod": "POST", "path": "intake", "authentication": "headerAuth",
        "responseMode": "responseNode", "options": {}},
        webhookId="6d1f0c52-3a55-4a0e-9a31-1f1a5b0c7e01", credentials=WEBHOOK_AUTH)
    w.code("Validate", (1, 0), """const body = $input.first().json.body;
const errors = validateRequest(body);
return [{ json: { valid: errors.length === 0, errors, request: body } }];""", with_rules=True)
    w.if_("Valid?", (2, 0), "$json.valid")
    w.sql("Log rejected request", (3, 2), "SELECT intake.reject_request($1, $2::jsonb, $3::jsonb) AS id",
          [f"typeof {req}?.request_id === 'string' ? {req}.request_id : null",
           f"JSON.stringify({req} ?? null)", "JSON.stringify($json.errors)"])
    w.respond("Respond 422", (4, 2), 422,
              "{ status: 'rejected', errors: $('Validate').first().json.errors }")

    # 2. Idempotency
    w.sql("Claim request id", (3, 0), "SELECT * FROM intake.claim_request($1, $2::jsonb, $3)",
          [f"{req}.request_id", f"JSON.stringify({req})", exe])
    w.switch("New or repeated?", (4, 0), "(['new', 'resumed'].includes($json.outcome) ? 'process' : $json.outcome)",
             ["process", "duplicate", "conflict"])
    w.respond("Respond 200 duplicate", (5, 2), 200,
              f"{{ status: 'duplicate', request_id: {req}.request_id, current_status: $json.current_status }}")
    w.respond("Respond 409", (5, 3), 409,
              f"{{ status: 'conflict', request_id: {req}.request_id, "
              "message: 'This request_id was already used with different content' }")

    # 3. Client data, with retries and backoff
    w.node("Get client from API", "httpRequest", 4.2, (5, 0), {
        "url": f"={API_URL}/clients/{{{{ {req}.client_id }}}}",
        "sendHeaders": True,
        "headerParameters": {"parameters": [{"name": "X-Request-Id", "value": f"={{{{ {req}.request_id }}}}"}]},
        "options": {"timeout": 1000, "response": {"response": {
            "fullResponse": True, "neverError": True, "responseFormat": "json"}}}},
        onError="continueRegularOutput")
    w.code("Assess API call", (6, 0), """// $runIndex counts how many times this node ran in this execution.
return [{ json: assessApiCall($input.first().json, $runIndex + 1) }];""", with_rules=True)
    w.switch("API outcome", (7, 0), "$json.outcome", ["ok", "not_found", "failed"])
    w.sql("Log failed attempt", (7, 2),
          "SELECT intake.log_error($1, $2, 'api_attempt_failed', 'Get client from API', $3, $4, $5) AS id",
          [f"{req}.request_id", exe, "$json.attempt", "$json.http_status", "$json.message"])
    w.if_("Retry?", (8, 2), "$('Assess API call').last().json.retry")
    w.node("Backoff", "wait", 1.1, (6, 1), {
        "amount": "={{ $('Assess API call').last().json.delay_seconds }}", "unit": "seconds"},
        webhookId="6d1f0c52-3a55-4a0e-9a31-1f1a5b0c7e02")
    w.sql("Mark as failed", (9, 3), "SELECT intake.fail_request($1) AS status", [f"{req}.request_id"])
    w.respond("Respond 503", (10, 3), 503,
              f"{{ status: 'failed', request_id: {req}.request_id, "
              "message: 'Client API unavailable. Send the same request again later.' }")
    w.node("Stop with error", "stopAndError", 1, (11, 3), {
        "errorMessage": f"=Client API unavailable after {{{{ $('Assess API call').last().json.attempt }}}} attempts"})

    # 4. Classify, then ask the service catalogue (MCP) who handles it
    w.code("Classify", (8, 0), """const request = $('Validate').first().json.request;
const client = $input.first().json.client ?? null;
return [{ json: { client, ...classify(request, client) } }];""", with_rules=True)
    w.if_("Client known?", (9, 0), "$json.client !== null")
    w.sql("Send to manual triage", (10, 1.5),
          "SELECT * FROM intake.route_request($1, 'manual_review', $2, $3, 'Manual-Triage', $4::jsonb, NULL)",
          [f"{req}.request_id", "$json.category", "$json.priority",
           "JSON.stringify([...$json.rules, 'M1 unknown client'])"])
    w.node("Get policy from MCP", "@n8n/n8n-nodes-langchain.mcpClient", 1.1, (10, 0), {
        "serverTransport": "httpStreamable", "endpointUrl": MCP_URL, "authentication": "none",
        "tool": {"__rl": True, "mode": "id", "value": "get_routing_policy"},
        "inputMode": "json",
        "jsonInput": "={{ JSON.stringify({ category: $json.category, priority: $json.priority }) }}",
        "options": {"timeout": 5000}},
        retryOnFail=True, maxTries=3, waitBetweenTries=500)
    w.code("Decide approval", (11, 0), """const request = $('Validate').first().json.request;
const { client, ...classification } = $('Classify').first().json;
const policy = $input.first().json.structuredContent;
if (!policy || !policy.queue) throw new Error('MCP server returned no routing policy');
return [{ json: { ...classification, policy, ...decideApproval(request, client, classification, policy) } }];""",
           with_rules=True)
    w.if_("Approval needed?", (12, 0), "$json.requires_approval")

    # 5a. Normal request: create the ticket
    w.sql("Create ticket", (13, 1),
          "SELECT * FROM intake.route_request($1, 'routed', $2, $3, $4, $5::jsonb, $6)",
          [f"{req}.request_id", "$json.category", "$json.priority", "$json.policy.queue",
           "JSON.stringify($json.rules)", "$json.policy.sla_hours"])
    w.respond("Respond 201", (14, 1), 201,
              f"{{ status: $json.status, request_id: {req}.request_id, ticket_id: $json.ticket_id, "
              "queue: $json.queue, priority: $json.priority }")

    # 5b. Sensitive request: wait for a person
    w.sql("Ask for approval", (13, -1),
          "SELECT * FROM intake.request_approval($1, $2, $3, $4, $5::jsonb, $6, $7::jsonb, $8, $9, $10)",
          [f"{req}.request_id", "$json.category", "$json.priority", "$json.policy.queue",
           "JSON.stringify($json.rules)", "$json.policy.sla_hours", "JSON.stringify($json.reasons)",
           "$json.approver_role", "$execution.resumeFormUrl", "$json.policy.approval_timeout_seconds"])
    w.respond("Respond 202", (14, -1), 202,
              f"{{ status: 'awaiting_approval', request_id: {req}.request_id, "
              "approver_role: $json.approver_role, "
              "reasons: $('Decide approval').first().json.reasons }")
    w.node("Wait for approver", "wait", 1.1, (15, -1), {
        "resume": "form", "formTitle": "Approval of a sensitive request",
        "formDescription": f"={{{{ {req}.request_id }}}} | client {{{{ {req}.client_id }}}} | "
                           "{{ $('Decide approval').first().json.category }} | "
                           "{{ $('Decide approval').first().json.reasons.join(', ') }} | "
                           "role required: {{ $('Decide approval').first().json.approver_role }}",
        "formFields": {"values": [
            {"fieldLabel": "decision", "fieldType": "dropdown", "requiredField": True,
             "fieldOptions": {"values": [{"option": "approve"}, {"option": "reject"}]}},
            {"fieldLabel": "approver_id", "requiredField": True},
            {"fieldLabel": "comment", "fieldType": "textarea"}]},
        "limitWaitTime": True, "limitType": "atSpecifiedTime",
        "maxDateAndTime": "={{ $('Ask for approval').first().json.expires_at }}",
        "options": {"appendAttribution": False}},
        webhookId="6d1f0c52-3a55-4a0e-9a31-1f1a5b0c7e03")
    w.sql("Apply decision", (16, -1), "SELECT * FROM intake.decide_approval($1, $2, $3, $4, $5)",
          [f"{req}.request_id", "$json.decision ?? null", "$json.approver_id ?? null",
           "$json.comment ?? null", exe])
    w.if_("Wrong approver?", (17, -1), "$json.outcome === 'denied'")

    w.link("Request received", "Validate")
    w.link("Validate", "Valid?")
    w.link("Valid?", "Claim request id", "Log rejected request")
    w.link("Log rejected request", "Respond 422")
    w.link("Claim request id", "New or repeated?")
    w.link("New or repeated?", "Get client from API", "Respond 200 duplicate", "Respond 409")
    w.link("Get client from API", "Assess API call")
    w.link("Assess API call", "API outcome")
    w.link("API outcome", "Classify", "Classify", "Log failed attempt")
    w.link("Log failed attempt", "Retry?")
    w.link("Retry?", "Backoff", "Mark as failed")
    w.link("Backoff", "Get client from API")
    w.link("Mark as failed", "Respond 503")
    w.link("Respond 503", "Stop with error")
    w.link("Classify", "Client known?")
    w.link("Client known?", "Get policy from MCP", "Send to manual triage")
    w.link("Send to manual triage", "Respond 201")
    w.link("Get policy from MCP", "Decide approval")
    w.link("Decide approval", "Approval needed?")
    w.link("Approval needed?", "Ask for approval", "Create ticket")
    w.link("Create ticket", "Respond 201")
    w.link("Ask for approval", "Respond 202")
    w.link("Respond 202", "Wait for approver")
    w.link("Wait for approver", "Apply decision")
    w.link("Apply decision", "Wrong approver?")
    w.link("Wrong approver?", "Wait for approver", None)
    w.save("intake.json")


def build_errors():
    w = Workflow("intakeErrors0001", "Service request intake - errors", {})
    w.node("Execution failed", "errorTrigger", 1, (0, 0), {})
    w.sql("Record failure", (1, 0), "SELECT intake.record_workflow_failure($1, $2, $3) AS request_id",
          ["$json.execution?.id ?? null", "$json.execution?.lastNodeExecuted ?? null",
           "$json.execution?.error?.message ?? 'Unknown error'"])
    w.link("Execution failed", "Record failure")
    w.save("errors.json")


if __name__ == "__main__":
    build_intake()
    build_errors()
