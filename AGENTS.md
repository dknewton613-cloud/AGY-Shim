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

## Completed Milestone

**M1 - Foundation and compatibility facade**

- Direct bridge startup is provider-neutral.
- Clairvoyance provider discovery/version/model behavior lives under
  `src/agy_shim/compatibility/clairvoyance.py`.
- Existing `.cmd` and native `.exe` launcher identities remain compatible.
- Verification: 34 tests pass; all six wrapper identities return their
  established versions.

## Current Milestone

**M2 - ACP transport and server boundary**

- Extract stdio framing and serialized writes from `main.py`.
- Introduce a server composition boundary without moving Antigravity execution
  logic yet.
- Keep direct and Clairvoyance-backed ACP behavior identical.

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
- M1 is complete and ready for a live Clairvoyance smoke test.
- Next action: begin M2 by extracting transport with characterization tests.
- Last verified baseline: 34 tests passed; six `.cmd` and six `.exe` discovery
  probes returned expected versions.
- Last verified baseline: 20 deterministic tests passed for v0.2.3.
