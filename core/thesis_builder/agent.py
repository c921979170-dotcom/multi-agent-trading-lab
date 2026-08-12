from __future__ import annotations

from typing import List

from ..model_gateway import BaseModelProvider
from ..schemas import AgentMeta, MarketReaderOutput, MarketSnapshot, ThesisOutput, coerce_confidence, normalize_symbol


class ThesisBuilderAgent:
    display_name = "策略官"
    code_name = "thesis_builder"

    def __init__(self, model_gateway: BaseModelProvider):
        self.model_gateway = model_gateway

    def _fallback(self, snapshot: MarketSnapshot, market_view: MarketReaderOutput, error: str) -> List[ThesisOutput]:
        theses: List[ThesisOutput] = []
        for symbol in market_view.watchlist:
            item = snapshot.snapshots[symbol]
            no_trade_reason = "模型暂不可用，当前没有足够清晰的交易命题。"
            if abs(item.change_24h_pct) > 1.0:
                no_trade_reason = ""
            theses.append(
                ThesisOutput(
                    symbol=symbol,
                    thesis=f"{symbol} 基于 24小时波动 {item.change_24h_pct:.2f}% 的回退命题。",
                    setup_type="fallback_setup",
                    confidence=min(max(abs(item.change_24h_pct) / 10.0, 0.35), 0.70),
                    invalidation=f"{symbol} 失守当前 1小时结构。",
                    no_trade_reason=no_trade_reason,
                    meta=AgentMeta(
                        used_model=False,
                        model_status="MODEL_FALLBACK",
                        notes=[error],
                    ),
                )
            )
        return theses

    def build(self, snapshot: MarketSnapshot, market_view: MarketReaderOutput) -> List[ThesisOutput]:
        payload = {
            "market_state": market_view.market_state,
            "regime_tags": market_view.regime_tags,
            "watchlist": market_view.watchlist,
            "opportunity_map": market_view.opportunity_map,
            "symbols": {
                symbol: {
                    "last_price": snapshot.snapshots[symbol].last_price,
                    "change_24h_pct": snapshot.snapshots[symbol].change_24h_pct,
                    "timeframe_bias": snapshot.snapshots[symbol].timeframe_bias,
                    "timeframe_closes": snapshot.snapshots[symbol].timeframe_closes,
                }
                for symbol in market_view.watchlist
                if symbol in snapshot.snapshots
            },
        }
        result = self.model_gateway.chat_json(
            agent_name=self.code_name,
            system_prompt=(
                "你是 AI 交易系统的策略官。"
                "请为每个关注标的生成交易命题，或明确写出不交易理由。"
                "返回 JSON，symbol、setup_type、confidence 等机器字段保持英文约定，"
                "但 thesis、invalidation、no_trade_reason 必须使用简体中文。"
            ),
            user_payload=payload,
            required_keys=["items"],
        )
        if not result.ok:
            return self._fallback(snapshot, market_view, result.error)

        theses: List[ThesisOutput] = []
        for item in result.content.get("items", []):
            if not isinstance(item, dict):
                continue
            symbol = normalize_symbol(item.get("symbol", ""))
            if symbol not in snapshot.snapshots:
                continue
            thesis_text = str(item.get("thesis", "")).strip()
            no_trade_reason = str(item.get("no_trade_reason", "")).strip()
            if not thesis_text and not no_trade_reason:
                no_trade_reason = "模型没有给出明确可执行的交易命题。"
            confidence = coerce_confidence(item.get("confidence", 0.0), 0.0)
            if confidence <= 0.0 and thesis_text and not no_trade_reason:
                confidence = 0.58
            theses.append(
                ThesisOutput(
                    symbol=symbol,
                    thesis=thesis_text,
                    setup_type=str(item.get("setup_type", "unknown")),
                    confidence=confidence,
                    invalidation=str(item.get("invalidation", "")),
                    no_trade_reason=no_trade_reason,
                    meta=AgentMeta(
                        used_model=True,
                        model_status=result.status,
                        notes=["模型未返回数值型置信度，系统已默认补成 0.58。"] if item.get("confidence") in (None, "", 0, "0", "0.0") and confidence == 0.58 else [],
                    ),
                )
            )
        return theses or self._fallback(snapshot, market_view, "模型没有返回有效的交易命题。")
