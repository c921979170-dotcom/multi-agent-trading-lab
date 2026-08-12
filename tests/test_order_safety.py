from pathlib import Path
from unittest.mock import MagicMock

from core.config_loader import load_config
from core.schemas import ExecutionPlan, TradeIntent
from exchange.order_manager import OrderManager


def test_order_manager_requires_explicit_paper_action_switch():
    project_root = Path(__file__).resolve().parents[1]
    config = load_config(project_root)
    config.okx_demo_api_key = "demo-key"
    config.okx_demo_api_secret = "demo-secret"
    config.okx_demo_passphrase = "demo-passphrase"
    config.enable_paper_action_test = False

    client = MagicMock()
    client.preferred_inst_type.return_value = "SPOT"
    client.get_instruments.return_value = {
        "ok": True,
        "data": [{"minSz": "0.001", "lotSz": "0.001"}],
    }
    client.place_order.return_value = {"ok": True, "data": [{"ordId": "demo-order"}]}

    plan = ExecutionPlan(
        symbol="BTC",
        side="buy",
        timeframe="1h",
        entry_mode="limit",
        entry_zone="100 - 101",
        stop_loss="95",
        take_profit="110",
        cancel_rule="cancel after one session",
        hold_plan="paper test only",
        size_hint="minimum demo size",
    )
    intent = TradeIntent(
        action="OPEN",
        symbol="BTC",
        rationale="exercise the public-repository safety gate",
        execution_plan=plan,
        position_action=None,
        risk_note="paper action switch is disabled",
    )

    result = OrderManager(client, config).execute(intent)

    assert result.ok is False
    assert result.message == "Paper action test is disabled; order submission is blocked."
    client.place_order.assert_not_called()
