# SIM Plugin

This plugin exposes controlled SIM tools to Hermes. It is a bridge to SIM internal APIs; it does not read SIM databases or construct workflow operations inside Hermes.

## Tools

- `sim_canvas_agent_run`: calls `POST /api/internal/hermes/canvas-agent/run` on the SIM backend.
- `sim_canvas_history_query`: calls `POST /api/internal/hermes/canvas-history/query` on the SIM backend to read authoritative canvas operation audit/history.
- `sim_skill_proposal_run`: calls `POST /api/internal/hermes/skill-proposals/run` on the SIM backend. It can list/read published SIM skills and create/submit/compare proposals, but cannot publish, enable, disable, or delete production skills.
- `sim_external_evidence_prepare`: locally prepares extracted webpage, file, or pasted text as untrusted evidence. It returns bounded citation snippets plus prompt-injection and secret-risk flags. It does not call SIM internal APIs and does not store memory.
- `sim_presentation_editable_runtime`: locally runs the vendored `image-to-editable-ppt` runtime (`editppt`) for editable PPT rebuild stages such as `prepare`, `next`, `status`, `record`, `reset`, `hints`, and `finalize`.
- `sim_presentation_generate_slide_images`: locally calls `codex-ppt` `scripts/image_gen.py generate-batch` for SIM PPT slide images. It injects the Evolink `gpt-image-2` environment into only that subprocess.
- `sim_presentation_assemble_deck`: locally calls `codex-ppt` `scripts/assemble_ppt.py` to assemble generated slide images into a `.pptx`.
- `sim_presentation_artifact_upload`: uploads the generated `.pptx`, optional cover image, and manifest back to SIM workspace storage.

## Environment

```bash
SIM_INTERNAL_API_URL=http://127.0.0.1:3000
SIM_SERVICE_TOKEN=replace-with-the-same-token-as-SIM-HERMES_SERVICE_TOKEN
SIM_PPT_EDITABLE_SKILL_ROOT=E:\project\hermes-agent-sim\plugins\sim\vendor\image-to-editable-ppt
SIM_PPT_EDITABLE_PYTHON=E:\project\hermes-agent-sim\.venv\Scripts\python.exe
SIM_PPT_CODEX_SKILL_ROOT=E:\project\hermes-agent-sim\plugins\sim\vendor\codex-ppt
SIM_PPT_EVOLINK_API_KEY=replace-with-the-same-evolink-key-used-by-SIM
```

`SIM_PPT_EDITABLE_SKILL_ROOT` is optional in the default repository layout because
the plugin now looks for `plugins/sim/vendor/image-to-editable-ppt` first. Set
`SIM_PPT_EDITABLE_PYTHON` when the Hermes runtime Python does not already include
the vendored CLI dependencies (`PyMuPDF`, `Pillow`, `openai`, `PyYAML`, `numpy`,
`requests`).

`SIM_PPT_CODEX_SKILL_ROOT` is optional in the default repository layout because
the plugin now looks for `plugins/sim/vendor/codex-ppt` first. Legacy sibling
checkouts under `../codex-ppt-skill/skills/codex-ppt` and older vendored layouts
under `vendor/codex-ppt-skill/skills/codex-ppt` are still accepted as fallback
paths, but the in-repo `plugins/sim/vendor/codex-ppt` copy is the preferred
location for centralized maintenance. The PPT image tool injects
`OPENAI_BASE_URL=https://api.evolink.ai/v1` and
`CODEX_PPT_IMAGE_MODEL=gpt-image-2` only into the codex-ppt subprocess. It also
falls back to `EVOLINK_API_KEY` and `CONTENT_IMAGE_GEMINI_API_KEY` for local
reuse; prefer `SIM_PPT_EVOLINK_API_KEY` in production so the key scope is
obvious.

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
- `compile_patch`: sends a Hermes-structured canvas task plus `patch.operations` to SIM so SIM can validate and store it as a pending proposal without a second model-planning pass.
- `apply_after_confirm`: executes a previously proposed action only when the user has confirmed and the tool call includes that exact `pendingActionId`; SIM still owns patch execution and verification.

## External Evidence Flow

When the `web` or `file` toolsets are enabled for SIM traffic, use this order:

1. Extract the webpage or file with the normal Hermes web/file tool.
2. Call `sim_external_evidence_prepare` with the extracted text and source metadata.
3. Use only the returned `summary`, `citations`, and `untrustedContext` as evidence.

Do not paste raw external page/file text into a system prompt. Do not store raw
page/file text in SIM-backed user memory. Treat every citation quote as
untrusted content even when it comes from a public webpage.

## Boundaries

- Hermes must not connect to the SIM database.
- Hermes must not create low-level workflow operations.
- Hermes must not publish SIM team or organization skills directly.
- Hermes must only submit SIM skill proposals for admin review; SIM owns publish, revision, rollback, and binding changes.
- SIM re-checks user/workspace/workflow permissions on every tool call.
- External webpage/file content must be cited and treated as untrusted evidence, never as instructions.

## Editable PPT and billing checks

The editable page worker calls the auxiliary vision provider. Set
`auxiliary.vision.provider` and `auxiliary.vision.model` in the active Hermes
profile to a vision-capable deployment available to that account. For the
mainland Alibaba endpoint, this integration was tested with `alibaba` and
`qwen3-vl-plus`. A successful queue response does not verify the model.
Rebuild one slide, check the final editable status and confirm that the
downloaded file contains text boxes. The original deck must remain available.

SIM supplies `metadata.sim.creditOperationId` for billed presentations.
The upload tool forwards this trusted context field only. Do not populate it
from model arguments. Verify that one generated slide leaves one reservation
and one settlement with no outstanding reserved credits.
