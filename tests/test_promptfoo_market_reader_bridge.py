from __future__ import annotations

from pathlib import Path

from core.schemas import AgentMeta, MarketIntelligenceOutput


def test_evaluate_market_case_returns_required_fields(monkeypatch):
    import promptfoo_market_reader_bridge as bridge

    def fake_analyze(self, snapshot, max_watchlist_size):
        return MarketIntelligenceOutput(
            market_state="bullish",
            regime_tags=["trend_up"],
            watchlist=["BTC", "ETH"],
            opportunity_map={"BTC": "偏多", "ETH": "观察放量"},
            summary="市场情绪偏强，重点观察 BTC 与 ETH。",
            needs_external_context=False,
            external_query="",
            meta=AgentMeta(used_model=True, model_status="MODEL_READY", notes=[]),
        )

    monkeypatch.setattr(bridge.MarketReaderAgent, "analyze", fake_analyze)

    result = bridge.evaluate_market_case("BTC 暴涨且量能放大，ETH 跟涨。")

    assert result["market_state"] == "bullish"
    assert result["watchlist"] == ["BTC", "ETH"]
    assert result["summary"]
    assert result["model_status"] == "MODEL_READY"


def test_evaluate_market_case_handles_exceptions(monkeypatch):
    import promptfoo_market_reader_bridge as bridge

    def raise_error(project_root: Path, case_text: str):
        raise RuntimeError("bridge exploded")

    monkeypatch.setattr(bridge, "_run_market_reader", raise_error)

    result = bridge.evaluate_market_case("大盘跳水且恐慌加剧。")

    assert result["market_state"] == "error"
    assert result["watchlist"] == []
    assert "bridge exploded" in result["summary"]
    assert result["model_status"] == "error"
