#!/usr/bin/env python3
"""
Entrypoint for the "Quantlix Governed Inference" composite GitHub Action.

Two modes (env QX_MODE):
  provision — create/update + activate an external_model workflow in Quantlix.
              The external model URL + credential ref are stored in Quantlix here;
              they never live in the CI pipeline beyond this provisioning step.
  run       — trigger the workflow and gate the job on the policy result.

Stdlib only (urllib) so the composite Action needs no pip install on the runner.
Inputs arrive as QX_* env vars (see action.yml). Outputs are written to
$GITHUB_OUTPUT. Annotations use ::error:: / ::notice:: so they surface in the UI.
"""
from __future__ import annotations

import json
import os
import ssl
import sys
import urllib.error
import urllib.request
from typing import Any

DEFAULT_REQUEST_TEMPLATE = {
    "model": "byo-model",
    "messages": [{"role": "user", "content": "{prompt}"}],
}


def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or "").strip() or default


def set_output(name: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{name}={value}\n")


def notice(msg: str) -> None:
    print(f"::notice::{msg}")


def die(msg: str, code: int = 1) -> "None":
    print(f"::error::{msg}", file=sys.stderr)
    sys.exit(code)


def request(method: str, url: str, *, api_key: str, body: dict | None = None) -> tuple[int, Any]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json", "X-API-Key": api_key}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=60, context=ctx) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace") if e.fp else ""
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            parsed = {"detail": raw[:800]}
        return e.code, parsed
    except urllib.error.URLError as e:
        return -1, {"error": str(e)}


def api(method: str, base: str, path: str, *, api_key: str, body: dict | None = None) -> Any:
    code, data = request(method, f"{base.rstrip('/')}{path}", api_key=api_key, body=body)
    if code < 200 or code >= 300:
        blob = json.dumps(data)[:1000] if not isinstance(data, str) else data[:1000]
        if code in (400, 404, 422) and "external_model" in blob:
            print(
                "::error::API does not recognize the 'external_model' node — ensure the "
                "Quantlix backend deploy includes the node (WS-A graph + WS-C executor)."
            )
        die(f"{code} {method} {path}: {blob}", code=2)
    return data


# --------------------------------------------------------------------------- #
# Output-surface precondition (egress only logs when apply_to includes "output")
# --------------------------------------------------------------------------- #


def surfaces(config: dict) -> set[str]:
    ctx = config.get("contextual_policy") if isinstance(config, dict) else None
    if not isinstance(ctx, dict):
        return set()
    raw = ctx.get("apply_to")
    if not isinstance(raw, list) or not raw:
        return {"input"}
    return {str(x).strip().lower() for x in raw if isinstance(x, str) and x.strip()}


def ensure_output_surface(base: str, api_key: str, deployment_id: str) -> bool:
    apply_pack = env("QX_APPLY_PACK")
    allow_input_only = env("QX_ALLOW_INPUT_ONLY", "false").lower() == "true"

    dep = api("GET", base, f"/deployments/{deployment_id}", api_key=api_key)
    if "output" in surfaces(dep.get("config") or {}):
        notice("Deployment enforces the output surface — egress will log.")
        return True

    print("::warning::Deployment does not enforce the 'output' surface — only the input event would log.")
    if apply_pack:
        if dep.get("immutable_production_mode"):
            die("deployment is in immutable production mode — apply the pack via a portal "
                "config proposal, then re-run. Refusing to bypass the approval flow.")
        notice(f"Applying enforcement pack '{apply_pack}' to enable the output surface.")
        api("POST", base, f"/deployments/{deployment_id}/apply-pack",
            api_key=api_key, body={"pack_id": apply_pack})
        dep = api("GET", base, f"/deployments/{deployment_id}", api_key=api_key)
        if "output" in surfaces(dep.get("config") or {}):
            notice("Output surface now enabled — egress will log.")
            return True
        die(f"pack '{apply_pack}' applied but output surface still missing — choose a pack "
            "whose contextual_policy.apply_to includes 'output'.")

    if allow_input_only:
        print("::warning::Proceeding input-only (allow-input-only=true). Egress will NOT log.")
        return False
    die("output surface missing. Set apply-pack: <pack_id> (e.g. finance-pack) to enable egress, "
        "or allow-input-only: true to proceed without it.")
    return False  # unreachable


# --------------------------------------------------------------------------- #
# provision
# --------------------------------------------------------------------------- #


def build_graph(deployment_id: str) -> dict:
    if env("QX_REQUEST_TEMPLATE"):
        try:
            template = json.loads(env("QX_REQUEST_TEMPLATE"))
        except json.JSONDecodeError as e:
            die(f"request-template is not valid JSON: {e}")
    else:
        template = DEFAULT_REQUEST_TEMPLATE

    cfg: dict[str, Any] = {
        "deployment_id": deployment_id,
        "endpoint": env("QX_ENDPOINT"),
        "method": env("QX_METHOD", "POST"),
        "prompt_field": env("QX_PROMPT_FIELD", "question"),
        "response_path": env("QX_RESPONSE_PATH", "choices.0.message.content"),
        "request_template": template,
        "timeout_ms": int(env("QX_TIMEOUT_MS", "30000")),
        # egress left implicit → defaults ON.
    }
    cred = env("QX_CREDENTIAL_REF")
    if cred:
        cfg["credential_ref"] = cred
        cfg["auth_header"] = env("QX_AUTH_HEADER", "Authorization")
        cfg["auth_scheme"] = env("QX_AUTH_SCHEME", "Bearer")

    return {
        "nodes": [
            {"node_id": "input", "node_type": "input", "name": "Input"},
            {"node_id": "external_model", "node_type": "external_model",
             "name": "Customer-hosted model", "config": cfg},
            {"node_id": "output", "node_type": "output", "name": "Output"},
        ],
        "edges": [
            {"from": "input", "to": "external_model"},
            {"from": "external_model", "to": "output"},
        ],
    }


