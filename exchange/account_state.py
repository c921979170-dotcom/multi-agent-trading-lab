from __future__ import annotations

from typing import List

from core.config_loader import AppConfig
from core.schemas import AccountSnapshot, PositionStatus

from .okx_demo_client import OKXDemoClient


class AccountStateService:
    def __init__(self, client: OKXDemoClient, config: AppConfig):
        self.client = client
        self.config = config

    def fetch(self) -> AccountSnapshot:
        if not self.config.okx_private_ready:
            return AccountSnapshot(
                mode=self.config.trader_mode,
                trading_enabled=False,
                readonly_reason=self.client.readonly_reason,
            )

        balance = self.client.get_account_balance()
        positions_payload = self.client.get_positions()
        if not balance.get("ok"):
            return AccountSnapshot(
                mode=self.config.trader_mode,
                trading_enabled=False,
                readonly_reason=balance.get("message", "account call failed"),
                raw={"balance": balance, "positions": positions_payload},
            )

        balance_rows = balance.get("data") or [{}]
        details = (balance_rows[0].get("details") if balance_rows else []) or [{}]
        first_detail = details[0] if details else {}

        positions: List[PositionStatus] = []
        for row in positions_payload.get("data") or []:
            inst_id = str(row.get("instId", ""))
            symbol = inst_id.split("-")[0] if inst_id else "UNKNOWN"
            positions.append(
                PositionStatus(
                    symbol=symbol,
                    size=float(row.get("pos", 0) or 0),
                    side=str(row.get("posSide", row.get("side", "net"))),
                    entry_price=float(row.get("avgPx", 0) or 0),
                    unrealized_pnl=float(row.get("upl", 0) or 0),
                    raw=row,
                )
            )

        return AccountSnapshot(
            mode=self.config.trader_mode,
            trading_enabled=True,
            readonly_reason="",
            equity=float(first_detail.get("eq", 0) or 0),
            available_balance=float(first_detail.get("availBal", 0) or 0),
            positions=positions,
            raw={"balance": balance_rows, "positions": positions_payload.get("data") or []},
        )
