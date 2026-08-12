from __future__ import annotations

from typing import List

from ..schemas import ExecutionPlan, MarketSnapshot, ThesisOutput


class ExecutionPlannerAgent:
    display_name = "执行官"
    code_name = "execution_planner"

    def plan(self, snapshot: MarketSnapshot, theses: List[ThesisOutput]) -> List[ExecutionPlan]:
        plans: List[ExecutionPlan] = []
        for thesis in theses:
            item = snapshot.snapshots.get(thesis.symbol)
            if not item or thesis.no_trade_reason:
                continue
            side = "buy" if thesis.setup_type.lower() not in {"short", "bearish", "pullback_short"} else "sell"
            last_price = item.last_price or 0.0
            stop_price = last_price * (0.985 if side == "buy" else 1.015)
            take_profit = last_price * (1.025 if side == "buy" else 0.975)
            plans.append(
                ExecutionPlan(
                    symbol=thesis.symbol,
                    side=side,
                    timeframe="1h",
                    entry_mode="limit_into_zone",
                    entry_zone=f"{last_price * 0.997:.4f} - {last_price * 1.003:.4f}",
                    stop_loss=f"{stop_price:.4f}",
                    take_profit=f"{take_profit:.4f}",
                    cancel_rule="Cancel if not filled within 2x 15m candles or thesis invalidates.",
                    hold_plan="Move stop when price reaches 1R. Scale out only after structure confirms.",
                    size_hint="Use demo-only small size; risk cap 1%.",
                    rationale=thesis.thesis,
                )
            )
        return plans
