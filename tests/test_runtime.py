"""Unit tests for AGY-Shim runtime package and session components."""
import os
import tempfile
from pathlib import Path
from agy_shim.runtime.audit import check_agy_logs_for_error
from agy_shim.runtime.database import extract_text_from_step_payload, get_proto_field, read_varint
from agy_shim.runtime.formatting import compute_safe_stream_delta, escape_plain_text_backslashes, get_stable_raw_text
from agy_shim.runtime.process import inject_peer_messaging_guidance
from agy_shim.session import SessionStore, ConversationIdHolder


def test_peer_messaging_guidance_injection():
    plain_prompt = "What is the capital of France?"
    assert inject_peer_messaging_guidance(plain_prompt) == plain_prompt

    formulate_prompt = "Asked @Haalee to check status"
    formulate_guided = inject_peer_messaging_guidance(formulate_prompt)
    assert "[SYSTEM INSTRUCTION: You are formulating an in-chat message" in formulate_guided
    assert "Output ONLY the plain-text question" in formulate_guided

    peer_prompt = "Peer message from @Haalee: please report status"
    guided_prompt = inject_peer_messaging_guidance(peer_prompt)
    assert "[SYSTEM INSTRUCTION: This turn involves inter-staff messaging" in guided_prompt
    assert "If running in a recruited Staff terminal" in guided_prompt
    assert "Never use mailbox_tools for Staff communication" in guided_prompt


def test_protobuf_schema_fallback_logging():
    logged_events = []

    def mock_log(event, **fields):
        logged_events.append((event, fields))

    # Test blob missing field 20
    empty_blob = b"\x08\x01"  # field 1 varint
    result = extract_text_from_step_payload(empty_blob, log_func=mock_log)
    assert result is None
    assert any(event == "protobuf_schema_fallback" and fields.get("reason") == "field_20_missing" for event, fields in logged_events)


def test_formatting_escaping_and_delta():
    assert escape_plain_text_backslashes(r"hello_world__foo") == r"hello_world\_\_foo"
    assert get_stable_raw_text("hello\\") == ("hello", "\\")

    sent = r"hello"
    delta, next_sent = compute_safe_stream_delta(sent, r"hello world", is_final=True)
    assert delta == " world"
    assert next_sent == "hello world"


def test_log_audit_scanner(tmp_path):
    log_dir = tmp_path / "log"
    log_dir.mkdir(parents=True)
    conv_dir = tmp_path / "conversations"
    conv_dir.mkdir()

    log_file = log_dir / "cli-2026-07-21.log"
    log_file.write_text("E0721 22:00:00.000000 RESOURCE_EXHAUSTED Resets in 1h\n", encoding="utf-8")

    err = check_agy_logs_for_error(str(conv_dir))
    assert err is not None
    assert "Quota Exhausted" in err


def test_session_store_and_holder(tmp_path):
    store = SessionStore()
    store.set_workspace(str(tmp_path))
    assert store.get_workspace() == str(tmp_path)

    store.save_session("sess-1", "conv-100", 5)
    sess_data = store.get_session("sess-1")
    assert sess_data["conversation_id"] == "conv-100"
    assert sess_data["last_step_idx"] == 5

    holder = ConversationIdHolder("conv-100", 5)
    assert holder.get() == "conv-100"
    assert holder.get_last_step_idx() == 5
