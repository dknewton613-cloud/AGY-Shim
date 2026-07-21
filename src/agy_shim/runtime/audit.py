"""Log audit scanner for Antigravity CLI errors."""
import datetime
import os
import re
import time


def check_agy_logs_for_error(conversations_dir, ignore_auth_errors=False, log_func=None):
    try:
        cli_dir = os.path.dirname(conversations_dir)
        log_dir = os.path.join(cli_dir, "log")
        if not os.path.exists(log_dir):
            return None

        log_files = [os.path.join(log_dir, f) for f in os.listdir(log_dir) if f.startswith("cli-") and f.endswith(".log")]
        if not log_files:
            return None
        latest_log = max(log_files, key=os.path.getmtime)

        # Check if the log file was modified recently (e.g. within the last 30 seconds)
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
                        if log_func:
                            log_func("quota_timestamp_parse_failed", error=type(ex).__name__)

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
        if log_func:
            log_func("check_agy_logs_failed", error=type(e).__name__)
        return None
