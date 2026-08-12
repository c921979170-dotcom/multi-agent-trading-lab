from __future__ import annotations

from typing import List

from ..schemas import AccountSnapshot, PositionAction


class PositionManagerAgent:
    display_name = "仓位官"
    code_name = "position_manager"

    def assess(self, account_snapshot: AccountSnapshot) -> List[PositionAction]:
        actions: List[PositionAction] = []
        for position in account_snapshot.positions:
            if position.unrealized_pnl < -10:
                actions.append(
                    PositionAction(
                        symbol=position.symbol,
                        action="close",
                        adjustment_reason="Unrealized PnL breached fallback loss threshold.",
                        position_status="risk_off",
                    )
                )
            elif position.unrealized_pnl > 10:
                actions.append(
                    PositionAction(
                        symbol=position.symbol,
                        action="trail",
                        adjustment_reason="Lock partial profit and trail risk.",
                        position_status="protect_profit",
                    )
                )
            else:
                actions.append(
                    PositionAction(
                        symbol=position.symbol,
                        action="hold",
                        adjustment_reason="Position is stable under current risk policy.",
                        position_status="stable",
                    )
                )
        return actions
