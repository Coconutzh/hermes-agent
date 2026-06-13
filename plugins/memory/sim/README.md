# SIM Memory Provider

SIM-backed Hermes memory provider for durable user preferences and habits.

This provider is intentionally an HTTP adapter. Hermes does not read or write
the SIM database directly. SIM owns service authentication, user/org/workspace
scope checks, content filtering, durable storage, and audit policy.

## Configuration

Set secrets in the Hermes runtime environment:

```bash
SIM_INTERNAL_API_URL=http://127.0.0.1:3000
SIM_SERVICE_TOKEN=replace-with-the-same-token-as-SIM-HERMES_SERVICE_TOKEN
```

Enable the provider in Hermes `config.yaml`:

```yaml
memory:
  provider: sim

platform_toolsets:
  api_server:
    - sim
    - memory
    - skills
    - session_search
```

The SIM tool plugin still needs to be enabled separately when Hermes should
call canvas or Skill Proposal tools:

```yaml
plugins:
  enabled:
    - sim
```

## Required Session Metadata

The provider reads SIM scope from `gateway.session_context` metadata:

```json
{
  "sim": {
    "userId": "user-id",
    "organizationId": "org-id",
    "workspaceId": "optional-workspace-id",
    "traceId": "optional-trace-id",
    "hermesRunId": "optional-run-id"
  }
}
```

If `userId` or `organizationId` is missing, the provider stays inactive and
makes no network calls. It must never fall back to a shared Hermes profile for
SIM production traffic.

## Boundaries

Store only durable user-level information:

- communication style
- content interests
- tool habits
- cross-project workflow habits
- explicit user corrections

Never store:

- secrets, tokens, API keys, cookies, connection strings
- current canvas task state, node ids, pendingActionId, tool result refs
- raw webpage, uploaded file, or canvas full text
- SIM team or organization production rules

Hermes may create memory candidates or explicit user memory writes. SIM remains
the authority that accepts, rejects, stores, and scopes those writes.

## Verification

Run provider-level tests from the Hermes fork:

```bash
.venv\Scripts\python.exe -m pytest tests/plugins/memory/test_sim_provider.py
.venv\Scripts\python.exe -m ruff check plugins/memory/sim/__init__.py tests/plugins/memory/test_sim_provider.py
```

Run SIM service-level memory smoke from the SIM repo after both services are
configured:

```bash
bun run hermes:smoke -- --memory
```
