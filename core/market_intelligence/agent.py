from __future__ import annotations

import json
from typing import Dict, List

from ..model_gateway import BaseModelProvider
from ..schemas import (
    AgentMeta,
    ExternalContext,
    MarketIntelligenceOutput,
    MarketSnapshot,
    normalize_symbol,
    to_primitive,
)


class MarketIntelligenceAgent:
    display_name = "市场情报官"
    code_name = "market_intelligence"

    def __init__(self, model_gateway: BaseModelProvider):
        self.model_gateway = model_gateway

    def _fallback(self, snapshot: MarketSnapshot, max_watchlist_size: int, error: str) -> MarketIntelligenceOutput:
        ranked = sorted(
            snapshot.snapshots.values(),
            key=lambda item: (abs(item.change_24h_pct), item.volume_24h),
            reverse=True,
        )
        watchlist = [item.symbol for item in ranked[:max_watchlist_size]]
        opportunity_map: Dict[str, str] = {}
        for item in ranked[:max_watchlist_size]:
            direction = "偏多" if item.change_24h_pct >= 0 else "偏空"
            opportunity_map[item.symbol] = f"{direction} | 24h={item.change_24h_pct:.2f}% | 量能={item.volume_24h:.0f}"
        return MarketIntelligenceOutput(
            market_state="mixed",
            regime_tags=["fallback_rules"],
            watchlist=watchlist,
            opportunity_map=opportunity_map,
            summary="模型不可用，改用规则化市场情报回退结果。",
            briefing="当前未整理外部上下文，先基于行情做内部观察。",
            needs_external_context=False,
            external_query="",
            meta=AgentMeta(used_model=False, model_status="MODEL_FALLBACK", notes=[error]),
        )

    def analyze(
        self,
        snapshot: MarketSnapshot,
        max_watchlist_size: int,
        active_constraints: List[str] | None = None,
    ) -> MarketIntelligenceOutput:
        payload = {
            "session_id": snapshot.session_id,
            "symbols": {
                symbol: {
                    "last_price": item.last_price,
                    "change_24h_pct": item.change_24h_pct,
                    "volume_24h": item.volume_24h,
                    "timeframe_bias": item.timeframe_bias,
                    "notes": item.notes,
                }
                for symbol, item in snapshot.snapshots.items()
            },
            "warnings": snapshot.warnings,
            "max_watchlist_size": max_watchlist_size,
            "active_constraints": active_constraints or [],
        }
        result = self.model_gateway.chat_json(
            agent_name=self.code_name,
            system_prompt=(
                "你是 AI 交易系统的市场情报官。"
                "只允许分析候选池中的标的。"
                "请返回 JSON，并确保 market_state、regime_tags、watchlist 等机器字段保持英文约定，"
                "但 summary、briefing、opportunity_map 中的说明文字必须使用简体中文。"
                "如果需要外部信息，请在 briefing 中用中文说明原因，并给出 external_query。"
            ),
            user_payload=payload,
            required_keys=[
                "market_state",
                "regime_tags",
                "watchlist",
                "opportunity_map",
                "summary",
                "briefing",
                "needs_external_context",
                "external_query",
            ],
        )
        if not result.ok:
            return self._fallback(snapshot, max_watchlist_size, result.error)

        content = result.content
        watchlist: List[str] = []
        for raw_item in content.get("watchlist", []):
            symbol = normalize_symbol(raw_item)
            if symbol and symbol in snapshot.snapshots and symbol not in watchlist:
                watchlist.append(symbol)
            if len(watchlist) >= max_watchlist_size:
                break
        if not watchlist:
            return self._fallback(snapshot, max_watchlist_size, "模型没有返回有效的关注标的。")

        opportunity_map: Dict[str, str] = {}
        raw_map = content.get("opportunity_map", {})
        if isinstance(raw_map, dict):
            for key, value in raw_map.items():
                symbol = normalize_symbol(key)
                if not symbol:
                    continue
                opportunity_map[symbol] = value if isinstance(value, str) else json.dumps(to_primitive(value), ensure_ascii=False)

        external_query = ""
        raw_external_query = content.get("external_query", "")
        if isinstance(raw_external_query, str) and raw_external_query.strip().lower() not in {"", "none", "null"}:
            external_query = raw_external_query.strip()
        elif isinstance(raw_external_query, dict):
            query_value = raw_external_query.get("query")
            if isinstance(query_value, str) and query_value.strip():
                external_query = query_value.strip()

        return MarketIntelligenceOutput(
            market_state=str(content["market_state"]),
            regime_tags=[str(item) for item in content["regime_tags"]],
            watchlist=watchlist,
            opportunity_map=opportunity_map,
            summary=str(content["summary"]),
            briefing=str(content.get("briefing", "")),
            needs_external_context=bool(content["needs_external_context"]) and bool(external_query),
            external_query=external_query,
            meta=AgentMeta(used_model=True, model_status=result.status),
        )

    def attach_external_context(self, output: MarketIntelligenceOutput, context_payload: Dict[str, str], skill_name: str, status: str) -> MarketIntelligenceOutput:
        summary = str(context_payload.get("summary", "")).strip()
        headlines = [str(item).strip() for item in context_payload.get("headlines", []) if str(item).strip()] if isinstance(context_payload.get("headlines"), list) else []
        output.external_context = ExternalContext(
            query=output.external_query,
            summary=summary,
            headlines=headlines,
            source_skill=skill_name,
            raw=dict(context_payload),
        )
        if summary:
            if output.briefing:
                output.briefing = f"{output.briefing} | 外部信息：{summary}"
            else:
                output.briefing = summary
        output.meta.used_skill = bool(skill_name)
        output.meta.skill_status = status
        if skill_name:
            output.meta.notes.append(f"skill_invoked:{skill_name}")
        return output
