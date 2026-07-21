"""Antigravity runtime adapter interface."""
import time
from .audit import check_agy_logs_for_error
from .database import read_response_from_db
from .formatting import compute_safe_stream_delta, get_stable_raw_text
from .process import terminate_process_tree


class AntigravityRuntime:
    """Adapter managing database polling, active processes, log audits, and stream delta notifications."""

    def __init__(self, log_func=None, opaque_func=None):
        self.log_func = log_func
        self.opaque_func = opaque_func

    def poll_db_loop(self, session_id, conversations_dir, holder, stop_event, send_update_func, active_processes, active_processes_lock):
        conv_id = None
        while not stop_event.is_set():
            conv_id = holder.get()
            if conv_id:
                break
            time.sleep(0.1)

        if not conv_id:
            return

        initial_last_idx = holder.get_last_step_idx()
        if self.log_func:
            cid = self.opaque_func(conv_id) if self.opaque_func else conv_id
            self.log_func("database_poll_started", conversation=cid, step=initial_last_idx)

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
                res = read_response_from_db(conversations_dir, conv_id, initial_last_idx, log_func=self.log_func, opaque_func=self.opaque_func)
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
                        if self.log_func:
                            self.log_func("response_text_mismatch", count=consecutive_mismatches)

                        if consecutive_mismatches >= 3 or is_final:
                            stable_raw = text_raw if is_final else get_stable_raw_text(text_raw)[0]
                            if self.log_func:
                                sid = self.opaque_func(session_id) if self.opaque_func else session_id
                                self.log_func(
                                    "response_text_mismatch_recovered",
                                    session=sid,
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
                        if self.log_func:
                            self.log_func("response_delta_sent", chars=len(delta), step=max_idx)
                        send_update_func(session_id, delta)
                        sent_text_raw = next_sent_text_raw
            except Exception as ex:
                if self.log_func:
                    sid = self.opaque_func(session_id) if self.opaque_func else session_id
                    self.log_func("database_poll_iteration_failed", session=sid, error=type(ex).__name__)

        try:
            loop_counter = 0
            poll_started_at = time.monotonic()
            while not stop_event.is_set():
                check_and_send(is_final=False)

                loop_counter += 1
                if loop_counter % 10 == 0:
                    auth_recovery_pending = time.monotonic() - poll_started_at < 10
                    err_msg = check_agy_logs_for_error(
                        conversations_dir,
                        ignore_auth_errors=auth_recovery_pending,
                        log_func=self.log_func,
                    )
                    if err_msg:
                        if self.log_func:
                            self.log_func("realtime_agy_error_detected", error=err_msg)
                        send_update_func(session_id, f"\n\n[Shim Warning] {err_msg}\n")
                        with active_processes_lock:
                            proc = active_processes.get(session_id)
                            if proc and proc.poll() is None:
                                if self.log_func:
                                    sid = self.opaque_func(session_id) if self.opaque_func else session_id
                                    self.log_func("realtime_subprocess_termination", session=sid)
                                terminate_process_tree(proc, log_func=self.log_func)

                time.sleep(0.2)

            check_and_send(is_final=True)
            holder.set_last_step_idx(max_idx_seen)
        except Exception as e:
            if self.log_func:
                self.log_func("database_poll_failed", error=type(e).__name__)
