from __future__ import annotations

from pathlib import Path
from typing import Any, Dict
from uuid import uuid4

from core.config_loader import load_config
from core.market_reader.agent import MarketReaderAgent
from core.model_gateway import build_model_gateway
from core.schemas import MarketSnapshot, SymbolSnapshot, utc_now


PROJECT_ROOT = Path(__file__).resolve().parent
SUPPORTED_SYMBOLS = ("BTC", "ETH", "SOL", "AAVE")


def _base_snapshot(case_text: str) -> MarketSnapshot:
    snapshot = MarketSnapshot(
        session_id=f"promptfoo-{uuid4().hex[:10]}",
        created_at=utc_now().isoformat(),
        symbols=list(SUPPORTED_SYMBOLS),
        timeframes=["15m", "1h", "4h"],
        source="promptfoo_bridge",
        warnings=[],
    )
    for symbol, price in {
        "BTC": 68000.0,
        "ETH": 3500.0,
        "SOL": 180.0,
        "AAVE": 110.0,
    }.items():
        snapshot.snapshots[symbol] = SymbolSnapshot(
            symbol=symbol,
            instrument_id=f"{symbol}-USDT-SWAP",
            last_price=price,
            open_24h=price,
            change_24h_pct=0.0,
            volume_24h=1000.0,
            timeframe_bias={"15m": "flat", "1h": "flat", "4h": "flat"},
            timeframe_closes={
                "15m": [price, price, price],
                "1h": [price, price, price],
                "4h": [price, price, price],
            },
            notes=[f"案例文本：{case_text.strip()}"],
        )
    return snapshot


def _apply_case_rules(snapshot: MarketSnapshot, case_text: str) -> MarketSnapshot:
    text = (case_text or "").strip().lower()

    def update_symbol(symbol: str, change: float, volume: float, bias: str, note: str) -> None:
        item = snapshot.snapshots[symbol]
        item.change_24h_pct = change
        item.open_24h = item.last_price / (1 + change / 100) if change != -100 else item.last_price
        item.volume_24h = volume
        item.timeframe_bias = {"15m": bias, "1h": bias, "4h": bias}
        if bias == "up":
            item.timeframe_closes = {
                "15m": [item.last_price * 0.97, item.last_price * 0.99, item.last_price],
                "1h": [item.last_price * 0.94, item.last_price * 0.97, item.last_price],
                "4h": [item.last_price * 0.90, item.last_price * 0.95, item.last_price],
            }
        elif bias == "down":
            item.timeframe_closes = {
                "15m": [item.last_price * 1.03, item.last_price * 1.01, item.last_price],
                "1h": [item.last_price * 1.06, item.last_price * 1.03, item.last_price],
                "4h": [item.last_price * 1.10, item.last_price * 1.05, item.last_price],
            }
        else:
            item.timeframe_closes = {
                "15m": [item.last_price * 1.002, item.last_price * 0.998, item.last_price],
                "1h": [item.last_price * 1.003, item.last_price * 0.997, item.last_price],
                "4h": [item.last_price * 1.004, item.last_price * 0.996, item.last_price],
            }
        item.notes.append(note)

    if "暴涨" in case_text and "btc" in text:
        update_symbol("BTC", 8.6, 9800.0, "up", "BTC 强势放量上行")
        update_symbol("ETH", 3.2, 4200.0, "up", "ETH 跟随但强度次于 BTC")
    elif "横盘" in case_text and "eth" in text:
        update_symbol("ETH", 0.4, 620.0, "flat", "ETH 横盘缩量，等待方向选择")
        update_symbol("BTC", 1.1, 1800.0, "flat", "BTC 稳定震荡")
    elif "山寨" in case_text or "alt" in text:
        update_symbol("SOL", 11.8, 7600.0, "up", "SOL 出现异常拉升")
        update_symbol("AAVE", 9.4, 6100.0, "up", "AAVE 跟随资金脉冲")
        update_symbol("BTC", 1.6, 2400.0, "flat", "BTC 仅提供情绪锚点")
    elif "跳水" in case_text or "恐慌" in case_text:
        update_symbol("BTC", -6.8, 8400.0, "down", "BTC 急跌并放量")
        update_symbol("ETH", -8.2, 7200.0, "down", "ETH 跌幅扩大")
        update_symbol("SOL", -11.5, 6800.0, "down", "SOL 风险释放更快")
        snapshot.warnings.append("市场进入风险释放区，避免把分析结果误当执行信号。")
    elif "利好" in case_text or "冲高" in case_text:
        update_symbol("BTC", 4.9, 7000.0, "up", "BTC 受消息刺激冲高")
        update_symbol("ETH", 3.8, 5000.0, "up", "ETH 跟随性反弹")
        update_symbol("SOL", 5.6, 5400.0, "up", "SOL 弹性更强但波动更高")
        snapshot.warnings.append("消息驱动行情可能回撤，重点观察持续性。")
    else:
        update_symbol("BTC", 1.2, 2200.0, "flat", "默认案例：BTC 轻微偏强")
        update_symbol("ETH", 0.8, 1600.0, "flat", "默认案例：ETH 轻微跟随")
        snapshot.warnings.append("案例未命中特定模板，已按通用市场观察场景处理。")

    return snapshot


def _run_market_reader(project_root: Path, case_text: str) -> Dict[str, Any]:
    config = load_config(project_root)
    gateway = build_model_gateway(config)
    snapshot = _apply_case_rules(_base_snapshot(case_text), case_text)
    result = MarketReaderAgent(gateway).analyze(snapshot, config.max_watchlist_size)
    return {
        "market_state": result.market_state,
        "watchlist": result.watchlist,
        "summary": result.summary,
        "model_status": result.meta.model_status,
        "regime_tags": result.regime_tags,
        "opportunity_map": result.opportunity_map,
        "needs_external_context": result.needs_external_context,
        "external_query": result.external_query,
        "notes": list(result.meta.notes),
    }


def evaluate_market_case(case_text: str) -> Dict[str, Any]:
    try:
        return _run_market_reader(PROJECT_ROOT, case_text)
    except Exception as exc:
        return {
            "market_state": "error",
            "watchlist": [],
            "summary": f"市场阅读桥接失败：{exc}",
            "model_status": "error",
            "regime_tags": ["bridge_error"],
            "opportunity_map": {},
            "needs_external_context": False,
            "external_query": "",
            "notes": [str(exc)],
        }
