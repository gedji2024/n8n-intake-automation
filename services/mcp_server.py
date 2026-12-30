"""Local MCP server exposing the service catalogue as one tool.

The catalogue (who handles what, how fast, who approves) is kept outside the
workflow so a business owner can change it without editing n8n.
"""
import os
from typing import Literal

from mcp.server import MCPServer
from pydantic import BaseModel

Category = Literal["ACCESS", "INCIDENT", "BILLING", "REFUND", "DATA_CHANGE",
                   "DATA_DELETION", "HR_CONFIDENTIAL", "GENERAL"]
Priority = Literal["P1", "P2", "P3"]


class RoutingPolicy(BaseModel):
    category: str
    queue: str
    sla_hours: int
    approver_role: str
    always_needs_approval: bool
    approval_above_amount: float | None
    approval_timeout_seconds: int


# queue, approver role, always needs approval, approval above this amount (CAD)
CATALOGUE = {
    "ACCESS": ("IT-Access", "security_manager", False, None),
    "INCIDENT": ("IT-Support", "security_manager", False, None),
    "BILLING": ("Finance-Billing", "finance_manager", False, None),
    "REFUND": ("Finance-Refunds", "finance_manager", False, 1000.0),
    "DATA_CHANGE": ("Data-Quality", "privacy_officer", False, None),
    "DATA_DELETION": ("Privacy-Office", "privacy_officer", True, None),
    "HR_CONFIDENTIAL": ("HR-Confidential", "hr_manager", True, None),
    "GENERAL": ("Manual-Triage", "account_manager", False, None),
}
SLA_HOURS = {"P1": 4, "P2": 24, "P3": 72}

server = MCPServer("service-catalogue", version="1.0.0")


@server.tool()
def get_routing_policy(category: Category, priority: Priority) -> RoutingPolicy:
    """Return the queue, SLA and approval policy for a request category."""
    queue, role, always, above = CATALOGUE[category]
    return RoutingPolicy(
        category=category, queue=queue, sla_hours=SLA_HOURS[priority], approver_role=role,
        always_needs_approval=always, approval_above_amount=above,
        approval_timeout_seconds=int(os.getenv("APPROVAL_TIMEOUT_SECONDS", 72 * 3600)),
    )


if __name__ == "__main__":
    server.run("streamable-http", host="127.0.0.1", port=int(os.getenv("MCP_PORT", "8002")),
               stateless_http=True)
