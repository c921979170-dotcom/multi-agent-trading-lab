from __future__ import annotations

from decimal import Decimal

from core.config_loader import AppConfig
from core.schemas import OrderExecutionResult, TradeIntent

from .market_data import MarketDataService
from .okx_demo_client import OKXDemoClient


class OrderManager:
    def __init__(self, client: OKXDemoClient, config: AppConfig):
        self.client = client
        self.config = config

    def execute(self, intent: TradeIntent) -> OrderExecutionResult:
        if intent.action not in {"OPEN", "CLOSE", "REDUCE", "REVERSE", "TRAIL"}:
            return OrderExecutionResult(ok=True, message=f"No order needed for action {intent.action}.", symbol=intent.symbol)

        if not self.config.enable_paper_action_test:
            return OrderExecutionResult(
                ok=False,
                message="Paper action test is disabled; order submission is blocked.",
                symbol=intent.symbol,
                side=intent.execution_plan.side if intent.execution_plan else "",
            )

        if not self.config.okx_private_ready:
            return OrderExecutionResult(
                ok=False,
                message="Missing OKX Demo private credentials, cannot place demo order.",
                symbol=intent.symbol,
                side=intent.execution_plan.side if intent.execution_plan else "",
            )

        plan = intent.execution_plan
        if not plan:
            return OrderExecutionResult(ok=False, message="Missing execution plan.", symbol=intent.symbol)

        inst_type = self.client.preferred_inst_type()
        inst_id = MarketDataService.instrument_id(plan.symbol, inst_type)
        is_paper_action_test = "PAPER_ACTION_TEST_OVERRIDE" in (intent.meta.notes or [])
        size = self._resolve_size(inst_type, inst_id, is_paper_action_test)
        payload = {
            "instId": inst_id,
            "tdMode": "cash" if inst_type == "SPOT" else "cross",
            "side": plan.side,
            "ordType": "market" if is_paper_action_test else "limit",
            "sz": size,
        }
        if inst_type == "SWAP" and self.client.requires_pos_side():
            payload["posSide"] = "long" if plan.side.lower() == "buy" else "short"
        if payload["ordType"] == "limit":
            payload["px"] = plan.entry_zone.split(" - ")[0]
        response = self.client.place_order(payload)
        if not response.get("ok"):
            return OrderExecutionResult(
                ok=False,
                message=response.get("message", "OKX order placement failed."),
                symbol=plan.symbol,
                side=plan.side,
                raw=response,
            )

        order_data = (response.get("data") or [{}])[0]
        return OrderExecutionResult(
            ok=True,
            message="Demo order submitted for minimal action verification." if is_paper_action_test else "Demo order submitted.",
            order_id=str(order_data.get("ordId", "")),
            symbol=plan.symbol,
            side=plan.side,
            raw=response,
        )

    def _resolve_size(self, inst_type: str, inst_id: str, is_paper_action_test: bool) -> str:
        details = self.client.get_instruments(inst_type, inst_id)
        if not details.get("ok"):
            if inst_type == "SPOT":
                return "0.001"
            return "0.01"
        row = (details.get("data") or [{}])[0]
        min_size = str(row.get("minSz", "0.001") or "0.001")
        lot_size = str(row.get("lotSz", min_size) or min_size)
        if not is_paper_action_test:
            return self.client.quantize_size(min_size, lot_size)
        try:
            base_size = Decimal(self.config.paper_action_test_size or min_size)
            min_size_dec = Decimal(min_size)
            chosen = max(base_size, min_size_dec)
            return self.client.quantize_size(str(chosen), lot_size)
        except Exception:
            return min_size
