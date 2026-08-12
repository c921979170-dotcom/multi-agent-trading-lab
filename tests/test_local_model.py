from __future__ import annotations

from pathlib import Path

import pytest

from core.config_loader import load_config
from core.model_gateway import build_model_gateway


def test_default_provider_probe_returns_structured_status():
    config = load_config(Path(__file__).resolve().parents[1])
    gateway = build_model_gateway(config)
    probe = gateway.probe()
    assert probe.status in {"MODEL_READY", "MODEL_NOT_FOUND", "MODEL_UNAVAILABLE", "MODEL_ERROR"}
    assert probe.base_url
    assert probe.provider


def test_default_provider_real_call_if_ready():
    config = load_config(Path(__file__).resolve().parents[1])
    gateway = build_model_gateway(config)
    probe = gateway.probe()
    if probe.status != "MODEL_READY":
        pytest.skip(probe.error or probe.status)
    result = gateway.chat_json(
        agent_name="test_local_model",
        system_prompt="Return JSON with exactly one key named pong.",
        user_payload={"ping": "ping"},
        required_keys=["pong"],
    )
    assert result.ok, result.error
    assert "pong" in result.content
