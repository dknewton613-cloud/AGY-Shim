"""Session state storage and conversation ID holder for AGY-Shim."""
import contextlib
import json
import os
import threading

try:
    import msvcrt
except ImportError:
    msvcrt = None


class SessionStore:
    def __init__(self, log_func=None):
        user_profile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
        self.state_dir = os.path.join(user_profile, ".gemini", "agy-acp")
        self.state_file = os.path.join(self.state_dir, "sessions.json")
        self.lock_file_path = self.state_file + ".lock"
        self.workspace_path = None
        self.log_func = log_func

    def set_workspace(self, workspace_path):
        if workspace_path and os.path.isdir(workspace_path):
            self.state_dir = os.path.join(workspace_path, ".gemini", "agy-acp")
            self.state_file = os.path.join(self.state_dir, "sessions.json")
            self.lock_file_path = self.state_file + ".lock"
            self.workspace_path = os.path.abspath(workspace_path)
            if self.log_func:
                self.log_func("session_store_workspace_set")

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
                    if self.log_func:
                        self.log_func("session_lock_failed", error=type(e).__name__)
            yield
        finally:
            try:
                if msvcrt:
                    msvcrt.locking(lk_f.fileno(), msvcrt.LK_UNLCK, 1)
            except Exception:
                pass
            lk_f.close()

    def _read_data(self):
        data = {"sessions": {}}
        if os.path.exists(self.state_file):
            try:
                with open(self.state_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception as e:
                if self.log_func:
                    self.log_func("session_state_read_failed", error=type(e).__name__)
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
            if self.log_func:
                self.log_func("session_state_write_failed", error=type(e).__name__)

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
