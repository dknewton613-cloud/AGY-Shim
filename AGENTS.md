## Graphify

This project supports an optional local knowledge graph at `graphify-out/`.

- For architecture or codebase discovery, run one
  `graphify query "<question>" --budget 800` before targeted source reads.
- If Graphify or its local graph is unavailable, use bounded searches and
  targeted reads.
- Keep Graphify generated output local and ignored.
- After code changes, refresh with
  `graphify update . --force --no-cluster` when Graphify is available.

## Current Status

- Latest public release: `v0.2.3`.
- Active branch: `refactor/v0.3-acp-foundation`.
- Product taxonomy: AGY-Shim is an Antigravity ACP Bridge for any ACP harness.
  Clairvoyance launchers are an optional discovery compatibility layer.
- v0.3 goal: make that boundary explicit without changing current CV behavior.
- Public-facing documentation updates are deferred until the internal
  foundation works through Clairvoyance.
- Detailed plan: `archive/v0.3-project-plan.md`.

## Completed Milestones

**M1 - Foundation and compatibility facade**

- Direct bridge startup is provider-neutral.
- Clairvoyance provider discovery/version/model behavior lives under
  `src/agy_shim/compatibility/clairvoyance.py`.
- Existing `.cmd` and native `.exe` launcher identities remain compatible.
- Verification: 34 tests pass; all six wrapper identities return their
  established versions.

**M2 - ACP transport and server boundary**

- ACP stdio framing and serialized writes live under `src/agy_shim/acp/`.
- The generic JSON-RPC server loop is separate from request dispatch.
- Malformed sizes and truncated message bodies have focused regression tests.
- Verification: 40 tests pass.

**M2 reliability hardening**

- Unsupported slash commands such as `/chat` are rejected before Antigravity
  starts; the existing `/model` interception remains supported.
- Ordinary prompts default to a 900-second execution timeout, configurable with
  `AGY_SHIM_PROMPT_TIMEOUT_SECONDS`.
- Cancellation and timeout terminate the full Windows process tree.
- Verification: 43 tests pass, including a real slow-child timeout test.

## Current Milestone

**M2 live gate - Clairvoyance compatibility**

- Restart Clairvoyance while this branch is checked out.
- Create a new Gemini/AGY-Shim Staff session.
- Verify authentication, prompt response, workspace, memory, and cancellation.
- Do not begin the Antigravity runtime move until this compatibility gate
  passes.

## Open Risks

- `main.py` still combines protocol dispatch, session state, Antigravity
  subprocess execution, database polling, and host compatibility.
- ACP interoperability beyond Clairvoyance is not yet proven.
- Antigravity streaming relies on undocumented CLI and SQLite/protobuf details.
- Existing local untracked wrapper backups and `scratch/` artifacts must not be
  committed or removed.

## Where We Left Off

- Created `refactor/v0.3-acp-foundation` from released `v0.2.3`.
- Ada and Turing completed architecture and compatibility reviews under
  `scratch/v0.3/`.
- M1, M2, and slash-command/timeout hardening are complete.
- Next action: run the live Clairvoyance compatibility gate, then begin M3
  Antigravity runtime extraction.
- Last verified baseline: 43 tests passed; six `.cmd` and six `.exe` discovery
  probes returned expected versions.
- Last verified baseline: 20 deterministic tests passed for v0.2.3.
