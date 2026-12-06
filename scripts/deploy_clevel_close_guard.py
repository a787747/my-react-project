#!/usr/bin/env python3
"""Deploy BUG-084 (close refuses while C-level cells are empty) to live.

One workflow changes: `API: Manage Periods`. The close route answers 409
`CLEVEL_COVERAGE_INCOMPLETE` while any in-scope, C-level-evaluable participant
has an empty `c_level_only` cell, unless the body carries
`acknowledge_clevel_gap: true`. The stored numbers are unchanged: on live H1
rows the acknowledged INSERT is byte-identical to the pre-change node's.

Refusals, before anything is written:
  * `EPE: Auth Guard` must carry its frozen updatedAt;
  * live `API: Manage Periods` must still carry the updatedAt this change was
    built against (nobody else edited it in between);
  * H1 (id 2) must still be active and `period_results` empty — the guard is
    pointless after close.

The live workflow JSON is written to backups/ before the PUT.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
WORKFLOW_DIR = REPO / "n8n_workflows"
BACKUP_DIR = REPO / "backups" / "2026-12-06-bug084"
AUTH_GUARD_ID = "L0Zr7nVa8O5YWXd3"
AUTH_GUARD_UPDATED_AT = "2026-08-18T16:34:30.674Z"
POSTGRES_CREDENTIAL_ID = "VNbfkY8IKbEzn88B"
SSH_HOST = "root@92.51.45.147"
WORKFLOW_ID = "M9ljMDdO1mIl8m1h"
WORKFLOW_UPDATED_AT = "2026-08-26T08:52:44.784Z"
EXPORT_NAME = "API_ Manage Periods.json"


def request(method: str, url: str, api_key: str,
            payload: dict[str, Any] | None = None) -> dict[str, Any]:
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"X-N8N-API-KEY": api_key, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=90) as response:
            raw = response.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        raise SystemExit(f"{method} {url} failed: {exc.code} {body[:1200]}") from exc


def live_sql(statement: str) -> str:
    result = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", SSH_HOST,
         "docker exec -i postgres_n8n psql -U admin -d epe_2026 -v ON_ERROR_STOP=1 -tA"],
        input=statement.encode(), capture_output=True)
    if result.returncode:
        raise SystemExit((result.stderr or result.stdout).decode("utf-8", "replace"))
    return result.stdout.decode().strip()


def generate() -> dict[str, Any]:
    directory = Path(tempfile.mkdtemp(prefix="epe-bug084-deploy-"))
    subprocess.run(
        [sys.executable, str(REPO / "scripts" / "build_route_guard_workflows.py"),
         "--postgres-credential-id", POSTGRES_CREDENTIAL_ID,
         "--guard-workflow-id", AUTH_GUARD_ID,
         "--output-directory", str(directory)],
        check=True, capture_output=True, cwd=REPO)
    return json.loads((directory / "manage-periods.json").read_text())


def comparable(workflow: dict[str, Any]) -> dict[str, Any]:
    settings = workflow.get("settings") or {}
    return {
        "name": workflow.get("name"),
        "nodes": workflow.get("nodes") or [],
        "connections": workflow.get("connections") or {},
        "settings": {
            key: settings.get(key)
            for key in ("executionOrder", "saveDataErrorExecution",
                        "saveDataSuccessExecution", "saveManualExecutions")
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n8n-url", default=os.environ.get("N8N_URL", "http://127.0.0.1:25678"))
    parser.add_argument("--api-key", default=os.environ.get("N8N_API_KEY", ""))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if not args.api_key:
        raise SystemExit("N8N_API_KEY is required")
    base = args.n8n_url.rstrip("/")

    state = json.loads(live_sql("""
      SELECT json_build_object(
        'h1_status', (SELECT status FROM performance_db.evaluation_periods WHERE id = 2),
        'h1_active', (SELECT is_active FROM performance_db.evaluation_periods WHERE id = 2),
        'results', (SELECT count(*) FROM performance_db.period_results)
      )
    """))
    expected = {"h1_status": "active", "h1_active": True, "results": 0}
    if state != expected:
        raise SystemExit(f"Refusing deploy: live state differs\nactual={state}\nexpected={expected}")

    if request("GET", f"{base}/api/v1/workflows/{AUTH_GUARD_ID}", args.api_key).get("updatedAt") \
            != AUTH_GUARD_UPDATED_AT:
        raise SystemExit("Refusing deploy: Auth Guard updatedAt moved")

    source = generate()
    live = request("GET", f"{base}/api/v1/workflows/{WORKFLOW_ID}", args.api_key)
    if live.get("name") != source.get("name"):
        raise SystemExit(f"live name {live.get('name')!r} != generated {source.get('name')!r}")
    if live.get("updatedAt") != WORKFLOW_UPDATED_AT:
        raise SystemExit(
            f"Refusing deploy: {WORKFLOW_ID} updatedAt {live.get('updatedAt')} "
            f"!= {WORKFLOW_UPDATED_AT}; someone changed it since this build was checked")

    entry: dict[str, Any] = {
        "id": WORKFLOW_ID,
        "name": live.get("name"),
        "changed": comparable(live) != comparable(source),
        "active_before": bool(live.get("active")),
        "updatedAt_before": live.get("updatedAt"),
    }
    if args.apply and entry["changed"]:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup = BACKUP_DIR / f"manage_periods_live_before_{stamp}.json"
        backup.write_text(json.dumps(live, ensure_ascii=False, indent=2) + "\n")
        entry["backup"] = str(backup.relative_to(REPO))
        payload = {
            "name": source.get("name"),
            "nodes": source.get("nodes") or [],
            "connections": source.get("connections") or {},
            "settings": {**(live.get("settings") or {}), **(source.get("settings") or {})},
            "staticData": live.get("staticData"),
        }
        request("PUT", f"{base}/api/v1/workflows/{WORKFLOW_ID}", args.api_key, payload)
        updated = request("GET", f"{base}/api/v1/workflows/{WORKFLOW_ID}", args.api_key)
        if comparable(updated) != comparable(source):
            raise SystemExit("graph differs after PUT")
        if bool(updated.get("active")) != entry["active_before"]:
            raise SystemExit("active state changed")
        entry.update({
            "active_after": bool(updated.get("active")),
            "updatedAt_after": updated.get("updatedAt"),
        })
        (WORKFLOW_DIR / EXPORT_NAME).write_text(
            json.dumps(updated, ensure_ascii=False, indent=2) + "\n")
        entry["export_refreshed"] = EXPORT_NAME
        if request("GET", f"{base}/api/v1/workflows/{AUTH_GUARD_ID}", args.api_key).get("updatedAt") \
                != AUTH_GUARD_UPDATED_AT:
            raise SystemExit("Auth Guard changed during deployment")

    print(json.dumps({"applied": args.apply, "preconditions": state, "update": entry},
                     ensure_ascii=False, indent=2))
    if not args.apply:
        print("read-only; re-run with --apply", file=sys.stderr)


if __name__ == "__main__":
    main()
