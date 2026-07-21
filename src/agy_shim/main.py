"""ACP-to-Antigravity bridge used by the AGY-Shim Windows wrappers.

The process serves JSON-RPC over stdio, manages ACP sessions, launches
``agy.exe``, and streams response records from Antigravity's conversation
database. It relies on undocumented Antigravity formats and currently launches
the agent with permission checks bypassed; see SECURITY.md before use.
"""

import sys
import os
import json
import uuid
import time
import sqlite3
import subprocess
import threading
import datetime
import contextlib
import urllib.parse
import urllib.request
import hashlib
import re
from pathlib import Path

try:
    from agy_shim.acp.server import JsonRpcServer
    from agy_shim.acp.transport import StdioTransport
    from agy_shim.compatibility.clairvoyance import (
        agent_info as clairvoyance_agent_info,
        extract_provider as extract_clairvoyance_provider,
        handle_discovery_command,
        provider_models as clairvoyance_provider_models,
    )
    from agy_shim.runtime.adapter import AntigravityRuntime
    from agy_shim.runtime.audit import check_agy_logs_for_error
    from agy_shim.runtime.database import (
        extract_text_from_step_payload,
        get_conversation_snapshot,
        get_max_step_idx,
        get_proto_field,
        has_proto_field,
        read_response_from_db,
        read_varint,
        scan_for_new_conv,
    )
    from agy_shim.runtime.formatting import (
        compute_safe_stream_delta,
        escape_plain_text_backslashes,
        get_stable_raw_text,
    )
    from agy_shim.runtime.process import (
        build_child_environment,
        find_agy_path,
        get_prompt_timeout_seconds,
        inject_peer_messaging_guidance,
        terminate_process_tree as _runtime_terminate_process_tree,
        unsupported_slash_command,
        verify_platform,
    )
    from agy_shim.session import ConversationIdHolder, SessionStore as _BaseSessionStore
    from agy_shim.version import VERSION
except ModuleNotFoundError:
    # Launchers execute this file directly from a source checkout.
    from acp.server import JsonRpcServer
    from acp.transport import StdioTransport
    from compatibility.clairvoyance import (
        agent_info as clairvoyance_agent_info,
        extract_provider as extract_clairvoyance_provider,
        handle_discovery_command,
        provider_models as clairvoyance_provider_models,
    )
    from runtime.adapter import AntigravityRuntime
    from runtime.audit import check_agy_logs_for_error
    from runtime.database import (
        extract_text_from_step_payload,
        get_conversation_snapshot,
        get_max_step_idx,
        get_proto_field,
        has_proto_field,
        read_response_from_db,
        read_varint,
        scan_for_new_conv,
    )
    from runtime.formatting import (
        compute_safe_stream_delta,
        escape_plain_text_backslashes,
        get_stable_raw_text,
    )
    from runtime.process import (
        build_child_environment,
        find_agy_path,
        get_prompt_timeout_seconds,
        terminate_process_tree as _runtime_terminate_process_tree,
        unsupported_slash_command,
        verify_platform,
    )
    from session import ConversationIdHolder, SessionStore as _BaseSessionStore
    from version import VERSION


# Keep generated runtime logs together when running from a checkout.
PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(os.path.dirname(PACKAGE_DIR))
LOG_FILE = os.environ.get(
    "AGY_SHIM_LOG_FILE",
    os.path.join(PROJECT_ROOT, "logs", "gemini_shim.log"),
)

log_lock = threading.Lock()

# Global busy slot tracking for prompt execution
prompt_running = False
prompt_lock = threading.Lock()

# Global cancellation tracking (maps session_id -> boolean)
cancellation_events = {}
cancellation_events_lock = threading.Lock()


def opaque_id(value):
    if not value:
        return "none"
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:12]


def error_category(exc):
    return type(exc).__name__


