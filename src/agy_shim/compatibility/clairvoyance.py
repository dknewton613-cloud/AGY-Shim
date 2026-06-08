"""Clairvoyance provider discovery compatibility.

The Antigravity ACP bridge does not require a provider identity. Clairvoyance
currently discovers agents through known provider executable names, so its
launchers pass ``--provider`` and use this module for discovery probes.
"""

from dataclasses import dataclass


PROVIDER_VERSIONS = {
    "copilot": "1.0.59",
    "claude": "2.1.165",
    "codex": "0.137.0",
    "gemini": "0.45.1",
    "cursor": "1.0.0",
    "cursor-agent": "1.0.0",
}

PROVIDER_MODELS = {
    "gemini": {
        "availableModels": [
            {
                "modelId": "gemini-1.5-pro",
                "name": "Gemini 1.5 Pro",
                "description": "Google Gemini 1.5 Pro",
            },
            {
                "modelId": "gemini-1.5-flash",
                "name": "Gemini 1.5 Flash",
                "description": "Google Gemini 1.5 Flash",
            },
        ],
        "currentModelId": "gemini-1.5-pro",
    },
    "claude": {
        "availableModels": [
            {
                "modelId": "claude-3-5-sonnet",
                "name": "Claude 3.5 Sonnet",
                "description": "Anthropic Claude 3.5 Sonnet",
            },
            {
                "modelId": "claude-3-opus",
                "name": "Claude 3 Opus",
                "description": "Anthropic Claude 3 Opus",
            },
        ],
        "currentModelId": "claude-3-5-sonnet",
    },
    "copilot": {
        "availableModels": [
            {
                "modelId": "gpt-4o",
                "name": "GPT-4o",
                "description": "OpenAI GPT-4o",
            },
            {
                "modelId": "claude-3-5-sonnet",
                "name": "Claude 3.5 Sonnet",
                "description": "Anthropic Claude 3.5 Sonnet",
            },
        ],
        "currentModelId": "gpt-4o",
    },
    "codex": {
        "availableModels": [
            {
                "modelId": "gpt-4o",
                "name": "GPT-4o",
                "description": "OpenAI GPT-4o",
            },
            {
                "modelId": "gpt-4",
                "name": "GPT-4",
                "description": "OpenAI GPT-4",
            },
        ],
        "currentModelId": "gpt-4o",
    },
    "cursor": {
        "availableModels": [
            {
                "modelId": "claude-3-5-sonnet",
                "name": "Claude 3.5 Sonnet",
                "description": "Anthropic Claude 3.5 Sonnet",
            },
            {
                "modelId": "gpt-4o",
                "name": "GPT-4o",
                "description": "OpenAI GPT-4o",
            },
            {
                "modelId": "gpt-4",
                "name": "GPT-4",
                "description": "OpenAI GPT-4",
            },
        ],
        "currentModelId": "claude-3-5-sonnet",
    },
}


@dataclass(frozen=True)
class DiscoveryResult:
    handled: bool
    output: str = ""


def extract_provider(args):
    if len(args) >= 2 and args[0] == "--provider":
        return args[1].lower(), args[2:]
    return None, args


def normalize_provider(provider):
    provider = provider.lower()
    if provider == "cursor-agent":
        return "cursor"
    return provider


def provider_version(provider):
    return PROVIDER_VERSIONS.get(provider.lower(), "1.0.0")


def provider_models(provider):
    return PROVIDER_MODELS.get(normalize_provider(provider), PROVIDER_MODELS["cursor"])


def agent_info(provider):
    return {
        "name": f"agy-shim-{provider.lower()}",
        "version": provider_version(provider),
    }


def handle_discovery_command(provider, args):
    if not args:
        return DiscoveryResult(False)

    command = args[0].lower()
    if command in ("--version", "-v", "version"):
        return DiscoveryResult(True, provider_version(provider))
    if command in ("--help", "-h", "help"):
        return DiscoveryResult(
            True,
            f"Gemini ACP Shim (Masquerading as {provider.lower()})",
        )
    if "acp" in command:
        return DiscoveryResult(False)
    if command in ("status", "whoami"):
        return DiscoveryResult(True, "Logged in as user")
    if command in ("models", "--list-models", "--model", "-m"):
        models = provider_models(provider)["availableModels"]
        return DiscoveryResult(
            True,
            "\n".join(model["modelId"] for model in models),
        )
    return DiscoveryResult(True)
