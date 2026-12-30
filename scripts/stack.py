"""Sets up and runs the local stack: PostgreSQL schema, client API, MCP server, n8n.

    python scripts/stack.py init     create .env, load the schema, import the workflows
    python scripts/stack.py up       start the client API, the MCP server and n8n
    python scripts/stack.py down     stop them
    python scripts/stack.py status

Runs on Linux and macOS. Logs and process ids go to .runtime/.
"""
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx
import psycopg

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / ".runtime"
ENV_FILE = ROOT / ".env"
N8N = ROOT / "node_modules" / ".bin" / "n8n"


def settings() -> dict[str, str]:
    """.env values; real environment variables take priority (used in CI)."""
    if not ENV_FILE.exists():
        sys.exit("No .env file. Run: python scripts/stack.py init")
    pairs = (line.split("=", 1) for line in ENV_FILE.read_text().splitlines()
             if line.strip() and not line.startswith("#"))
    return {k: os.environ.get(k, v) for k, v in pairs}


def service_env(cfg: dict[str, str]) -> dict[str, str]:
    return {
        **os.environ, **cfg,
        "FAULT_INJECTION": "1", "FAULT_LOG": str(RUNTIME / "faults.jsonl"),
        "N8N_USER_FOLDER": str(RUNTIME / "n8n"),
        "N8N_LISTEN_ADDRESS": "127.0.0.1", "N8N_HOST": "127.0.0.1",
        "WEBHOOK_URL": f"http://127.0.0.1:{cfg['N8N_PORT']}/",
        # No telemetry or outbound checks
        "N8N_DIAGNOSTICS_ENABLED": "false", "N8N_VERSION_NOTIFICATIONS_ENABLED": "false",
        "N8N_VERSION_NOTIFICATIONS_WHATS_NEW_ENABLED": "false", "N8N_TEMPLATES_ENABLED": "false",
        "N8N_PERSONALIZATION_ENABLED": "false", "N8N_COMMUNITY_PACKAGES_ENABLED": "false",
        "N8N_AI_ENABLED": "false",
    }


def services(cfg):
    py = sys.executable
    return {
        "api": ([py, "-m", "uvicorn", "services.client_api:app", "--port", cfg["API_PORT"]],
                f"http://127.0.0.1:{cfg['API_PORT']}/health"),
        "mcp": ([py, "-m", "services.mcp_server"], f"http://127.0.0.1:{cfg['MCP_PORT']}/mcp"),
        "n8n": ([str(N8N), "start"], f"http://127.0.0.1:{cfg['N8N_PORT']}/healthz/readiness"),
    }


def start(name: str, extra_env: dict[str, str] | None = None) -> None:
    cfg = settings()
    command, url = services(cfg)[name]
    if is_up(url):
        sys.exit(f"{name}: something already answers on {url}")
    log = open(RUNTIME / f"{name}.log", "a")
    process = subprocess.Popen(command, cwd=ROOT, env={**service_env(cfg), **(extra_env or {})},
                               stdout=log, stderr=log, start_new_session=True)
    (RUNTIME / f"{name}.pid").write_text(str(process.pid))
    for _ in range(240):
        if process.poll() is not None:
            sys.exit(f"{name} stopped at startup, see .runtime/{name}.log")
        if is_up(url):
            print(f"{name}: up")
            return
        time.sleep(0.5)
    sys.exit(f"{name} did not become ready, see .runtime/{name}.log")


def is_up(url: str) -> bool:
    try:
        return httpx.get(url, timeout=2).status_code < 500
    except httpx.HTTPError:
        return False


def stop(name: str) -> None:
    pid_file = RUNTIME / f"{name}.pid"
    if not pid_file.exists():
        return
    pid = int(pid_file.read_text())
    pid_file.unlink()
    url = services(settings())[name][1]
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pid, sig)
        except ProcessLookupError:
            break
        for _ in range(40):
            if not is_up(url):
                break
            time.sleep(0.25)
        else:
            continue
        break
    print(f"{name}: stopped")


def n8n_cli(cfg, *args) -> str:
    done = subprocess.run([str(N8N), *args], cwd=ROOT, env=service_env(cfg), capture_output=True, text=True)
    output = done.stdout + done.stderr
    if done.returncode != 0 or re.search(r"^(Error|An error)", output, re.M):
        sys.exit(f"n8n {' '.join(args)} failed:\n{output[-3000:]}")
    return output


def load_schema(cfg) -> None:
    with psycopg.connect(cfg["DATABASE_URL"], autocommit=True) as db:
        for path in sorted((ROOT / "sql").glob("*.sql")):
            db.execute(path.read_text(encoding="utf-8"))
    print("database: schema loaded")


def init() -> None:
    RUNTIME.mkdir(exist_ok=True)
    if not ENV_FILE.exists():
        lines = (ROOT / ".env.example").read_text().splitlines(keepends=True)
        text = "".join(line for line in lines if not line.startswith("#"))
        ENV_FILE.write_text(re.sub("generate", lambda _: secrets.token_hex(24), text))
        ENV_FILE.chmod(0o600)
        print(".env: created with random secrets")
    cfg = settings()
    if "--schema-only" in sys.argv:
        return load_schema(cfg)
    if "--env-only" in sys.argv:
        return
    load_schema(cfg)

    # Credentials are built from .env, imported (n8n encrypts them) and deleted.
    db = psycopg.conninfo.conninfo_to_dict(cfg["DATABASE_URL"])
    credentials = [
        {"id": "intakePostgres01", "name": "Intake PostgreSQL", "type": "postgres",
         "data": {"host": db["host"], "port": int(db.get("port", 5432)), "database": db["dbname"],
                  "user": db["user"], "password": db.get("password", ""), "ssl": "disable"}},
        {"id": "intakeWebhook001", "name": "Intake webhook token", "type": "httpHeaderAuth",
         "data": {"name": "X-Intake-Token", "value": cfg["WEBHOOK_TOKEN"]}},
    ]
    path = RUNTIME / "credentials.json"
    path.touch(mode=0o600)
    try:
        path.write_text(json.dumps(credentials))
        n8n_cli(cfg, "import:credentials", f"--input={path}")
    finally:
        path.unlink()
    for name, wf_id in (("errors", "intakeErrors0001"), ("intake", "intakeMain000001")):
        n8n_cli(cfg, "import:workflow", f"--input={ROOT / 'workflows' / f'{name}.json'}")
        n8n_cli(cfg, "publish:workflow", f"--id={wf_id}")
    print("n8n: credentials and workflows imported, workflows published")


def main() -> None:
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action == "init":
        init()
    elif action == "up":
        for name in ("api", "mcp", "n8n"):
            start(name)
    elif action == "down":
        for name in ("n8n", "mcp", "api"):
            stop(name)
    elif action == "status":
        for name, (_, url) in services(settings()).items():
            print(f"{name}: {'up' if is_up(url) else 'down'}")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
