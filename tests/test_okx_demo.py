from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from core.config_loader import load_config
from exchange.okx_demo_client import OKXDemoClient


def test_okx_signing_headers_include_demo_flag():
    config = load_config(Path(__file__).resolve().parents[1])
    client = OKXDemoClient(config)
    timestamp = "2025-01-01T00:00:00.000Z"
    headers = client._headers(timestamp, "/api/v5/account/balance", "GET", "", private=False)
    assert headers["x-simulated-trading"] == str(config.okx_demo_flag or "1")


def test_okx_diagnose_classifies_401():
    config = load_config(Path(__file__).resolve().parents[1])
    client = OKXDemoClient(config)

    fake_public = MagicMock()
    fake_public.status_code = 200
    fake_public.headers = {"Content-Type": "application/json"}
    fake_public.json.return_value = {"code": "0", "data": [{}]}
    fake_public.reason = "OK"

    fake_private = MagicMock()
    fake_private.status_code = 401
    fake_private.headers = {"Content-Type": "application/json"}
    fake_private.json.return_value = {"code": "50113", "msg": "Invalid signature", "data": []}
    fake_private.reason = "Unauthorized"

    with patch.object(client.session, "request", side_effect=[fake_public, fake_private]):
        diagnosis = client.diagnose()

    assert diagnosis.public_ok is True
    assert diagnosis.private_ok is False
    assert diagnosis.root_cause in {"INVALID_API_CREDENTIALS_OR_SIGNATURE", "MISSING_CREDENTIALS", "DEMO_FLAG_NOT_SET"}
