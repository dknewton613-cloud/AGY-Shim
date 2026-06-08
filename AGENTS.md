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
- v0.3 goal: separate the host-neutral ACP bridge, Antigravity runtime adapter,
  and Clairvoyance discovery compatibility without changing current behavior.
- Public-facing documentation updates are deferred until the internal
  foundation works through Clairvoyance.
- Detailed plan: `archive/v0.3-project-plan.md`.

## Current Milestone

**M1 - Foundation and compatibility facade**

- Extract generic ACP framing/workspace helpers from `main.py`.
- Extract Clairvoyance provider discovery/version/model behavior.
- Keep the existing launcher command and all v0.2.3 behavior compatible.
- Required gate: deterministic suite green, then live Clairvoyance smoke test.

## Open Risks

- `main.py` still combines protocol dispatch, session state, Antigravity
  subprocess execution, database polling, and host compatibility.
- ACP interoperability beyond Clairvoyance is not yet proven.
- Antigravity streaming relies on undocumented CLI and SQLite/protobuf details.
- Existing local untracked wrapper backups and `scratch/` artifacts must not be
  committed or removed.

## Where We Left Off

- Created `refactor/v0.3-acp-foundation` from released `v0.2.3`.
- Recruited Ada for architecture analysis and Turing for compatibility review;
  their outputs will be under `scratch/v0.3/`.
- Next action: implement M1 after reconciling those reviews with the current
  source and test contracts.
- Last verified baseline: 20 deterministic tests passed for v0.2.3.