def log_event(event, **fields):
    """Write a privacy-safe lifecycle event.

    Callers must pass only bounded metadata such as counts, exit codes, method
    names, and already-hashed identifiers. Prompts, paths, command lines,
    subprocess output, and exception messages are intentionally excluded.
    """
    try:
        timestamp = datetime.datetime.now().isoformat()
        log_dir = os.path.dirname(os.path.abspath(LOG_FILE))
        os.makedirs(log_dir, exist_ok=True)
        safe_event = re.sub(r"[^a-z0-9_.-]", "_", str(event).lower())[:64]
        safe_fields = []
        safe_methods = {
            "initialize",
            "session/cancel",
            "session/load",
            "session/new",
            "session/prompt",
            "session/set_config_option",
            "session/set_model",
            "shutdown",
        }
        safe_string_fields = {"conversation", "error", "method", "session", "command"}
        for key, value in sorted(fields.items()):
            safe_key = re.sub(r"[^a-z0-9_]", "_", str(key).lower())[:32]
            if isinstance(value, bool):
                safe_value = str(value).lower()
            elif isinstance(value, (int, float)):
                safe_value = str(value)
            elif value is None:
                safe_value = "none"
            elif safe_key not in safe_string_fields:
                safe_value = "redacted"
            elif safe_key == "method":
                safe_value = value if value in safe_methods else "unknown"
            else:
                safe_value = re.sub(r"[^A-Za-z0-9_.:/-]", "_", str(value))[:80]
            safe_fields.append(f"{safe_key}={safe_value}")
        suffix = f" {' '.join(safe_fields)}" if safe_fields else ""
        with log_lock:
            if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 5 * 1024 * 1024:
                bak_file = LOG_FILE + ".bak"
                try:
                    if os.path.exists(bak_file):
                        os.remove(bak_file)
                    os.rename(LOG_FILE, bak_file)
                except Exception:
                    pass
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(f"[{timestamp}] {safe_event}{suffix}\n")
    except Exception:
        pass


log_event("shim_started")


def transport_error(event, error):
    log_event(event, error=error_category(error))


transport = StdioTransport(
    sys.stdin.buffer,
    sys.stdout.buffer,
    on_error=transport_error,
)

read_message = transport.read_message
write_message = transport.write_message


def terminate_process_tree(proc):
    return _runtime_terminate_process_tree(proc, log_func=log_event)


runtime_adapter = AntigravityRuntime(log_func=log_event, opaque_func=opaque_id)


class SessionStore(_BaseSessionStore):
    def __init__(self):
        super().__init__(log_func=log_event)



def extract_workspace_from_initialize(params):
    root_path = params.get("rootPath")
    if root_path:
        root_path = os.path.abspath(root_path)
        if os.path.isdir(root_path):
            return root_path
            
    def file_uri_to_path(uri):
        if not uri:
            return None
        parsed = urllib.parse.urlparse(uri)
        if parsed.scheme != "file":
            return None
        path = urllib.request.url2pathname(parsed.path)
        if parsed.netloc and parsed.netloc.lower() != "localhost":
            path = f"//{parsed.netloc}{path}"
        return os.path.abspath(path)

    root_uri_path = file_uri_to_path(params.get("rootUri"))
    if root_uri_path and os.path.isdir(root_uri_path):
        return root_uri_path
            
    folders = params.get("workspaceFolders")
    if folders and isinstance(folders, list) and len(folders) > 0:
        folder_path = file_uri_to_path(folders[0].get("uri"))
        if folder_path and os.path.isdir(folder_path):
            return folder_path
                
    return None

# Protobuf Varint and Field Parsers
# Active processes tracking
active_processes = {}
active_processes_lock = threading.Lock()

def send_update_notification(session_id, text):
    msg = {
        "jsonrpc": "2.0",
        "method": "session/update",
        "params": {
            "sessionId": session_id,
            "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {
                    "type": "text",
                    "text": text
                }
            }
        }
    }
    write_message(msg)

def poll_db_loop(session_id, conversations_dir, holder, stop_event):
    runtime_adapter.poll_db_loop(
        session_id=session_id,
        conversations_dir=conversations_dir,
        holder=holder,
        stop_event=stop_event,
        send_update_func=send_update_notification,
        active_processes=active_processes,
        active_processes_lock=active_processes_lock,
    )


