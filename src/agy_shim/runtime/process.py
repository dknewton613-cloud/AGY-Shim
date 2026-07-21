"""Process management and CLI environment resolution for AGY-Shim."""
import os
import shutil
import subprocess
import sys

DEFAULT_PROMPT_TIMEOUT_SECONDS = 900.0


def verify_platform():
    if sys.platform != "win32":
        raise OSError("AGY-Shim is Windows-only. Unsupported platform.")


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
    if not prompt_text or not prompt_text.startswith("/"):
        return None
    command = prompt_text.split(None, 1)[0].lower()
    if command == "/model":
        return None
    return command


def inject_peer_messaging_guidance(prompt_text):
    """Detect peer staff messages or formulation requests and inject routing guidance."""
    if not prompt_text:
        return prompt_text

    # In-chat formulation requests (e.g. "Asked @Name", "Formulate a question for @Name")
    if "Formulate a question for @" in prompt_text or "Asked @" in prompt_text:
        guidance = (
            "\n\n[SYSTEM INSTRUCTION: You are formulating an in-chat message for another Staff member. "
            "Output ONLY the plain-text question or message to be routed—do NOT invoke peer_tools or write preambles. "
            "The app runtime will intercept your plain text output and route it via IPC.]"
        )
        if "[SYSTEM INSTRUCTION: You are formulating an in-chat message" not in prompt_text:
            return prompt_text + guidance

    # Recruited terminal peer messaging or completion notices
    peer_triggers = [
        "Peer message from @",
        "reported completion",
        "View the full report in the Staff inbox",
    ]
    if any(trigger in prompt_text for trigger in peer_triggers):
        guidance = (
            "\n\n[SYSTEM INSTRUCTION: This turn involves inter-staff messaging. "
            "If running in a recruited Staff terminal, use peer_tools for persistent Staff or recruit_messaging for recruits. "
            "If running in main chat (__unresolved_terminal_staff__), peer_tools is blocked by the host; use @-mention syntax in plain text to trigger IPC routing. "
            "Never use mailbox_tools for Staff communication—mailbox_tools is strictly for human contacts.]"
        )
        if "[SYSTEM INSTRUCTION: This turn involves inter-staff messaging" not in prompt_text:
            return prompt_text + guidance

    return prompt_text


def terminate_process_tree(proc, log_func=None):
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
            if log_func:
                log_func("process_tree_termination_failed", error=type(error).__name__)
    if proc.poll() is None:
        proc.terminate()


def find_agy_path():
    env_path = os.environ.get("AGY_PATH")
    if env_path and os.path.exists(env_path):
        return env_path

    which_path = shutil.which("agy")
    if which_path:
        return which_path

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
        except Exception:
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

    # Common Windows default install paths fallback
    candidate_paths = [
        os.path.expanduser(r"~\AppData\Local\agy\bin\agy.exe"),
        r"C:\Users\eflyers\AppData\Local\agy\bin\agy.exe",
        r"C:\Program Files\Antigravity\bin\agy.exe",
    ]
    for candidate in candidate_paths:
        if os.path.exists(candidate):
            return candidate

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
