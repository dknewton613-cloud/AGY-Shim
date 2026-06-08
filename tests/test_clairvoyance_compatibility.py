import os
import subprocess
import sys
import tomllib

import pytest


TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
SRC_DIR = os.path.join(PROJECT_ROOT, "src")
SHIM_FILE = os.path.join(SRC_DIR, "agy_shim", "main.py")
sys.path.insert(0, SRC_DIR)

from agy_shim.compatibility.clairvoyance import (
    agent_info,
    extract_provider,
    handle_discovery_command,
    provider_models,
    provider_version,
)
from agy_shim.version import VERSION


def test_bridge_version_matches_package_metadata():
    with open(os.path.join(PROJECT_ROOT, "pyproject.toml"), "rb") as stream:
        project = tomllib.load(stream)["project"]

    assert VERSION == project["version"]


def test_clairvoyance_provider_argument_is_optional():
    assert extract_provider(["acp"]) == (None, ["acp"])
    assert extract_provider(["--provider", "Gemini", "acp"]) == (
        "gemini",
        ["acp"],
    )


@pytest.mark.parametrize(
    ("provider", "version"),
    [
        ("gemini", "0.45.1"),
        ("copilot", "1.0.59"),
        ("claude", "2.1.165"),
        ("codex", "0.137.0"),
        ("cursor", "1.0.0"),
        ("cursor-agent", "1.0.0"),
    ],
)
def test_provider_versions_are_stable(provider, version):
    assert provider_version(provider) == version
    assert agent_info(provider) == {
        "name": f"agy-shim-{provider}",
        "version": version,
    }


@pytest.mark.parametrize("command", ["--version", "-v", "version"])
def test_version_probe_is_handled(command):
    result = handle_discovery_command("gemini", [command])
    assert result.handled is True
    assert result.output == "0.45.1"


def test_cursor_agent_uses_cursor_models():
    assert provider_models("cursor-agent") == provider_models("cursor")


def test_acp_command_continues_to_bridge():
    result = handle_discovery_command("gemini", ["acp"])
    assert result.handled is False


def test_provider_neutral_process_reports_bridge_version():
    result = subprocess.run(
        [sys.executable, SHIM_FILE, "--version"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert result.stdout.strip() == "0.2.3"
