from __future__ import annotations

from typing import Iterable, List

from ..model_gateway import BaseModelProvider
from ..schemas import AgentMeta, EvolutionRecord, ReviewRecord, SessionArtifacts, coerce_int, to_primitive


class ReviewEvolutionAgent:
    display_name = "复盘进化官"
    code_name = "review_evolution"

    def __init__(self, model_gateway: BaseModelProvider):
        self.model_gateway = model_gateway

    def review(self, artifacts: SessionArtifacts) -> ReviewRecord:
        payload = {
            "runtime_status": to_primitive(artifacts.runtime_status),
            "trade_intent": to_primitive(artifacts.trade_intent),
            "execution_result": to_primitive(artifacts.execution_result) if artifacts.execution_result else {},
            "watchlist": artifacts.market_intelligence_output.watchlist,
            "briefing": artifacts.market_intelligence_output.briefing,
            "external_context": to_primitive(artifacts.external_context),
            "active_constraints": artifacts.active_constraints.constraints,
            "warnings": artifacts.warnings,
        }
        result = self.model_gateway.chat_json(
            agent_name=self.code_name,
            system_prompt=(
                "你是 AI 交易系统的复盘进化官。"
                "请返回 JSON，behavior_score 与 constraints 等机器字段保持结构化，"
                "但 trade_review、failure_mode、success_pattern、improvement_note、policy_hint、prompt_hint "
                "等说明性字段必须使用简体中文。"
            ),
            user_payload=payload,
            required_keys=[
                "trade_review",
                "failure_mode",
                "success_pattern",
                "behavior_score",
                "improvement_note",
                "policy_hint",
                "prompt_hint",
                "constraints",
            ],
        )
        if not result.ok:
            return ReviewRecord(
                trade_review="模型不可用，改用回退复盘。",
                failure_mode=result.error or "模型不可用。",
                success_pattern="系统仍然完整保存了 session、订单与任务记录。",
                behavior_score=60,
                improvement_note="先恢复本地模型，再重新评估下一轮 prompt 与 policy。",
                policy_hint="低置信度时保持不交易优先级更高。",
                prompt_hint="要求交易判断官更明确写出 no-trade 原因。",
                constraints=["低置信度时优先不交易"],
                meta=AgentMeta(used_model=False, model_status="MODEL_FALLBACK", notes=[result.error]),
            )

        content = result.content
        return ReviewRecord(
            trade_review=str(content["trade_review"]),
            failure_mode=str(content["failure_mode"]),
            success_pattern=str(content["success_pattern"]),
            behavior_score=coerce_int(content["behavior_score"], 60),
            improvement_note=str(content["improvement_note"]),
            policy_hint=str(content.get("policy_hint", "")),
            prompt_hint=str(content.get("prompt_hint", "")),
            constraints=[str(item) for item in content.get("constraints", []) if str(item).strip()],
            meta=AgentMeta(used_model=True, model_status=result.status),
        )

    def evolve(self, reviews: Iterable[ReviewRecord]) -> EvolutionRecord:
        review_list = list(reviews)
        recent_constraints: List[str] = []
        for item in review_list[:5]:
            recent_constraints.extend([str(text) for text in item.constraints if str(text).strip()])
        policy_notes = [item.improvement_note for item in review_list[:3] if item.improvement_note] or ["优先检查约束触发频率是否异常，并确认 no-trade 解释是否足够清晰。"]
        return EvolutionRecord(
            experiment_proposals=[
                "统计各类约束的触发频率，确认是否存在异常高频触发。",
                "检查 crowded risk 判定是否过敏，再在风险允许前提下评估配置是否需要调整。",
            ],
            prompt_revision_candidates=[
                "要求交易判断官把 bias、setup_type、失效条件写得更短更明确。",
                "要求司令在 veto 时明确写出是风险否决还是机会质量不足。",
            ],
            policy_tuning_notes=policy_notes,
            next_iteration_focus="优先检查约束触发是否过于频繁，并让 veto / no-trade 理由更可追踪。",
            policy_hint="若 market_intelligence 的外部 briefing 为空，则保持更审慎的开仓倾向，并先检查风险约束是否异常敏感。",
            prompt_hint="把 active constraints 作为交易判断官和司令输入的第一屏内容。",
            constraints=list(dict.fromkeys(recent_constraints[:6] or ["外部上下文缺失时降低开仓倾向", "低置信度 thesis 优先不交易"])),
        )
