from __future__ import annotations

from typing import Iterable

from ..schemas import EvolutionRecord, ReviewRecord


class EvolverAgent:
    display_name = "进化官"
    code_name = "evolver"

    def evolve(self, reviews: Iterable[ReviewRecord]) -> EvolutionRecord:
        review_list = list(reviews)
        weak_points = [item.failure_mode for item in review_list[:3]] or ["样本不足，先扩充观察周期。"]
        return EvolutionRecord(
            experiment_proposals=[
                "比较 15m 入场与 1h 入场的命中率差异。",
                "观察高波动时是否需要更严格的 no-trade 门槛。",
            ],
            prompt_revision_candidates=[
                "让大脑在低置信度时优先给出不交易结论。",
                "让执行官明确区分追突破与回踩挂单两种模式。",
            ],
            policy_tuning_notes=weak_points,
            next_iteration_focus="优先提升 watchlist 质量与执行取消规则的清晰度。",
        )
