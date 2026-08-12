from __future__ import annotations

from typing import List

from ..model_gateway import BaseModelProvider
from ..schemas import AgentMeta, MarketIntelligenceOutput, MarketSnapshot, TradeThesisOutput, coerce_confidence, normalize_symbol


class TradeThesisAgent:
    display_name = "交易判断官"
    code_name = "trade_thesis"

    def __init__(self, model_gateway: BaseModelProvider):
        self.model_gateway = model_gateway

    def _fallback(self, snapshot: MarketSnapshot, intelligence: MarketIntelligenceOutput, external_context: str, error: str) -> List[TradeThesisOutput]:
        theses: List[TradeThesisOutput] = []
        for symbol in intelligence.watchlist:
            item = snapshot.snapshots[symbol]
            tradable = abs(item.change_24h_pct) > 1.0
            theses.append(
                TradeThesisOutput(
                    symbol=symbol,
                    bias="long" if item.change_24h_pct >= 0 else "short",
                    thesis=f"{symbol} 基于 24h 变动 {item.change_24h_pct:.2f}% 的回退命题。",
                    setup_type="fallback_setup",
                    confidence=min(max(abs(item.change_24h_pct) / 10.0, 0.35), 0.72),
                    invalidation=f"{symbol} 丢失当前 1h 结构。",
                    rationale=external_context[:160] if external_context else "当前没有外部上下文，先依赖内部行情。",
                    no_trade_reason="" if tradable else "模型不可用且当前动能不足，维持观望。",
                    meta=AgentMeta(used_model=False, model_status="MODEL_FALLBACK", notes=[error]),
                )
            )
        return theses

    def build(
        self,
        snapshot: MarketSnapshot,
        intelligence: MarketIntelligenceOutput,
        external_context: str = "",
        active_constraints: List[str] | None = None,
    ) -> List[TradeThesisOutput]:
        payload = {
            "market_state": intelligence.market_state,
            "regime_tags": intelligence.regime_tags,
            "watchlist": intelligence.watchlist,
            "opportunity_map": intelligence.opportunity_map,
            "briefing": intelligence.briefing,
            "external_context": external_context,
            "active_constraints": active_constraints or [],
            "symbols": {
                symbol: {
                    "last_price": snapshot.snapshots[symbol].last_price,
                    "change_24h_pct": snapshot.snapshots[symbol].change_24h_pct,
                    "timeframe_bias": snapshot.snapshots[symbol].timeframe_bias,
                    "timeframe_closes": snapshot.snapshots[symbol].timeframe_closes,
                }
                for symbol in intelligence.watchlist
                if symbol in snapshot.snapshots
            },
        }
        result = self.model_gateway.chat_json(
            agent_name=self.code_name,
            system_prompt=(
                "你是 AI 交易系统的交易判断官。"
                "请基于市场情报和外部上下文形成可交易命题，或明确给出不交易理由。"
                "返回 JSON，symbol、bias、setup_type 等机器字段保持英文约定，"
                "但 thesis、invalidation、rationale、no_trade_reason 等说明性字段必须使用简体中文。"
            ),
            user_payload=payload,
            required_keys=["items"],
        )
        if not result.ok:
            return self._fallback(snapshot, intelligence, external_context, result.error)

        theses: List[TradeThesisOutput] = []
        for item in result.content.get("items", []):
            if not isinstance(item, dict):
                continue
            symbol = normalize_symbol(item.get("symbol"))
            if symbol not in snapshot.snapshots:
                continue
            confidence = coerce_confidence(item.get("confidence"), 0.0)
            if confidence <= 0.0 and str(item.get("thesis", "")).strip() and not str(item.get("no_trade_reason", "")).strip():
                confidence = 0.58
            theses.append(
                TradeThesisOutput(
                    symbol=symbol,
                    bias=str(item.get("bias", "neutral")),
                    thesis=str(item.get("thesis", "")).strip(),
                    setup_type=str(item.get("setup_type", "unknown")),
                    confidence=confidence,
                    invalidation=str(item.get("invalidation", "")).strip(),
                    rationale=str(item.get("rationale", "")).strip(),
                    no_trade_reason=str(item.get("no_trade_reason", "")).strip(),
                    meta=AgentMeta(used_model=True, model_status=result.status),
                )
            )
        return theses or self._fallback(snapshot, intelligence, external_context, "模型没有返回有效的交易命题。")
