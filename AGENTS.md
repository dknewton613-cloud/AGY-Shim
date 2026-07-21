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

**M2 live gate - Clairvoyance compatibility**

- `ACP_V03_OK` returned cleanly through a new Gemini Staff turn.
- An interrupted prompt recovered and returned `RECOVERY_OK`.
- `/chat list` returned an immediate unsupported-command error without
  occupying the Staff session.

**M3 - Antigravity runtime adapter**

- Extracted modular runtime package under `src/agy_shim/runtime/`: `adapter.py`, `database.py`, `audit.py`, `process.py`, `formatting.py`, and `session.py`.
- Protobuf schema fallback logging (`protobuf_schema_fallback`) added to address Sam's Risk #2 review finding.
- Prompts now passed via `stdin` (`-p -`) eliminating Windows `[WinError 206]` command-line length limits on long conversation context turns.
- Reduced `main.py` LOC by ~50% to focus purely on ACP request dispatch and server execution.
- Verification: 47 unit/E2E tests pass cleanly.

**M3 live gate - Copilot Staff wrapper validation (2026-07-21)**

- Validated live Staff interaction ("Reese", Copilot wrapper) in Clairvoyance.
- Confirmed resolution of `agy.exe` path fallback and Windows long command-line context streaming.

## Open Risks

- ACP interoperability beyond Clairvoyance is not yet proven.
- Antigravity streaming relies on undocumented CLI and SQLite/protobuf details.
- Existing local untracked wrapper backups and `scratch/` artifacts must not be committed or removed.

## Where We Left Off

- Completed M1, M2, and M3 on `refactor/v0.3-acp-foundation`.
- Sam's code review recommendations ([REVIEW-20260716-Sam.md](file:///D:/CODE-REPO/Tools/AGY-Shim/REVIEW-20260716-Sam.md)) fully addressed.
- Copilot wrapper live host validation confirmed with Staff agent ("Reese") in Clairvoyance on 2026-07-21.
- All 47 automated unit/E2E tests passing.
- Next action: Prepare for M4 / ACP boundary formalization or pull request review.
