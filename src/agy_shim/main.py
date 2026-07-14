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
    from version import VERSION

try:
    import msvcrt
except ImportError:
    msvcrt = None

def verify_platform():
    if sys.platform != "win32":
        raise OSError("AGY-Shim is Windows-only. Unsupported platform.")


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


DEFAULT_PROMPT_TIMEOUT_SECONDS = 900.0


def get_prompt_timeout_seconds():
    raw_value = os.environ.get("AGY_SHIM_PROMPT_TIMEOUT_SECONDS")
    if raw_value is None:
        return DEFAULT_PROMPT_TIMEOUT_SECONDS
    try:
        value = float(raw_value)
    except ValueError:
        return DEFAULT_PROMPT_TIMEOUT_SECONDS
    if value <= 0:
        return DEFAULT_PROMPT_TIMEOUT_SECONDS
    return value


def unsupported_slash_command(prompt_text):
    if not prompt_text.startswith("/"):
        return None
    command = prompt_text.split(None, 1)[0].lower()
    if command == "/model":
        return None
    return command


def terminate_process_tree(proc):
    if not proc or proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=5.0,
            )
        except Exception as error:
            log_event(
                "process_tree_termination_failed",
                error=error_category(error),
            )
    if proc.poll() is None:
        proc.terminate()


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
                except:
                    pass
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(f"[{timestamp}] {safe_event}{suffix}\n")
    except:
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

def get_stable_raw_text(raw_text):
    # Returns (stable_raw, unstable_raw)
    n = len(raw_text)
    if n == 0:
        return "", ""
        
    # Check for trailing backslash
    if raw_text[-1] == '\\':
        return raw_text[:-1], '\\'
        
    # Check for trailing underscores (odd count is unstable)
    if raw_text[-1] == '_':
        count = 0
        for char in reversed(raw_text):
            if char == '_':
                count += 1
            else:
                break
        if count % 2 != 0:
            return raw_text[:-1], '_'
            
    # Check for trailing backticks (1 or 2 are unstable)
    if raw_text[-1] == '`':
        backtick_count = 0
        for char in reversed(raw_text):
            if char == '`':
                backtick_count += 1
            else:
                break
        if backtick_count % 3 != 0:
            unstable_len = backtick_count % 3
            return raw_text[:-unstable_len], raw_text[-unstable_len:]
            
    # Check for trailing tildes (1 or 2 are unstable)
    if raw_text[-1] == '~':
        tilde_count = 0
        for char in reversed(raw_text):
            if char == '~':
                tilde_count += 1
            else:
                break
        if tilde_count % 3 != 0:
            unstable_len = tilde_count % 3
            return raw_text[:-unstable_len], raw_text[-unstable_len:]
            
    return raw_text, ""

def escape_plain_text_backslashes(text):
    result = []
    i = 0
    n = len(text)
    
    # State variables
    in_fence = None  # Can be '```' or '~~~'
    in_inline = False
    
    while i < n:
        # Check for fenced code block start/end
        if not in_inline:
            if in_fence:
                # Look for closing fence
                fence_len = len(in_fence)
                if text[i:i+fence_len] == in_fence:
                    result.append(in_fence)
                    i += fence_len
                    in_fence = None
                    continue
            else:
                # Look for opening fence
                if text[i:i+3] == '```':
                    result.append('```')
                    i += 3
                    in_fence = '```'
                    continue
                elif text[i:i+3] == '~~~':
                    result.append('~~~')
                    i += 3
                    in_fence = '~~~'
                    continue
                    
        # Check for inline code start/end
        if not in_fence:
            if in_inline:
                if text[i] == '`':
                    result.append('`')
                    i += 1
                    in_inline = False
                    continue
            else:
                if text[i] == '`':
                    result.append('`')
                    i += 1
                    in_inline = True
                    continue
                    
        # If we are in code, just append character
        if in_fence or in_inline:
            result.append(text[i])
            i += 1
        else:
            # We are in plain text. Check if this is a backslash or double underscore to escape.
            if text[i] == '\\':
                # Check lookahead for punctuation character
                if i + 1 < n and text[i+1] in '!"#$%&\'()*+,-./:;<=>?@[\\]^_`{|}~':
                    if text[i+1] in '`~':
                        result.append('\\\\' + text[i+1])
                        i += 2
                    else:
                        result.append('\\\\')
                        i += 1
                else:
                    result.append('\\')
                    i += 1
            elif text[i:i+2] == '__':
                # Escape double underscores to prevent markdown bold rendering
                result.append(r'\_\_')
                i += 2
            else:
                result.append(text[i])
                i += 1
            
    return "".join(result)


