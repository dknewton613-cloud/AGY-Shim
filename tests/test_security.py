import os
import sqlite3
import sys
import time

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
sys.path.insert(0, os.path.join(PROJECT_ROOT, "src"))

from agy_shim.main import (
    SessionStore,
    build_child_environment,
    check_agy_logs_for_error,
    get_prompt_timeout_seconds,
    handle_prompt,
    read_response_from_db,
    unsupported_slash_command,
)


def test_child_environment_excludes_parent_secrets(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "secret")
    monkeypatch.setenv("AGY_TEST_PARENT_SECRET", "secret")
    monkeypatch.setenv("PATH", "test-path")

    child_env = build_child_environment()

    assert child_env["PATH"] == "test-path"
    assert child_env["AGY_SHIM_ALLOW_BYPASS"] == "1"
    assert "GITHUB_TOKEN" not in child_env
    assert "AGY_TEST_PARENT_SECRET" not in child_env


def test_conversation_id_cannot_escape_conversations_directory(tmp_path):
    conversations = tmp_path / "conversations"
    conversations.mkdir()
    outside = tmp_path / "outside.db"
    conn = sqlite3.connect(outside)
    conn.execute("CREATE TABLE steps (idx INTEGER, step_type INTEGER, step_payload BLOB)")
    conn.close()

    assert read_response_from_db(str(conversations), "../outside", -1) is None


def test_transient_auth_error_is_cleared_by_silent_auth_success(tmp_path):
    conversations = tmp_path / "antigravity-cli" / "conversations"
    log_dir = conversations.parent / "log"
    conversations.mkdir(parents=True)
    log_dir.mkdir()
    (log_dir / "cli-test.log").write_text(
        "E0608 02:21:07 server.go] You are not logged into Antigravity.\n"
        "I0608 02:21:09 auth.go] ChainedAuth: authenticated via keyring\n"
        "I0608 02:21:13 printmode.go] Print mode: silent auth succeeded\n",
        encoding="utf-8",
    )

    assert check_agy_logs_for_error(str(conversations)) is None


def test_unrecovered_auth_error_is_reported(tmp_path):
    conversations = tmp_path / "antigravity-cli" / "conversations"
    log_dir = conversations.parent / "log"
    conversations.mkdir(parents=True)
    log_dir.mkdir()
    (log_dir / "cli-test.log").write_text(
        "E0608 02:21:07 server.go] You are not logged into Antigravity.\n",
        encoding="utf-8",
    )

    assert "Not logged into Antigravity" in check_agy_logs_for_error(
        str(conversations)
    )


def test_realtime_check_can_defer_unrecovered_auth_error(tmp_path):
    conversations = tmp_path / "antigravity-cli" / "conversations"
    log_dir = conversations.parent / "log"
    conversations.mkdir(parents=True)
    log_dir.mkdir()
    (log_dir / "cli-test.log").write_text(
        "E0608 02:21:07 server.go] You are not logged into Antigravity.\n",
        encoding="utf-8",
    )

    assert (
        check_agy_logs_for_error(
            str(conversations),
            ignore_auth_errors=True,
        )
        is None
    )


def test_prompt_timeout_defaults_and_configuration(monkeypatch):
    monkeypatch.delenv("AGY_SHIM_PROMPT_TIMEOUT_SECONDS", raising=False)
    assert get_prompt_timeout_seconds() == 900.0

    monkeypatch.setenv("AGY_SHIM_PROMPT_TIMEOUT_SECONDS", "12.5")
    assert get_prompt_timeout_seconds() == 12.5

    monkeypatch.setenv("AGY_SHIM_PROMPT_TIMEOUT_SECONDS", "invalid")
    assert get_prompt_timeout_seconds() == 900.0


def test_only_model_slash_command_is_supported():
    assert unsupported_slash_command("ordinary prompt") is None
    assert unsupported_slash_command("/model gemini") is None
    assert unsupported_slash_command("/chat list") == "/chat"


def test_prompt_timeout_terminates_slow_antigravity(tmp_path, monkeypatch):
    profile = tmp_path / "profile"
    workspace = tmp_path / "workspace"
    conversations = profile / ".gemini" / "antigravity-cli" / "conversations"
    profile.mkdir()
    workspace.mkdir()
    conversations.mkdir(parents=True)

    mock_agy = os.path.join(TESTS_DIR, "fixtures", "mock_agy.cmd")
    monkeypatch.setenv("USERPROFILE", str(profile))
    monkeypatch.setenv("AGY_PATH", mock_agy)
    monkeypatch.setenv("AGY_SHIM_ALLOW_BYPASS", "1")
    monkeypatch.setenv("AGY_MOCK_SLOW_DELAY", "5")
    monkeypatch.setenv("AGY_SHIM_PROMPT_TIMEOUT_SECONDS", "0.2")

    store = SessionStore()
    store.set_workspace(str(workspace))
    store.save_session("timeout-session", None, -1)

    started = time.monotonic()
    response = handle_prompt(
        1,
        {
            "sessionId": "timeout-session",
            "prompt": [{"type": "text", "text": "Take too long"}],
        },
        store,
        str(conversations),
    )

    assert time.monotonic() - started < 3
    assert "timed out after 0.2 seconds" in response["error"]["message"]
