from __future__ import annotations

from ..model_gateway import BaseModelProvider
from ..schemas import AgentMeta, ReviewRecord, SessionArtifacts, coerce_int, to_primitive


class ReviewerAgent:
    display_name = "复盘官"
    code_name = "reviewer"

    def __init__(self, model_gateway: BaseModelProvider):
        self.model_gateway = model_gateway

    def review(self, artifacts: SessionArtifacts) -> ReviewRecord:
        payload = {
            "runtime_status": to_primitive(artifacts.runtime_status),
            "trade_intent": to_primitive(artifacts.trade_intent),
            "execution_result": to_primitive(artifacts.execution_result) if artifacts.execution_result else {},
            "warnings": artifacts.warnings,
            "watchlist": artifacts.market_reader_output.watchlist,
        }
        result = self.model_gateway.chat_json(
            agent_name=self.code_name,
            system_prompt=(
                "你是 AI 交易系统的复盘官。"
                "请总结本轮做得好的地方、失败模式和下一轮改进建议。"
                "返回 JSON，behavior_score 保持数值字段，"
                "但 trade_review、failure_mode、success_pattern、improvement_note 必须使用简体中文。"
            ),
            user_payload=payload,
            required_keys=[
                "trade_review",
                "failure_mode",
                "success_pattern",
                "behavior_score",
                "improvement_note",
            ],
        )
        if not result.ok:
            return ReviewRecord(
                trade_review="本轮复盘使用回退逻辑，因为本地模型暂不可用。",
                failure_mode=result.error or "模型不可用。",
                success_pattern="系统仍已安全保存会话、订单与任务记录。",
                behavior_score=60,
                improvement_note="请先恢复本地模型，再重新运行复盘。",
                meta=AgentMeta(used_model=False, model_status="MODEL_FALLBACK", notes=[result.error]),
            )

        content = result.content
        return ReviewRecord(
            trade_review=str(content["trade_review"]),
            failure_mode=str(content["failure_mode"]),
            success_pattern=str(content["success_pattern"]),
            behavior_score=coerce_int(content["behavior_score"], 60),
            improvement_note=str(content["improvement_note"]),
            meta=AgentMeta(used_model=True, model_status=result.status),
        )
