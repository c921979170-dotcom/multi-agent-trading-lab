from __future__ import annotations

from typing import List

from ..schemas import AccountSnapshot, ExecutionPlan, MarketSnapshot, PositionAction, PositionAssessment, TradeThesisOutput


class ExecutionRiskAgent:
    display_name = "执行风控官"
    code_name = "execution_risk"

    def assess_positions(self, account_snapshot: AccountSnapshot, max_open_positions: int, active_constraints: List[str] | None = None) -> PositionAssessment:
        actions: List[PositionAction] = []
        active_symbols: List[str] = []
        for position in account_snapshot.positions:
            active_symbols.append(position.symbol)
            if position.unrealized_pnl < -10:
                action = "close"
                reason = "浮亏超过回退阈值，先收缩风险。"
                status = "risk_off"
            elif position.unrealized_pnl > 10:
                action = "trail"
                reason = "已有浮盈，优先保护利润。"
                status = "protect_profit"
            else:
                action = "hold"
                reason = "仓位暂时稳定，维持观察。"
                status = "stable"
            actions.append(PositionAction(symbol=position.symbol, action=action, adjustment_reason=reason, position_status=status))

        remaining_slots = max(max_open_positions - len(active_symbols), 0)
        constraint_text = "; ".join(active_constraints or [])
        summary = (
            f"当前持仓 {len(active_symbols)} 个，剩余可开仓位 {remaining_slots} 个。"
            + (f" 生效约束：{constraint_text}" if constraint_text else "")
        )
        return PositionAssessment(
            actions=actions,
            risk_state="readonly" if not account_snapshot.trading_enabled else ("crowded" if remaining_slots == 0 else "normal"),
            summary=summary,
            active_symbols=active_symbols,
            max_new_positions=remaining_slots,
            trading_enabled=account_snapshot.trading_enabled,
        )

    def build_execution_plan(
        self,
        snapshot: MarketSnapshot,
        theses: List[TradeThesisOutput],
        account_snapshot: AccountSnapshot,
        position_assessment: PositionAssessment,
        active_constraints: List[str] | None = None,
    ) -> List[ExecutionPlan]:
        if not account_snapshot.trading_enabled:
            return []

        plans: List[ExecutionPlan] = []
        max_new_positions = position_assessment.max_new_positions
        used_slots = 0
        for thesis in theses:
            item = snapshot.snapshots.get(thesis.symbol)
            if not item or thesis.no_trade_reason:
                continue
            if thesis.symbol in position_assessment.active_symbols:
                continue
            if used_slots >= max_new_positions:
                break
            side = "buy" if thesis.bias.lower() not in {"short", "bearish"} else "sell"
            last_price = item.last_price or 0.0
            stop_price = last_price * (0.985 if side == "buy" else 1.015)
            take_profit = last_price * (1.025 if side == "buy" else 0.975)
            risk_guard = "若出现已有仓位冲突、约束触发或剩余仓位不足，则取消执行。"
            plans.append(
                ExecutionPlan(
                    symbol=thesis.symbol,
                    side=side,
                    timeframe="1h",
                    entry_mode="limit_into_zone",
                    entry_zone=f"{last_price * 0.997:.4f} - {last_price * 1.003:.4f}",
                    stop_loss=f"{stop_price:.4f}",
                    take_profit=f"{take_profit:.4f}",
                    cancel_rule="若 2 根 15m K 内未成交，或 thesis 失效，则取消。",
                    hold_plan="到 1R 后上移止损；已有浮盈则优先保护利润。",
                    size_hint="模拟盘小仓位，单笔风险控制在 1% 内。",
                    rationale=thesis.thesis or thesis.rationale,
                    risk_guard=risk_guard,
                    constraints_applied=list(active_constraints or []),
                )
            )
            used_slots += 1
        return plans
