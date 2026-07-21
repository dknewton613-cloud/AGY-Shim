---
workspaces:
  - default-cli-project
created: 2026-07-16T13:55:00.000Z
modified: 2026-07-21T23:22:00+10:00
author: Sam
---

# Code Review: agy-shim (v0.3 foundation branch; package version 0.2.3)

This note documents review findings for the [agy-shim](file:///D:/CODE-REPO/Tools/AGY-Shim) project on `refactor/v0.3-acp-foundation`. The package version remains `0.2.3`, while this branch already includes the v0.3 M1/M2 ACP-foundation refactors. AGY-Shim bridges an Agent Communication Protocol (ACP) host and the Antigravity CLI (`agy.exe`) on Windows.

## 1. Project Structure Overview

* **Main Application Loop:** [main.py](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/main.py) manages protocol dispatch, session persistence, subprocess execution, database polling, and log audits.
* **Runtime Adapter & Storage:**
  * [runtime/](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/runtime) contains decoupled helpers: [adapter.py](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/runtime/adapter.py), [audit.py](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/runtime/audit.py), [database.py](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/runtime/database.py), [formatting.py](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/runtime/formatting.py), and [process.py](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/runtime/process.py).
  * [session.py](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/session.py) implements lock-protected session persistence.
* **ACP Server & Transport:** 
  * [server.py](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/acp/server.py) implements [JsonRpcServer](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/acp/server.py#L4) to run a generic JSON-RPC loop.
  * [transport.py](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/acp/transport.py) implements [StdioTransport](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/acp/transport.py#L10) to frame JSON-RPC payloads over standard input/output.
* **Compatibility Wrapper:** [clairvoyance.py](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/compatibility/clairvoyance.py) intercepts CLI parameters (e.g. `--version`, `--list-models`) via [handle_discovery_command](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/compatibility/clairvoyance.py#L138) to spoof provider identities (Gemini, Claude, Copilot, etc.) for host integration.
* **Testing Suite:** [tests/](file:///D:/CODE-REPO/Tools/AGY-Shim/tests) provides automated verification tests including E2E and mock environments.

---

## 2. Key Code Patterns & Strengths

### Hybrid LSP/Newline Framing
In [transport.py](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/acp/transport.py), [StdioTransport](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/acp/transport.py#L10) implements a dual-mode reader. It parses incoming stdio payloads dynamically:
* If the line begins with `Content-Length:`, it switches to Language Server Protocol (LSP) framing, parsing headers and reading exactly the declared bytes.
* Otherwise, it degrades to parsing plain newline-delimited JSON.
This allows the same executable to work interchangeably across hosts using different framing conventions.

### Subprocess Safety on Windows
Because standard Python `subprocess.terminate()` does not recursively clean up child processes on Windows, [main.py](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/main.py) implements [terminate_process_tree](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/main.py#L101), which shells out to `taskkill /PID <pid> /T /F`. This reliably kills `agy.exe` and its descendants during cancellations or timeouts, preventing orphaned processes.

### SQLite Database Polling and Protobuf Parsing
Because `agy.exe` does not stream responses natively to stdio, the shim polls the active conversation's SQLite database inside [poll_db_loop](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/main.py#L757).
* The function [extract_text_from_step_payload](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/main.py#L509) implements a raw, dependency-free protobuf varint decoder to unpack text response blocks directly from SQLite blob columns.
* Delta text is computed in real-time and piped back to the IDE host as `session/update` chunks, providing a simulated streaming experience.

---

## 3. Risks & Areas for Improvement

### Monolithic Entry Point (Completed)
* **Status:** ✅ **Resolved in v0.3 Foundation.** Log auditing ([audit.py](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/runtime/audit.py)), SQLite/Protobuf decoders ([database.py](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/runtime/database.py)), subprocess management ([process.py](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/runtime/process.py)), and stream formatting ([formatting.py](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/runtime/formatting.py)) were extracted into [`src/agy_shim/runtime/`](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/runtime/), and session storage was split into [`session.py`](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/session.py).

### Exception Handling & Silent Log Suppression
* **Issue:** Bare `except:` statements in [main.py](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/main.py) (during stream closure) catch `BaseException`, potentially suppressing process termination signals. In addition, log rotation, session file unlock, and Win32 path discovery failures are swallowed silently (`except Exception: pass`).
* **Recommendation:** Replace bare `except:` with explicit `except Exception as e:`, write log rotation errors to `sys.stderr`, and add diagnostic logging for session unlock and path lookup failures.

### Brittle Protobuf Schema Assumptions
* **Issue:** [extract_text_from_step_payload](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/main.py#L509) relies on hardcoded indices (specifically field `20` and subfield `1` in the SQLite binary payload) to extract streamed response text.
* **Recommendation:** While lightweight, any schema update to the Antigravity conversation database will break streaming. Fallbacks are present (falling back to stdout logs), but a schema drift warning should be logged.

### Regex Log Scraping for Errors
* **Issue:** [check_agy_logs_for_error](file:///D:/CODE-REPO/Tools/AGY-Shim/src/agy_shim/main.py#L873) reads the latest `cli-*.log` and uses regex to check for quota issues (`RESOURCE_EXHAUSTED`) or authentication failures. 
* **Recommendation:** Checking text files is fragile. If the CLI error reporting format changes slightly, this scanner will fail to capture the issues, leading to generic exit code errors instead of detailed quota exhaustion warnings.


---

## 4. Test Suite and Verification
The automated suite is well-structured and uses mock fixtures to run offline. [test_e2e.py](file:///D:/CODE-REPO/Tools/AGY-Shim/tests/test_e2e.py) exercises host-facing conversations in both framing modes; [test_acp_transport.py](file:///D:/CODE-REPO/Tools/AGY-Shim/tests/test_acp_transport.py) covers malformed and truncated framing; and [test_security.py](file:///D:/CODE-REPO/Tools/AGY-Shim/tests/test_security.py) covers path containment, authentication-log handling, prompt timeout configuration, and slow-child termination. The current suite passed 43 tests on 2026-07-16. Launcher compilations ([build_launchers.ps1](file:///D:/CODE-REPO/Tools/AGY-Shim/scripts/build_launchers.ps1)) properly invoke `csc.exe` to generate lightweight, native `.exe` wrappers.
