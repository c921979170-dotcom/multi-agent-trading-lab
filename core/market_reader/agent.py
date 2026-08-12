from __future__ import annotations

import json
from typing import Any, Dict, List

from ..model_gateway import BaseModelProvider
from ..schemas import AgentMeta, MarketReaderOutput, MarketSnapshot, normalize_symbol, to_primitive


class MarketReaderAgent:
    display_name = "看盘官"
    code_name = "market_reader"

    def __init__(self, model_gateway: BaseModelProvider):
        self.model_gateway = model_gateway

    def _fallback(self, snapshot: MarketSnapshot, max_watchlist_size: int, error: str) -> MarketReaderOutput:
        ranked = sorted(
            snapshot.snapshots.values(),
            key=lambda item: (abs(item.change_24h_pct), item.volume_24h),
            reverse=True,
        )
        watchlist = [item.symbol for item in ranked[:max_watchlist_size]]
        opportunity_map: Dict[str, str] = {}
        for item in ranked[:max_watchlist_size]:
            direction = "偏多" if item.change_24h_pct >= 0 else "偏空"
            opportunity_map[item.symbol] = f"{direction} | 24小时涨跌 {item.change_24h_pct:.2f}% | 量能 {item.volume_24h:.0f}"
        return MarketReaderOutput(
            market_state="mixed",
            regime_tags=["fallback_rules"],
            watchlist=watchlist,
            opportunity_map=opportunity_map,
            summary="本轮市场观察使用回退逻辑，因为本地模型暂不可用。",
            needs_external_context=False,
            external_query="",
            meta=AgentMeta(
                used_model=False,
                model_status="MODEL_FALLBACK",
                notes=[error],
            ),
        )

    def analyze(self, snapshot: MarketSnapshot, max_watchlist_size: int) -> MarketReaderOutput:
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
        }
        result = self.model_gateway.chat_json(
            agent_name=self.code_name,
            system_prompt=(
                "你是 AI 交易系统的看盘官。"
                "只允许从 BTC、ETH、SOL、AAVE 中选择关注标的。"
                "返回 JSON，market_state、regime_tags、watchlist 等机器字段保持英文约定，"
                "但 summary 和 opportunity_map 中的说明文字必须使用简体中文。"
            ),
            user_payload=payload,
            required_keys=[
                "market_state",
                "regime_tags",
                "watchlist",
                "opportunity_map",
                "summary",
                "needs_external_context",
                "external_query",
            ],
        )
        if not result.ok:
            return self._fallback(snapshot, max_watchlist_size, result.error)

        content = result.content
        watchlist: List[str] = []
        invalid_watchlist_items: List[str] = []
        for raw_item in content.get("watchlist", []):
            symbol = normalize_symbol(raw_item)
            if symbol and symbol in snapshot.snapshots and symbol not in watchlist:
                watchlist.append(symbol)
            elif raw_item not in (None, "", {}):
                invalid_watchlist_items.append(str(raw_item))
            if len(watchlist) >= max_watchlist_size:
                break

        opportunity_map: Dict[str, str] = {}
        raw_opportunity_map = content.get("opportunity_map", {})
        if isinstance(raw_opportunity_map, dict):
            iterable = raw_opportunity_map.items()
        else:
            iterable = []
        for key, value in iterable:
            symbol = normalize_symbol(key)
            if not symbol:
                continue
            if isinstance(value, str):
                opportunity_map[symbol] = value
            else:
                opportunity_map[symbol] = json.dumps(to_primitive(value), ensure_ascii=False)

        external_query_raw = content.get("external_query", "")
        external_query = ""
        if isinstance(external_query_raw, str):
            cleaned = external_query_raw.strip()
            if cleaned and cleaned.lower() not in {"none", "null", "{}"}:
                external_query = cleaned
        elif isinstance(external_query_raw, dict):
            query_value = external_query_raw.get("query")
            if isinstance(query_value, str) and query_value.strip():
                external_query = query_value.strip()

        notes: List[str] = []
        if invalid_watchlist_items:
            notes.append(f"模型返回了无效关注项，已自动规范化：{invalid_watchlist_items}")
        if not watchlist:
            return self._fallback(snapshot, max_watchlist_size, "模型没有返回有效的关注标的。")
        return MarketReaderOutput(
            market_state=str(content["market_state"]),
            regime_tags=[str(item) for item in content["regime_tags"]],
            watchlist=watchlist,
            opportunity_map=opportunity_map,
            summary=str(content["summary"]),
            needs_external_context=bool(content["needs_external_context"]) and bool(external_query),
            external_query=external_query,
            meta=AgentMeta(
                used_model=True,
                model_status=result.status,
                notes=notes,
            ),
        )
