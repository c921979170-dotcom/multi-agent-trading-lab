from __future__ import annotations

from typing import List
from uuid import uuid4

from core.schemas import MarketSnapshot, SymbolSnapshot, utc_now

from .okx_demo_client import OKXDemoClient


TIMEFRAME_TO_OKX_BAR = {"15m": "15m", "1h": "1H", "4h": "4H"}


class MarketDataService:
    def __init__(self, client: OKXDemoClient):
        self.client = client

    @staticmethod
    def instrument_id(symbol: str, inst_type: str = "SWAP") -> str:
        if inst_type.upper() == "SPOT":
            return f"{symbol}-USDT"
        return f"{symbol}-USDT-SWAP"

    def build_snapshot(self, symbols: List[str], timeframes: List[str], inst_type: str | None = None) -> MarketSnapshot:
        selected_inst_type = (inst_type or self.client.preferred_inst_type()).upper()
        snapshot = MarketSnapshot(
            session_id=f"session-{uuid4().hex[:10]}",
            created_at=utc_now().isoformat(),
            symbols=symbols,
            timeframes=timeframes,
        )
        for symbol in symbols:
            inst_id = self.instrument_id(symbol, selected_inst_type)
            ticker = self.client.get_public_ticker(inst_id)
            if not ticker.get("ok"):
                snapshot.warnings.append(f"{symbol} ticker failed: {ticker.get('message', 'unknown')}")
                snapshot.snapshots[symbol] = SymbolSnapshot(symbol=symbol, instrument_id=inst_id, notes=[ticker.get("message", "ticker error")])
                continue

            row = (ticker.get("data") or [{}])[0]
            last_price = float(row.get("last", 0) or 0)
            open_24h = float(row.get("open24h", 0) or 0)
            change_24h_pct = ((last_price - open_24h) / open_24h) * 100.0 if open_24h else 0.0

            item = SymbolSnapshot(
                symbol=symbol,
                instrument_id=inst_id,
                last_price=last_price,
                open_24h=open_24h,
                change_24h_pct=change_24h_pct,
                volume_24h=float(row.get("vol24h", 0) or 0),
            )
            for timeframe in timeframes:
                candles = self.client.get_public_candles(inst_id, TIMEFRAME_TO_OKX_BAR.get(timeframe, timeframe), 8)
                if not candles.get("ok"):
                    item.notes.append(f"{timeframe} candles failed")
                    continue
                candle_rows = candles.get("data") or []
                closes = [float(entry[4]) for entry in candle_rows if len(entry) > 4]
                item.timeframe_closes[timeframe] = closes
                if len(closes) >= 2:
                    item.timeframe_bias[timeframe] = "up" if closes[0] >= closes[-1] else "down"
                else:
                    item.timeframe_bias[timeframe] = "flat"
            snapshot.snapshots[symbol] = item
        return snapshot