def compute_safe_stream_delta(sent_text_raw, text_raw, is_final=False):
    """Return an escaped delta only when cumulative output remains continuous."""
    stable_raw = text_raw if is_final else get_stable_raw_text(text_raw)[0]
    if not stable_raw.startswith(sent_text_raw):
        return None, sent_text_raw

    escaped_sent = escape_plain_text_backslashes(sent_text_raw)
    escaped_stable = escape_plain_text_backslashes(stable_raw)
    return escaped_stable[len(escaped_sent):], stable_raw


class SessionStore:
    def __init__(self):
        user_profile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
        self.state_dir = os.path.join(user_profile, ".gemini", "agy-acp")
        self.state_file = os.path.join(self.state_dir, "sessions.json")
        self.lock_file_path = self.state_file + ".lock"
        self.workspace_path = None
        
    def set_workspace(self, workspace_path):
        if workspace_path and os.path.isdir(workspace_path):
            self.state_dir = os.path.join(workspace_path, ".gemini", "agy-acp")
            self.state_file = os.path.join(self.state_dir, "sessions.json")
            self.lock_file_path = self.state_file + ".lock"
            self.workspace_path = os.path.abspath(workspace_path)
            log_event("session_store_workspace_set")

    def get_workspace(self):
        return self.workspace_path
        
    @contextlib.contextmanager
    def _lock_session(self):
        os.makedirs(self.state_dir, exist_ok=True)
        lk_f = open(self.lock_file_path, "w")
        try:
            if msvcrt:
                try:
                    msvcrt.locking(lk_f.fileno(), msvcrt.LK_LOCK, 1)
                except Exception as e:
                    log_event("session_lock_failed", error=error_category(e))
            yield
        finally:
            try:
                if msvcrt:
                    msvcrt.locking(lk_f.fileno(), msvcrt.LK_UNLCK, 1)
            except:
                pass
            lk_f.close()
            
    def _read_data(self):
        data = {"sessions": {}}
        if os.path.exists(self.state_file):
            try:
                with open(self.state_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception as e:
                log_event("session_state_read_failed", error=error_category(e))
        return data
        
    def _write_data(self, data):
        tmp_file = self.state_file + ".tmp"
        try:
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            if os.path.exists(self.state_file):
                os.remove(self.state_file)
            os.rename(tmp_file, self.state_file)
        except Exception as e:
            log_event("session_state_write_failed", error=error_category(e))
            
    def get_session(self, session_id):
        with self._lock_session():
            data = self._read_data()
            sessions = data.get("sessions", {})
            return sessions.get(session_id)
            
    def save_session(self, session_id, conversation_id, last_step_idx):
        with self._lock_session():
            data = self._read_data()
            if "sessions" not in data:
                data["sessions"] = {}
            data["sessions"][session_id] = {
                "conversation_id": conversation_id,
                "last_step_idx": last_step_idx
            }
            self._write_data(data)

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
def read_varint(data, pos):
    result = 0
    shift = 0
    while pos < len(data):
        b = data[pos]
        result |= (b & 0x7f) << shift
        pos += 1
        if not (b & 0x80):
            break
        shift += 7
    return result, pos

def get_proto_field(blob, target_field):
    pos = 0
    while pos < len(blob):
        tag, pos = read_varint(blob, pos)
        field_number = tag >> 3
        wire_type = tag & 0x07
        if wire_type == 0:
            val, pos = read_varint(blob, pos)
        elif wire_type == 2:
            length, pos = read_varint(blob, pos)
            val = blob[pos:pos+length]
            pos += length
            if field_number == target_field:
                return val
        elif wire_type == 1:
            pos += 8
        elif wire_type == 5:
            pos += 4
        else:
            return None
    return None

def has_proto_field(blob, target_field):
    if not blob:
        return False
    pos = 0
    while pos < len(blob):
        try:
            tag, pos = read_varint(blob, pos)
        except:
            break
        field_number = tag >> 3
        wire_type = tag & 0x07
        if field_number == target_field:
            return True
        if wire_type == 0:
            try:
                _, pos = read_varint(blob, pos)
            except:
                break
        elif wire_type == 2:
            try:
                length, pos = read_varint(blob, pos)
                pos += length
            except:
                break
        elif wire_type == 1:
            pos += 8
        elif wire_type == 5:
            pos += 4
        else:
            break
    return False

def extract_text_from_step_payload(blob):
    try:
        field_20 = get_proto_field(blob, 20)
        if field_20 is None:
            return None
        if has_proto_field(field_20, 7):
            return None
        field_1 = get_proto_field(field_20, 1)
        if field_1 is None:
            return None
        return field_1.decode('utf-8', errors='replace')
    except Exception as e:
        log_event("protobuf_parse_failed", error=error_category(e))
        return None

# SQLite Reader
def read_response_from_db(conversations_dir, conversation_id, after_step_idx):
    if not isinstance(conversation_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", conversation_id):
        log_event("conversation_id_rejected")
        return None
    conversations_root = Path(conversations_dir).resolve()
    db_path = (conversations_root / f"{conversation_id}.db").resolve()
    if db_path.parent != conversations_root:
        log_event("conversation_path_rejected")
        return None
    if not os.path.exists(db_path):
        return None
    conn = None
    try:
        db_uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(db_uri, uri=True)
        cursor = conn.cursor()
        
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='steps';")
        if not cursor.fetchone():
            return None
            
        cursor.execute(
            "SELECT idx, step_payload FROM steps WHERE idx > ? AND step_type = 15 ORDER BY idx",
            (after_step_idx,)
        )
        rows = cursor.fetchall()
        
        max_idx = after_step_idx
        response_parts = []
        for idx, payload in rows:
            max_idx = max(max_idx, idx)
            text = extract_text_from_step_payload(payload)
            if text:
                response_parts.append(text)
                
        if not response_parts:
            return None
            
        return "\n".join(response_parts), max_idx
    except Exception as e:
        log_event(
            "sqlite_read_failed",
            conversation=opaque_id(conversation_id),
            error=error_category(e),
        )
        return None
    finally:
        if conn:
            try:
                conn.close()
            except:
                pass

def get_max_step_idx(conversations_dir, conversation_id):
    if not conversation_id or not isinstance(conversation_id, str):
        return -1
    conversations_root = Path(conversations_dir).resolve()
    db_path = (conversations_root / f"{conversation_id}.db").resolve()
    if not os.path.exists(db_path):
        return -1
    conn = None
    try:
        db_uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(db_uri, uri=True)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='steps';")
        if not cursor.fetchone():
            return -1
        cursor.execute("SELECT MAX(idx) FROM steps")
        row = cursor.fetchone()
        if row and row[0] is not None:
            return row[0]
    except Exception as e:
        log_event("get_max_step_idx_failed", error=error_category(e))
    finally:
        if conn:
            try:
                conn.close()
            except:
                pass
    return -1

# CLI Path Lookup
def find_agy_path():
    env_path = os.environ.get("AGY_PATH")
    if env_path and os.path.exists(env_path):
        return env_path
    
    import shutil
    which_path = shutil.which("agy")
    if which_path:
        return which_path
        
    # Windows native shell folders fallback (robust when env is stripped)
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            # CSIDL_LOCAL_APPDATA = 28
            ctypes.windll.shell32.SHGetFolderPathW(None, 28, None, 0, buf)
            local_appdata = buf.value
            if local_appdata:
                default_path = os.path.join(local_appdata, "agy", "bin", "agy.exe")
                if os.path.exists(default_path):
                    return default_path
                    
            # CSIDL_PROFILE = 40
            ctypes.windll.shell32.SHGetFolderPathW(None, 40, None, 0, buf)
            user_profile = buf.value
            if user_profile:
                default_path = os.path.join(user_profile, "AppData", "Local", "agy", "bin", "agy.exe")
                if os.path.exists(default_path):
                    return default_path
        except:
            pass
    
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        default_path = os.path.join(local_app_data, "agy", "bin", "agy.exe")
        if os.path.exists(default_path):
            return default_path
            
    user_profile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    if user_profile:
        default_path = os.path.join(user_profile, "AppData", "Local", "agy", "bin", "agy.exe")
        if os.path.exists(default_path):
            return default_path
            
    return "agy"


def build_child_environment():
    """Keep runtime essentials while excluding credentials from the child."""
    allowed_names = {
        "APPDATA", "COMSPEC", "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA",
        "NUMBER_OF_PROCESSORS", "OS", "PATH", "PATHEXT", "PROCESSOR_ARCHITECTURE",
        "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "SYSTEMDRIVE",
        "SYSTEMROOT", "TEMP", "TMP", "USERDOMAIN", "USERNAME", "USERPROFILE",
        "WINDIR", "AGY_MOCK_SLOW_DELAY",
        "CLAIRVOYANCE_RECRUITMENT_SUPERVISOR_STAFF_ID",
        "CLAIRVOYANCE_RECRUITMENT_INSTANCE_KEY",
        "CLAIRVOYANCE_BASE_USER_DATA",
        "CLAIRVOYANCE_RECRUITMENT_TOKEN",
    }
    child_env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() in allowed_names
    }
    child_env["AGY_SHIM_ALLOW_BYPASS"] = "1"
    return child_env


# Directory Snapshots
def get_conversation_snapshot(conversations_dir):
    if not os.path.exists(conversations_dir):
        return set()
    try:
        files = os.listdir(conversations_dir)
        return {os.path.splitext(f)[0] for f in files if f.endswith(".db")}
    except Exception as e:
        log_event("conversation_snapshot_failed", error=error_category(e))
        return set()

def scan_for_new_conv(conversations_dir, before_snapshot):
    try:
        after_snapshot = get_conversation_snapshot(conversations_dir)
        new_files = after_snapshot - before_snapshot
        if len(new_files) == 1:
            return list(new_files)[0]
        elif len(new_files) > 1:
            # Pick the newest
            latest_file = None
            latest_time = 0
            for f in new_files:
                p = os.path.join(conversations_dir, f + ".db")
                try:
                    t = os.path.getmtime(p)
                    if t > latest_time:
                        latest_time = t
                        latest_file = f
                except:
                    pass
            return latest_file
    except Exception as e:
        log_event("conversation_scan_failed", error=error_category(e))
    return None

class ConversationIdHolder:
    def __init__(self, conv_id=None, last_step_idx=-1):
        self.lock = threading.Lock()
        self.conv_id = conv_id
        self.last_step_idx = last_step_idx
        
    def get(self):
        with self.lock:
            return self.conv_id
            
    def set(self, conv_id):
        with self.lock:
            self.conv_id = conv_id
            
    def get_last_step_idx(self):
        with self.lock:
            return self.last_step_idx
            
    def set_last_step_idx(self, idx):
        with self.lock:
            self.last_step_idx = idx

# Global Active Subprocesses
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
    # Wait until conversation_id is bound
    conv_id = None
    while not stop_event.is_set():
        conv_id = holder.get()
        if conv_id:
            break
        time.sleep(0.1)
        
    if not conv_id:
        return
        
    initial_last_idx = holder.get_last_step_idx()
    log_event(
        "database_poll_started",
        conversation=opaque_id(conv_id),
        step=initial_last_idx,
    )
    
    sent_text_raw = ""
    max_idx_seen = initial_last_idx
    consecutive_mismatches = 0
    
    def get_common_prefix(s1, s2):
        min_len = min(len(s1), len(s2))
        for i in range(min_len):
            if s1[i] != s2[i]:
                return s1[:i]
        return s1[:min_len]
        
    def check_and_send(is_final=False):
        nonlocal sent_text_raw, max_idx_seen, consecutive_mismatches
        try:
            res = read_response_from_db(conversations_dir, conv_id, initial_last_idx)
            if res:
                text_raw, max_idx = res
                max_idx_seen = max(max_idx_seen, max_idx)
                
                delta, next_sent_text_raw = compute_safe_stream_delta(
                    sent_text_raw,
                    text_raw,
                    is_final=is_final,
                )
                if delta is None:
                    consecutive_mismatches += 1
                    log_event("response_text_mismatch", count=consecutive_mismatches)
                    
                    if consecutive_mismatches >= 3 or is_final:
                        stable_raw = text_raw if is_final else get_stable_raw_text(text_raw)[0]
                        log_event(
                            "response_text_mismatch_recovered",
                            session=opaque_id(session_id),
                            sent_len=len(sent_text_raw),
                            stable_len=len(stable_raw),
                        )
                        sent_text_raw = get_common_prefix(sent_text_raw, stable_raw)
                        consecutive_mismatches = 0
                        
                        delta, next_sent_text_raw = compute_safe_stream_delta(
                            sent_text_raw,
                            text_raw,
                            is_final=is_final,
                        )
                    else:
                        return
                
                consecutive_mismatches = 0
                if delta:
                    log_event(
                        "response_delta_sent",
                        chars=len(delta),
                        step=max_idx,
                    )
                    send_update_notification(session_id, delta)
                    sent_text_raw = next_sent_text_raw
        except Exception as ex:
            log_event(
                "database_poll_iteration_failed",
                session=opaque_id(session_id),
                error=error_category(ex),
            )
                
    try:
        loop_counter = 0
        poll_started_at = time.monotonic()
        while not stop_event.is_set():
            check_and_send(is_final=False)
            
            loop_counter += 1
            if loop_counter % 10 == 0:
                # Antigravity commonly logs an authentication error before
                # silent Windows keyring recovery completes. Give that
                # recovery a bounded window while still reporting quota
                # failures immediately.
                auth_recovery_pending = time.monotonic() - poll_started_at < 10
                err_msg = check_agy_logs_for_error(
                    conversations_dir,
                    ignore_auth_errors=auth_recovery_pending,
                )
                if err_msg:
                    log_event("realtime_agy_error_detected", error=err_msg)
                    send_update_notification(session_id, f"\n\n[Shim Warning] {err_msg}\n")
                    with active_processes_lock:
                        proc = active_processes.get(session_id)
                        if proc and proc.poll() is None:
                            log_event("realtime_subprocess_termination", session=opaque_id(session_id))
                            terminate_process_tree(proc)
                            
            time.sleep(0.2)
            
        # Do one last check before exiting
        check_and_send(is_final=True)
        holder.set_last_step_idx(max_idx_seen)
    except Exception as e:
        log_event("database_poll_failed", error=error_category(e))

def check_agy_logs_for_error(conversations_dir, ignore_auth_errors=False):
    try:
        import re
        cli_dir = os.path.dirname(conversations_dir)
        log_dir = os.path.join(cli_dir, "log")
        if not os.path.exists(log_dir):
            return None
        
        log_files = [os.path.join(log_dir, f) for f in os.listdir(log_dir) if f.startswith("cli-") and f.endswith(".log")]
        if not log_files:
            return None
        latest_log = max(log_files, key=os.path.getmtime)
        
        # Check if the log file was modified recently (e.g. within the last 30 seconds)
        # to prevent previous runs' errors from polluting successful runs
        if time.time() - os.path.getmtime(latest_log) > 30:
            return None
            
        with open(latest_log, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()[-100:]

        auth_error_markers = (
            "You are not logged into Antigravity",
            "not authenticated",
        )
        auth_success_markers = (
            "authenticated successfully",
            "silent auth succeeded",
            "authenticated via keyring",
        )
        last_auth_error = max(
            (
                index
                for index, line in enumerate(lines)
                if any(marker in line for marker in auth_error_markers)
            ),
            default=-1,
        )
        last_auth_success = max(
            (
                index
                for index, line in enumerate(lines)
                if any(marker in line for marker in auth_success_markers)
            ),
            default=-1,
        )

        for line in reversed(lines):
            if "RESOURCE_EXHAUSTED" in line:
                hit_time_str = "unknown"
                reset_target_str = "unknown"
                resets_in = None
                
                # Format: E0605 23:37:18.381117
                ts_match = re.search(r'^[IWE](\d{2})(\d{2})\s+(\d{2}):(\d{2}):(\d{2})', line)
                if ts_match:
                    try:
                        month = int(ts_match.group(1))
                        day = int(ts_match.group(2))
                        hour = int(ts_match.group(3))
                        minute = int(ts_match.group(4))
                        second = int(ts_match.group(5))
                        current_year = datetime.datetime.now().year
                        hit_time = datetime.datetime(current_year, month, day, hour, minute, second)
                        hit_time_str = hit_time.strftime("%Y-%m-%d %H:%M:%S")
                        
                        resets_match = re.search(r'[Rr]esets in (\w+)', line)
                        if resets_match:
                            resets_in = resets_match.group(1)
                            pattern = re.compile(r'(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?')
                            m = pattern.match(resets_in)
                            if m:
                                h, m_val, s = m.groups()
                                hours = int(h) if h else 0
                                minutes = int(m_val) if m_val else 0
                                seconds = int(s) if s else 0
                                total_seconds = hours * 3600 + minutes * 60 + seconds
                                if total_seconds > 0:
                                    reset_time = hit_time + datetime.timedelta(seconds=total_seconds)
                                    reset_target_str = reset_time.strftime("%Y-%m-%d %H:%M:%S")
                    except Exception as ex:
                        log_event("quota_timestamp_parse_failed", error=error_category(ex))
                
                if hit_time_str == "unknown":
                    simple_ts = re.search(r'\d{2}:\d{2}:\d{2}', line)
                    if simple_ts:
                        hit_time_str = simple_ts.group(0)
                if resets_in is None:
                    resets_match = re.search(r'[Rr]esets in ([a-zA-Z0-9]+)', line)
                    if resets_match:
                        resets_in = resets_match.group(1)
                
                time_info = ""
                if hit_time_str != "unknown":
                    time_info += f"Quota was hit at {hit_time_str}. "
                if resets_in:
                    time_info += f"Reset target: {reset_target_str} (in {resets_in}). "
                
                return f"Error: Antigravity API Quota Exhausted (429). {time_info}Please check your AI Credit limits or wait for the quota window to reset."
        if not ignore_auth_errors and last_auth_error > last_auth_success:
            return "Error: Not logged into Antigravity. Please run the login command in the IDE/CLI."
        return None
    except Exception as e:
        log_event("agy_log_check_failed", error=error_category(e))
        return None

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
    args.extend(["--add-dir", cwd])
    
    if conversation_id:
        args.extend(["--conversation", conversation_id])
        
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
            log_event("subprocess_spawn_failed", error=error_category(e), args=args, cwd=cwd)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": f"failed to run agy: {error_category(e)}"}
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
