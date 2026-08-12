from __future__ import annotations

from typing import List, Optional

from ..model_gateway import BaseModelProvider
from ..schemas import ExecutionPlan, PositionAction, PositionAssessment, TradeIntent, TradeThesisOutput, coerce_confidence, normalize_symbol, to_primitive


class CommanderAgent:
    display_name = "司令"
    code_name = "commander"

    def __init__(self, model_gateway: BaseModelProvider):
        self.model_gateway = model_gateway

    def _fallback(
        self,
        theses: List[TradeThesisOutput],
        execution_plans: List[ExecutionPlan],
        position_actions: List[PositionAction],
        trading_enabled: bool,
        error: str,
    ) -> TradeIntent:
        best_thesis = max(theses, key=lambda item: item.confidence, default=None)
        matching_plan: Optional[ExecutionPlan] = None
        if best_thesis:
            matching_plan = next((item for item in execution_plans if item.symbol == best_thesis.symbol), None)
        if not best_thesis:
            return TradeIntent(
                action="NO_TRADE",
                symbol="NONE",
                rationale="当前没有可执行的交易命题。",
                execution_plan=None,
                position_action=None,
                risk_note="回退模式优先选择不交易。",
                meta=to_primitive_meta(False, "MODEL_FALLBACK", [error]),
            )

        action = "OPEN" if trading_enabled and not best_thesis.no_trade_reason else "OBSERVE_ONLY"
        if best_thesis.confidence < 0.60:
            action = "NO_TRADE"
        return TradeIntent(
            action=action,
            symbol=best_thesis.symbol if action not in {"NO_TRADE", "OBSERVE_ONLY"} else (best_thesis.symbol or "NONE"),
            rationale=best_thesis.thesis if not best_thesis.no_trade_reason else best_thesis.no_trade_reason,
            execution_plan=matching_plan,
            position_action=next((item for item in position_actions if item.symbol == best_thesis.symbol), None),
            risk_note="回退模式下由司令做保守裁决。",
            confidence=best_thesis.confidence,
            meta=to_primitive_meta(False, "MODEL_FALLBACK", [error]),
        )

    def decide(
        self,
        theses: List[TradeThesisOutput],
        execution_plans: List[ExecutionPlan],
        position_assessment: PositionAssessment,
        trading_enabled: bool,
        external_context: str = "",
        active_constraints: List[str] | None = None,
    ) -> TradeIntent:
        position_actions = position_assessment.actions
        payload = {
            "theses": [to_primitive(item) for item in theses],
            "execution_plans": [to_primitive(item) for item in execution_plans],
            "position_assessment": to_primitive(position_assessment),
            "position_actions": [to_primitive(item) for item in position_actions],
            "trading_enabled": trading_enabled,
            "external_context": external_context,
            "active_constraints": active_constraints or [],
            "allowed_actions": ["NO_TRADE", "OBSERVE_ONLY", "OPEN", "CLOSE", "REDUCE", "TRAIL", "REVERSE"],
        }
        result = self.model_gateway.chat_json(
            agent_name=self.code_name,
            system_prompt=(
                "你是 AI 交易系统的司令。"
                "你会收到交易命题、执行计划、风险评估和外部上下文，并保留最终否决权。"
                "返回 JSON，action、symbol、confidence 等机器字段保持英文约定，"
                "但 rationale 和 risk_note 必须使用简体中文。"
                "当机会质量不足或约束冲突时，优先选择 NO_TRADE。"
            ),
            user_payload=payload,
            required_keys=["action", "symbol", "rationale", "risk_note", "confidence"],
        )
        if not result.ok:
            return self._fallback(theses, execution_plans, position_actions, trading_enabled, result.error)

        content = result.content
        action = str(content["action"]).upper()
        if action not in {"NO_TRADE", "OBSERVE_ONLY", "OPEN", "CLOSE", "REDUCE", "TRAIL", "REVERSE"}:
            action = "NO_TRADE"
        symbol = normalize_symbol(content.get("symbol"))
        if not symbol and action not in {"NO_TRADE", "OBSERVE_ONLY"}:
            return self._fallback(theses, execution_plans, position_actions, trading_enabled, "司令没有返回有效交易标的。")
        plan = next((item for item in execution_plans if item.symbol == symbol), None)
        position_action = next((item for item in position_actions if item.symbol == symbol), None)
        return TradeIntent(
            action=action,
            symbol=symbol or "NONE",
            rationale=str(content["rationale"]),
            execution_plan=plan,
            position_action=position_action,
            risk_note=str(content["risk_note"]),
            confidence=coerce_confidence(content.get("confidence"), 0.0),
            meta=to_primitive_meta(True, result.status, []),
        )


def to_primitive_meta(used_model: bool, model_status: str, notes: list[str]):
    from ..schemas import AgentMeta

    return AgentMeta(used_model=used_model, model_status=model_status, notes=notes)