def handle_prompt(req_id, params, session_store, conversations_dir):
    session_id = params.get("sessionId")
    if not session_id:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32602, "message": "missing sessionId"}
        }
        
    if os.environ.get("AGY_SHIM_ALLOW_BYPASS") != "1":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {
                "code": -32000,
                "message": "Error: Safe-mode active. AGY_SHIM_ALLOW_BYPASS=1 is required to run prompts bypassing interactive permission checks."
            }
        }
        
    sess_data = session_store.get_session(session_id)
    if sess_data is None:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32000, "message": f"unknown sessionId: {session_id}"}
        }
        
    conversation_id = sess_data.get("conversation_id")
    last_step_idx = sess_data.get("last_step_idx", -1)
    if conversation_id:
        db_max_idx = get_max_step_idx(conversations_dir, conversation_id)
        if db_max_idx > last_step_idx:
            last_step_idx = db_max_idx
            
    prompt_list = params.get("prompt", [])
    prompt_text = "\n".join([p.get("text", "") for p in prompt_list if p.get("type") == "text"])
    prompt_text = prompt_text.strip()
    prompt_text = inject_peer_messaging_guidance(prompt_text)
    
    prompt_command = (
        prompt_text.split(None, 1)[0].lower()
        if prompt_text.startswith("/")
        else None
    )
    if prompt_command == "/model":
        log_event("model_command_intercepted", prompt=prompt_text)
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "stopReason": "end_turn"
            }
        }

    slash_command = unsupported_slash_command(prompt_text)
    if slash_command:
        log_event("unsupported_slash_command", command=slash_command)
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {
                "code": -32000,
                "message": (
                    f"Error: Unsupported slash command: {slash_command}. "
                    "Slash commands are host- or provider-specific and are "
                    "not forwarded to Antigravity."
                ),
            },
        }
        
    before_snapshot = get_conversation_snapshot(conversations_dir)
    
    agy_exe = find_agy_path()
    args = [agy_exe]
    
    cwd = session_store.get_workspace() or os.getcwd()
    if not os.path.exists(cwd):
        cwd = os.getcwd()

    args.extend(["--add-dir", cwd])
    
    if conversation_id:
        args.extend(["--conversation", conversation_id])

    # Cap prompt_text to 24,000 characters to prevent Windows CreateProcess 32,767 command-line length limit (WinError 206)
    if len(prompt_text) > 24000:
        prompt_text = prompt_text[-24000:]

    args.extend(["-p", prompt_text])
    args.append("--dangerously-skip-permissions")
    
    log_event(
        "subprocess_starting",
        session=opaque_id(session_id),
        continuing=bool(conversation_id),
        prompt_chars=len(prompt_text),
    )
    
    stop_event = threading.Event()
    holder = ConversationIdHolder(conversation_id, last_step_idx)
    prompt_timeout = get_prompt_timeout_seconds()
    prompt_deadline = time.monotonic() + prompt_timeout
    prompt_timed_out = False
    
    poll_thread = threading.Thread(
        target=poll_db_loop,
        args=(session_id, conversations_dir, holder, stop_event)
    )
    poll_thread.start()
    
    try:
        # Check cancellation before spawn
        with cancellation_events_lock:
            is_cancelled = cancellation_events.get(session_id, False)
        if is_cancelled:
            raise Exception("cancelled_before_spawn")
            
        try:
            proc = subprocess.Popen(
                args,
                cwd=cwd,
                env=build_child_environment(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace"
            )
        except Exception as e:
            log_event("subprocess_spawn_failed", error=error_category(e))
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": f"failed to run agy ({agy_exe}): {e}"}
            }
            
        # Check cancellation immediately after spawn
        with active_processes_lock:
            with cancellation_events_lock:
                is_cancelled = cancellation_events.get(session_id, False)
            if is_cancelled:
                terminate_process_tree(proc)
                proc.wait()
                raise Exception("cancelled_after_spawn")
            active_processes[session_id] = proc
            
        # Bind conversation ID in background if not already bound
        new_conv_id = None
        if not conversation_id:
            while proc.poll() is None and not new_conv_id:
                if time.monotonic() >= prompt_deadline:
                    prompt_timed_out = True
                    terminate_process_tree(proc)
                    break
                new_conv_id = scan_for_new_conv(conversations_dir, before_snapshot)
                if new_conv_id:
                    log_event(
                        "conversation_detected",
                        conversation=opaque_id(new_conv_id),
                    )
                    holder.set(new_conv_id)
                    break
                time.sleep(0.1)
                
        # Stderr logging thread
        def log_stderr(stream):
            line_count = 0
            try:
                for line in stream:
                    if line.strip():
                        line_count += 1
            except Exception as e:
                log_event("stderr_drain_failed", error=error_category(e))
            finally:
                if line_count:
                    log_event("subprocess_stderr_observed", lines=line_count)
                    
        stderr_thread = threading.Thread(target=log_stderr, args=(proc.stderr,))
        stderr_thread.start()
        
        # Stdout reader thread to avoid blocking on full pipe
        stdout_lines = []
        def read_stdout(stream):
            try:
                for line in stream:
                    stdout_lines.append(line)
            except Exception as e:
                log_event("stdout_drain_failed", error=error_category(e))
                
        stdout_thread = threading.Thread(target=read_stdout, args=(proc.stdout,))
        stdout_thread.start()
        
        # Wait for process to exit within the same deadline used while
        # discovering a new conversation.
        if not prompt_timed_out:
            remaining = max(0.0, prompt_deadline - time.monotonic())
            try:
                proc.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                prompt_timed_out = True
                terminate_process_tree(proc)
        if prompt_timed_out:
            try:
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5.0)
        
        stderr_thread.join()
        stdout_thread.join()
        
        try:
            proc.stdout.close()
        except:
            pass
        try:
            proc.stderr.close()
        except:
            pass
        
        with active_processes_lock:
            active_processes.pop(session_id, None)
            
        # Check if conversation ID was created but not caught yet
        if not conversation_id and not holder.get():
            new_conv_id = scan_for_new_conv(conversations_dir, before_snapshot)
            if new_conv_id:
                log_event(
                    "conversation_detected_after_exit",
                    conversation=opaque_id(new_conv_id),
                )
                holder.set(new_conv_id)
                
        # Sleep a bit to allow SQLite to finish writing
        time.sleep(0.5)
        
        # Stop and join the polling thread BEFORE reading final states to prevent index race conditions
        stop_event.set()
        poll_thread.join(timeout=2.0)
        
        final_conv_id = holder.get()
        final_last_step_idx = holder.get_last_step_idx()
        
        if final_conv_id:
            session_store.save_session(session_id, final_conv_id, final_last_step_idx)
            log_event(
                "session_saved",
                session=opaque_id(session_id),
                conversation=opaque_id(final_conv_id),
                step=final_last_step_idx,
            )

        if prompt_timed_out:
            log_event(
                "prompt_timed_out",
                session=opaque_id(session_id),
                timeout_seconds=prompt_timeout,
            )
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {
                    "code": -32000,
                    "message": (
                        "Error: Antigravity prompt timed out after "
                        f"{prompt_timeout:g} seconds."
                    ),
                },
            }
            
        if proc.returncode != 0:
            with cancellation_events_lock:
                is_cancelled = cancellation_events.get(session_id, False)
            if is_cancelled:
                log_event("prompt_cancelled", session=opaque_id(session_id))
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32000,
                        "message": "Error: prompt execution cancelled."
                    }
                }
            err_msg = check_agy_logs_for_error(conversations_dir)
            if not err_msg:
                err_msg = f"agy.exe exited with non-zero code {proc.returncode}"
            log_event("subprocess_failed", exit_code=proc.returncode)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {
                    "code": -32000,
                    "message": err_msg
                }
            }

        if final_last_step_idx <= last_step_idx:
            stdout_text = "".join(stdout_lines).strip()
            if stdout_text:
                stdout_text = escape_plain_text_backslashes(stdout_text)
                log_event("stdout_fallback_used", chars=len(stdout_text))
                send_update_notification(session_id, stdout_text)
            else:
                err_msg = check_agy_logs_for_error(conversations_dir)
                if not err_msg:
                    err_msg = "Error: The agent returned an empty response. Please check the local agy logs."
                send_update_notification(session_id, err_msg)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32000,
                        "message": err_msg
                    }
                }
                
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "stopReason": "end_turn"
            }
        }
    except Exception as e:
        with cancellation_events_lock:
            is_cancelled = cancellation_events.get(session_id, False)
        if is_cancelled or str(e) in ("cancelled_before_spawn", "cancelled_after_spawn"):
            log_event("prompt_cancelled", session=opaque_id(session_id))
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {
                    "code": -32000,
                    "message": "Error: prompt execution cancelled."
                }
            }
        raise e
    finally:
        with active_processes_lock:
            proc_to_kill = active_processes.pop(session_id, None)
            if proc_to_kill:
                try:
                    if proc_to_kill.poll() is None:
                        log_event(
                            "orphaned_subprocess_cleanup",
                            session=opaque_id(session_id),
                        )
                        terminate_process_tree(proc_to_kill)
                        proc_to_kill.wait(timeout=1.0)
                except Exception as e:
                    log_event("subprocess_cleanup_failed", error=error_category(e))
                try:
                    proc_to_kill.stdout.close()
                except:
                    pass
                try:
                    proc_to_kill.stderr.close()
                except:
                    pass
        stop_event.set()
        if poll_thread.is_alive():
            poll_thread.join(timeout=2.0)
        with cancellation_events_lock:
            cancellation_events.pop(session_id, None)

