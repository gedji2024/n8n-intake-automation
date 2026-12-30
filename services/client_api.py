"""Local REST API with synthetic client data (stands in for a CRM).

Faults can be injected per request id for tests and evaluation. They are only
available when FAULT_INJECTION=1 and every injected fault is written to
FAULT_LOG, which is the ground truth used by the evaluation.
"""
import asyncio
import json
import os
import time
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

CLIENTS = {c["client_id"]: c for c in json.loads(
    (Path(__file__).parent / "clients.json").read_text(encoding="utf-8"))}
TIMEOUT_SLEEP_S = 3.0  # the workflow gives up after 1 s

app = FastAPI(title="Synthetic client API")
faults: dict[str, dict] = {}


class Fault(BaseModel):
    mode: str  # "http_503" or "timeout"
    times: int


@app.get("/health")
def health():
    return {"status": "ok", "clients": len(CLIENTS)}


@app.get("/clients/{client_id}")
async def get_client(client_id: str, x_request_id: str | None = Header(default=None)):
    fault = faults.get(x_request_id or "")
    if fault and fault["times"] > 0:
        fault["times"] -= 1
        if path := os.getenv("FAULT_LOG"):
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"request_id": x_request_id, "mode": fault["mode"],
                                    "at": time.time()}) + "\n")
        if fault["mode"] == "timeout":
            await asyncio.sleep(TIMEOUT_SLEEP_S)
        raise HTTPException(503, "Injected fault")
    if client_id not in CLIENTS:
        raise HTTPException(404, "Unknown client")
    return CLIENTS[client_id]


if os.getenv("FAULT_INJECTION") == "1":
    @app.put("/_faults")
    def set_faults(plan: dict[str, Fault]):
        faults.clear()
        faults.update({k: v.model_dump() for k, v in plan.items()})
        return {"loaded": len(faults)}
