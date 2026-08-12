from __future__ import annotations

from pathlib import Path

from core.config_loader import load_config
from core.model_gateway import OpenAICompatibleProvider, OllamaNativeProvider, build_model_gateway


def test_provider_factory_uses_ollama_by_default():
    config = load_config(Path(__file__).resolve().parents[1])
    config.model_provider = "ollama_native"
    gateway = build_model_gateway(config)
    assert isinstance(gateway, OllamaNativeProvider)


def test_provider_factory_supports_openai_compatible():
    config = load_config(Path(__file__).resolve().parents[1])
    config.model_provider = "local_openai_compatible"
    gateway = build_model_gateway(config)
    assert isinstance(gateway, OpenAICompatibleProvider)