def provision(base: str, api_key: str) -> None:
    org_id = env("QX_ORG_ID")
    deployment_id = env("QX_DEPLOYMENT_ID")
    name = env("QX_WORKFLOW_NAME", "external_model — bring-your-own-model")
    prompt_field = env("QX_PROMPT_FIELD", "question")
    if not env("QX_ENDPOINT"):
        die("provision requires 'endpoint' (your externally-hosted model URL).")

    egress_will_log = ensure_output_surface(base, api_key, deployment_id)
    graph = build_graph(deployment_id)

    listed = api("GET", base, f"/workflows?org={org_id}", api_key=api_key)
    workflows = listed.get("workflows") if isinstance(listed, dict) else (listed or [])
    existing = next((w for w in (workflows or []) if w.get("name") == name), None)

    if existing:
        workflow_id = str(existing["workflow_id"])
        row = api("POST", base, f"/workflows/{workflow_id}/versions", api_key=api_key,
                  body={"description": "external_model governed workflow", "graph_definition": graph})
        version = int(row.get("version") or 1)
        notice(f"Versioned workflow {workflow_id} → v{version}.")
    else:
        body = {
            "org_id": org_id,
            "name": name,
            "description": "external_model node: input policy → external call → egress policy.",
            "trigger_type": "manual",
            "input_schema": {"type": "object", "properties": {prompt_field: {"type": "string"}},
                             "required": [prompt_field]},
            "output_schema": {"type": "object", "properties": {"model_output": {"type": "string"}}},
            "graph_definition": graph,
        }
        wf = api("POST", base, "/workflows", api_key=api_key, body=body)
        workflow_id = str(wf["workflow_id"])
        version = int(wf.get("version") or 1)
        notice(f"Created workflow {workflow_id} (v{version}).")

    if env("QX_ACTIVATE", "true").lower() == "true":
        api("POST", base, f"/workflows/{workflow_id}/activate?version={version}", api_key=api_key)
        notice("Workflow activated.")

    set_output("workflow_id", workflow_id)
    set_output("egress_will_log", "true" if egress_will_log else "false")
    print(f"Provisioned workflow_id={workflow_id} v{version} egress_will_log={egress_will_log}")


# --------------------------------------------------------------------------- #
# run
# --------------------------------------------------------------------------- #


def run(base: str, api_key: str) -> None:
    org_id = env("QX_ORG_ID")
    deployment_id = env("QX_DEPLOYMENT_ID")
    workflow_id = env("QX_WORKFLOW_ID")
    prompt_field = env("QX_PROMPT_FIELD", "question")
    if not workflow_id:
        die("run requires 'workflow-id'.")

    if env("QX_INPUT_JSON"):
        try:
            input_payload = json.loads(env("QX_INPUT_JSON"))
        except json.JSONDecodeError as e:
            die(f"input-json is not valid JSON: {e}")
    else:
        input_payload = {prompt_field: env("QX_QUESTION") or "Summarize the latest changes."}

    result = api("POST", base, f"/workflows/{workflow_id}/execute", api_key=api_key,
                 body={"org_id": org_id, "deployment_id": deployment_id, "input_payload": input_payload})

    status = str(result.get("status") or "")
    run_id = str(result.get("parent_run_id") or result.get("run_id") or "")
    trace_id = str(result.get("trace_id") or "")
    print(json.dumps(result, indent=2)[:2000])

    set_output("workflow_id", workflow_id)
    set_output("run_id", run_id)
    set_output("status", status)
    set_output("trace_id", trace_id)

    low = status.lower()
    if low in ("completed", "succeeded"):
        notice(f"Workflow completed (run {run_id}); output passed input + egress policy.")
        return
    fail_on_block = env("QX_FAIL_ON_BLOCK", "true").lower() == "true"
    msg = f"Quantlix workflow ended '{status}' (run {run_id}, trace {trace_id})."
    if low == "blocked":
        msg = f"Quantlix BLOCKED this request (run {run_id}, trace {trace_id})."
    if fail_on_block:
        die(msg)
    print(f"::warning::{msg} (fail-on-block=false, continuing)")


def main() -> None:
    mode = env("QX_MODE").lower()
    base = env("QX_API_BASE", "https://api.quantlix.ai")
    api_key = env("QX_API_KEY")
    if not api_key:
        die("api-key is required.")
    if mode == "provision":
        provision(base, api_key)
    elif mode == "run":
        run(base, api_key)
    else:
        die(f"unknown mode '{mode}' — use 'provision' or 'run'.")


if __name__ == "__main__":
    main()
