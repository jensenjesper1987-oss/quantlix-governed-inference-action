# Quantlix Governed Inference — GitHub Action

Run the **full Quantlix runtime control plane** around a model you host elsewhere,
straight from a GitHub workflow: input policy → your model → output (egress) policy,
all logged on one trace (the Shape 2 `external_model` node).

This repository is the **Marketplace-ready, standalone** form of the Action —
`action.yml` lives at the repo root, which is what GitHub Marketplace requires.
(For internal use inside the main Quantlix repo, the same Action also lives at
`actions/quantlix-governed-inference/` and is referenced by path.)

Two modes:

- **`provision`** — create/update + activate the `external_model` workflow in
  Quantlix. The external model URL and credential reference are stored **in
  Quantlix here**, not in your pipeline.
- **`run`** — trigger the workflow and **fail the build if policy blocks** the
  request.

Stdlib-only entrypoint — no `pip install` on the runner.

## Why the model URL isn't in your pipeline

In Shape 2, GitHub calls Quantlix and Quantlix calls your model. So
`EXTERNAL_MODEL_URL` and the model credential are configured once (during
`provision`, or in the portal) and stored server-side. The `run` job needs only a
Quantlix API key and a workflow id — no model secret in CI.

## Usage

### One-time: provision the workflow

```yaml
jobs:
  provision:
    runs-on: ubuntu-latest
    steps:
      - id: qx
        uses: your-org/quantlix-governed-inference-action@v1
        with:
          mode: provision
          api-key: ${{ secrets.QUANTLIX_API_KEY }}
          org-id: ${{ vars.QUANTLIX_ORG_ID }}
          deployment-id: ${{ vars.QUANTLIX_DEPLOYMENT_ID }}
          endpoint: https://your-model.example/v1/chat/completions   # the ONLY place the URL is set
          credential-ref: ${{ vars.QUANTLIX_CREDENTIAL_REF }}        # stored in Quantlix, not a raw key
          apply-pack: finance-pack                                   # enables the 'output' surface so egress logs
      - run: echo "workflow=${{ steps.qx.outputs.workflow-id }} egress=${{ steps.qx.outputs.egress-will-log }}"
```

### Per run: governed inference, gated

```yaml
jobs:
  infer:
    runs-on: ubuntu-latest
    steps:
      - id: qx
        uses: your-org/quantlix-governed-inference-action@v1
        with:
          mode: run
          api-key: ${{ secrets.QUANTLIX_API_KEY }}
          org-id: ${{ vars.QUANTLIX_ORG_ID }}
          deployment-id: ${{ vars.QUANTLIX_DEPLOYMENT_ID }}
          workflow-id: ${{ vars.QUANTLIX_WORKFLOW_ID }}
          question: "Summarize the latest release notes."
      - run: echo "status=${{ steps.qx.outputs.status }} trace=${{ steps.qx.outputs.trace-id }}"
```

## Inputs / outputs

Common: `mode` (required), `api-base`, `api-key` (required), `org-id` (required),
`deployment-id` (required), `workflow-id` (required for `run`).

`provision`: `endpoint` (required), `method`, `response-path`, `prompt-field`,
`credential-ref`, `auth-header`, `auth-scheme`, `timeout-ms`, `request-template`
(JSON, uses `{prompt}`), `workflow-name`, `apply-pack`, `allow-input-only`,
`activate`.

`run`: `input-json` (JSON object) or `question`, `fail-on-block`.

Outputs: `workflow-id`, `run-id`, `status`, `trace-id`, `egress-will-log`.

## Publishing this Action

This folder is meant to be the **root of its own public repo**.

1. Create a new **public** repo (e.g. `quantlix-governed-inference-action`) and push
   the contents of this folder so that `action.yml`, `quantlix_action.py`, `README.md`,
   and `LICENSE` sit at the **repository root**.
2. The CI in `.github/workflows/test.yml` validates `action.yml` and the entrypoint
   on every push — make sure it's green.
3. Tag a release: `git tag -a v1.0.0 -m "v1.0.0" && git push origin v1.0.0`.
4. On GitHub: **Releases → Draft a new release**, choose the tag, and tick
   **"Publish this Action to the GitHub Marketplace"** (requires `action.yml` at
   root, a unique `name`, and a `LICENSE` — all present here). Pick a category
   (e.g. *Deployment* / *Security*).
5. Consumers then reference it as `uses: your-org/quantlix-governed-inference-action@v1`.
   Move a floating `v1` tag to each `v1.x.y` so users can pin to `@v1`.

> Marketplace requires `action.yml` at the repo root — that's the only reason this
> standalone copy exists. Inside the main monorepo, reference the subfolder copy by
> path instead (`uses: your-org/your-repo/actions/quantlix-governed-inference@<ref>`).

### Keeping the two copies in sync

The canonical source is `actions/quantlix-governed-inference/` in the monorepo. Run
`./sync-governed-inference-action.sh` from the monorepo root to copy `action.yml` +
`quantlix_action.py` into this standalone folder, and `./sync-governed-inference-action.sh --check`
in CI to fail the build if they ever drift.

## Prerequisites

- The `external_model` node must be deployed to the Quantlix backend (graph wiring +
  executor). The Action reports a clear error if the API doesn't recognize the node.
- `QUANTLIX_API_KEY` as a repo **secret**; `org-id` / `deployment-id` /
  `workflow-id` as repo **variables**.
- For `provision`: the external model URL, a credential stored in Quantlix, and a
  deployment whose contextual policy covers the `output` surface (or pass
  `apply-pack`).
- This Action reads `parent_run_id` (falling back to `run_id`) from the execute
  response — confirm that matches your Quantlix version.
