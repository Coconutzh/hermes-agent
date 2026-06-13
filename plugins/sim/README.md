# SIM Plugin

This plugin exposes controlled SIM tools to Hermes. It is a bridge to SIM internal APIs; it does not read SIM databases or construct workflow operations inside Hermes.

## Tools

- `sim_canvas_agent_run`: calls `POST /api/internal/hermes/canvas-agent/run` on the SIM backend.
- `sim_skill_proposal_run`: calls `POST /api/internal/hermes/skill-proposals/run` on the SIM backend. It can list/read published SIM skills and create/submit/compare proposals, but cannot publish, enable, disable, or delete production skills.

## Environment

```bash
SIM_INTERNAL_API_URL=http://127.0.0.1:3000
SIM_SERVICE_TOKEN=replace-with-the-same-token-as-SIM-HERMES_SERVICE_TOKEN
```

## Enablement

The SIM plugin is a standalone plugin, so it must be explicitly enabled in
Hermes `config.yaml`:

```yaml
plugins:
  enabled:
    - sim

platform_toolsets:
  api_server:
    - sim
    - memory
    - skills
    - session_search
```

Keep production API-server toolsets allowlisted. Do not expose terminal, file,
process, code-execution, or unreviewed MCP toolsets to SIM traffic unless the
Hermes container, audit policy, and approval workflow are ready for that
expanded server boundary.

When `plugins.enabled` contains `sim` and `platform_toolsets.api_server` is not
set, Hermes falls back to the safe SIM API-server default above (`sim`, `memory`,
`skills`, `session_search`). Keep the explicit config in production anyway so
deployments remain reviewable and do not depend on implicit defaults.

## Current Modes

- `read_only`: reads canvas summaries and selected node details through SIM Local Canvas Agent Runtime.
- `propose`: asks SIM to produce a proposal summary without writing to the canvas. Mutating proposals return a `pendingActionId`.
- `apply_after_confirm`: executes a previously proposed action only when the user has confirmed and the tool call includes that exact `pendingActionId`; SIM still owns patch execution and verification.

## Boundaries

- Hermes must not connect to the SIM database.
- Hermes must not create low-level workflow operations.
- Hermes must not publish SIM team or organization skills directly.
- Hermes must only submit SIM skill proposals for admin review; SIM owns publish, revision, rollback, and binding changes.
- SIM re-checks user/workspace/workflow permissions on every tool call.