def handle_cancel(req_id, params):
    session_id = params.get("sessionId")
    if not session_id:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32602, "message": "missing sessionId"}
        }
        
    with cancellation_events_lock:
        cancellation_events[session_id] = True
        
    with active_processes_lock:
        proc = active_processes.get(session_id)
        if proc:
            log_event(
                "subprocess_terminating",
                session=opaque_id(session_id),
            )
            terminate_process_tree(proc)
            
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "result": {}
    }

def dispatch_request(
    req,
    send_message,
    provider,
    session_store,
    conversations_dir,
):
    global prompt_running
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params", {})

    if method == "session/cancel":
        response = handle_cancel(req_id, params)
        return response if req_id is not None else None

    if req_id is None:
        return None

    log_event("request_received", method=method)

    if method == "initialize":
        workspace_path = extract_workspace_from_initialize(params)
        if workspace_path:
            session_store.set_workspace(workspace_path)

        bridge_agent_info = (
            clairvoyance_agent_info(provider)
            if provider
            else {"name": "antigravity-acp-bridge", "version": VERSION}
        )
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": 1,
                "agentInfo": bridge_agent_info,
                "agentCapabilities": {"streaming": True, "loadSession": True},
            },
        }

    if method == "session/new":
        session_id = str(uuid.uuid4())
        session_store.save_session(session_id, None, -1)
        response = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"sessionId": session_id},
        }
        if provider:
            response["result"]["models"] = clairvoyance_provider_models(provider)
        return response

    if method == "session/load":
        session_id = params.get("sessionId")
        session_data = session_store.get_session(session_id) if session_id else None
        if session_data is not None:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"sessionId": session_id},
            }
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {
                "code": -32000,
                "message": f"unknown sessionId: {session_id}",
            },
        }

    if method == "session/prompt":
        if os.environ.get("AGY_SHIM_ALLOW_BYPASS") != "1":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {
                    "code": -32000,
                    "message": (
                        "Error: Safe-mode active. AGY_SHIM_ALLOW_BYPASS=1 "
                        "is required to run prompts bypassing interactive "
                        "permission checks."
                    ),
                },
            }

        acquired = False
        with prompt_lock:
            if not prompt_running:
                prompt_running = True
                acquired = True

        if not acquired:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {
                    "code": -32000,
                    "message": (
                        "Error: Agent is busy. Concurrent prompts are not "
                        "supported."
                    ),
                },
            }

        session_id = params.get("sessionId")
        if session_id:
            with cancellation_events_lock:
                cancellation_events[session_id] = False

        def run_prompt_worker():
            global prompt_running
            try:
                response = handle_prompt(
                    req_id,
                    params,
                    session_store,
                    conversations_dir,
                )
            except Exception as error:
                log_event("prompt_worker_failed", error=error_category(error))
                response = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32000,
                        "message": (
                            "Error: internal error in prompt handler "
                            f"({error_category(error)})."
                        ),
                    },
                }
            finally:
                with prompt_lock:
                    prompt_running = False

            if response is not None:
                send_message(response)

        worker = threading.Thread(
            target=run_prompt_worker,
            name=f"PromptWorker-{str(session_id)[:8]}",
            daemon=True,
        )
        worker.start()
        return None

    if method == "session/close":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def main():
    provider, args = extract_clairvoyance_provider(sys.argv[1:])

    if provider:
        discovery = handle_discovery_command(provider, args)
        if discovery.handled:
            if discovery.output:
                print(discovery.output)
            elif args:
                log_event("cli_subcommand_ignored", command=args[0].lower())
            sys.exit(0)
        if args and "acp" in args[0].lower():
            args = args[1:]
    elif args and args[0].lower() == "acp":
        args = args[1:]
    elif args and args[0].lower() in ("--version", "-v", "version"):
        print(VERSION)
        sys.exit(0)
    elif args and args[0].lower() in ("--help", "-h", "help"):
        print("Antigravity ACP Bridge")
        sys.exit(0)
    elif args:
        sys.stderr.write(
            "Error: provider-neutral mode accepts only the optional 'acp' command.\n"
        )
        sys.exit(2)
            
    try:
        verify_platform()
    except OSError as e:
        sys.stderr.write(f"Error: {e}\n")
        sys.exit(1)
            
    session_store = SessionStore()
    user_profile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    conversations_dir = os.path.join(user_profile, ".gemini", "antigravity-cli", "conversations")

    server = JsonRpcServer(transport)
    server.run(
        lambda request, send_message: dispatch_request(
            request,
            send_message,
            provider,
            session_store,
            conversations_dir,
        )
    )

if __name__ == "__main__":
    main()
