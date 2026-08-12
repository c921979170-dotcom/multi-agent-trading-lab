from __future__ import annotations

import base64
import hashlib
import hmac
import json
from decimal import Decimal, ROUND_DOWN
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from urllib.parse import urlencode

import requests

from core.config_loader import AppConfig
from core.schemas import OKXDiagnostic


class OKXDemoClient:
    def __init__(self, config: AppConfig, timeout: int = 12):
        self.config = config
        self.timeout = timeout
        self.base_url = "https://www.okx.com"
        self.session = requests.Session()
        self._account_config_cache: Optional[Dict[str, Any]] = None

    @property
    def readonly_reason(self) -> str:
        if self.config.okx_private_ready:
            return ""
        return "OKX Demo credentials are missing; private trading is disabled."

    def _timestamp(self) -> str:
        return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    def _build_request_path(self, path: str, params: Optional[Dict[str, Any]] = None) -> str:
        if not params:
            return path
        return f"{path}?{urlencode(params)}"

    def _sign(self, timestamp: str, method: str, request_path: str, body: str) -> str:
        prehash = f"{timestamp}{method.upper()}{request_path}{body}"
        digest = hmac.new(
            self.config.okx_demo_api_secret.encode("utf-8"),
            prehash.encode("utf-8"),
            hashlib.sha256,
        ).digest()
        return base64.b64encode(digest).decode("utf-8")

    def _headers(self, timestamp: str, request_path: str, method: str, body: str, private: bool) -> Dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "x-simulated-trading": str(self.config.okx_demo_flag or "1"),
        }
        if private:
            headers.update(
                {
                    "OK-ACCESS-KEY": self.config.okx_demo_api_key,
                    "OK-ACCESS-SIGN": self._sign(timestamp, method, request_path, body),
                    "OK-ACCESS-TIMESTAMP": timestamp,
                    "OK-ACCESS-PASSPHRASE": self.config.okx_demo_passphrase,
                }
            )
        return headers

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        payload: Optional[Dict[str, Any]] = None,
        private: bool = False,
    ) -> Dict[str, Any]:
        if private and not self.config.okx_private_ready:
            return {
                "ok": False,
                "status_code": 0,
                "message": self.readonly_reason,
                "data": [],
                "root_cause": "MISSING_CREDENTIALS",
            }

        request_path = self._build_request_path(path, params)
        body = json.dumps(payload, separators=(",", ":")) if payload else ""
        timestamp = self._timestamp()
        headers = self._headers(timestamp, request_path, method, body, private)

        try:
            response = self.session.request(
                method=method.upper(),
                url=f"{self.base_url}{request_path}",
                headers=headers,
                data=body if body else None,
                timeout=self.timeout,
            )
            content_type = response.headers.get("Content-Type", "")
            parsed = response.json() if "json" in content_type else {"raw_text": response.text}
        except Exception as exc:
            return {
                "ok": False,
                "status_code": 0,
                "message": f"Request failed before receiving a valid OKX response: {exc}",
                "data": [],
                "root_cause": "NETWORK_ERROR",
            }

        data_rows = parsed.get("data", []) if isinstance(parsed, dict) else []
        order_failures = [
            row for row in data_rows
            if isinstance(row, dict) and str(row.get("sCode", "0")) not in {"", "0"}
        ]
        result = {
            "ok": response.status_code == 200 and parsed.get("code", "0") == "0" and not order_failures,
            "status_code": response.status_code,
            "message": (
                "; ".join(f"{row.get('sCode')}:{row.get('sMsg')}" for row in order_failures)
                or parsed.get("msg")
                or parsed.get("message")
                or response.reason
            ),
            "data": data_rows,
            "code": parsed.get("code", ""),
            "request_path": request_path,
            "request_body": body,
            "headers_used": {
                "x-simulated-trading": headers.get("x-simulated-trading", ""),
                "private": private,
                "has_key": bool(headers.get("OK-ACCESS-KEY")),
                "has_passphrase": bool(headers.get("OK-ACCESS-PASSPHRASE")),
                "timestamp": headers.get("OK-ACCESS-TIMESTAMP", ""),
            },
            "raw": parsed,
        }

        if result["ok"]:
            result["root_cause"] = ""
            return result

        if order_failures:
            first_failure = order_failures[0]
            result["root_cause"] = f"ORDER_REJECTED_{first_failure.get('sCode', 'UNKNOWN')}"
            return result

        if response.status_code == 401:
            raw_message = str(parsed.get("msg", "") or "")
            raw_code = str(parsed.get("code", "") or "")
            if headers["x-simulated-trading"] != "1":
                result["root_cause"] = "DEMO_FLAG_NOT_SET"
                result["message"] = "Unauthorized and simulated trading header is not set to 1."
            elif raw_code == "50101" or "environment" in raw_message.lower():
                result["root_cause"] = "API_KEY_ENV_MISMATCH"
                result["message"] = "API key does not match the target environment. Verify that the key was created for Demo trading."
            elif not self.config.okx_demo_passphrase:
                result["root_cause"] = "PASSPHRASE_MISSING"
                result["message"] = "Unauthorized because passphrase is empty."
            else:
                result["root_cause"] = "INVALID_API_CREDENTIALS_OR_SIGNATURE"
                result["message"] = (
                    "Unauthorized. Check API key, secret, passphrase, Demo flag, "
                    "or request-signature construction."
                )
        elif response.status_code == 429:
            result["root_cause"] = "RATE_LIMIT"
        elif response.status_code >= 500:
            result["root_cause"] = "OKX_SERVER_ERROR"
        else:
            result["root_cause"] = f"HTTP_{response.status_code}"
        return result

    def diagnose(self) -> OKXDiagnostic:
        public_probe = self.request("GET", "/api/v5/market/ticker", params={"instId": "BTC-USDT-SWAP"}, private=False)
        if not self.config.okx_private_ready:
            return OKXDiagnostic(
                status="OKX_READONLY",
                public_ok=public_probe.get("ok", False),
                private_ok=False,
                root_cause="MISSING_CREDENTIALS",
                details={"public_probe": public_probe},
            )

        private_probe = self.request("GET", "/api/v5/account/balance", private=True)
        status = "OKX_READY" if private_probe.get("ok") else "OKX_ERROR"
        return OKXDiagnostic(
            status=status,
            public_ok=public_probe.get("ok", False),
            private_ok=private_probe.get("ok", False),
            root_cause=private_probe.get("root_cause", ""),
            details={"public_probe": public_probe, "private_probe": private_probe},
        )

    def get_public_ticker(self, inst_id: str) -> Dict[str, Any]:
        return self.request("GET", "/api/v5/market/ticker", params={"instId": inst_id}, private=False)

    def get_public_candles(self, inst_id: str, bar: str, limit: int = 20) -> Dict[str, Any]:
        return self.request(
            "GET",
            "/api/v5/market/candles",
            params={"instId": inst_id, "bar": bar, "limit": limit},
            private=False,
        )

    def get_account_balance(self) -> Dict[str, Any]:
        return self.request("GET", "/api/v5/account/balance", private=True)

    def get_account_config(self, force_refresh: bool = False) -> Dict[str, Any]:
        if self._account_config_cache is not None and not force_refresh:
            return self._account_config_cache
        response = self.request("GET", "/api/v5/account/config", private=True)
        self._account_config_cache = response
        return response

    def preferred_inst_type(self) -> str:
        if not self.config.okx_private_ready:
            return "SWAP"
        config_response = self.get_account_config()
        rows = config_response.get("data") or [{}]
        account_row = rows[0] if rows else {}
        acct_lv = str(account_row.get("acctLv", ""))
        if acct_lv == "1":
            return "SPOT"
        return "SWAP"

    def requires_pos_side(self) -> bool:
        if not self.config.okx_private_ready:
            return False
        config_response = self.get_account_config()
        rows = config_response.get("data") or [{}]
        account_row = rows[0] if rows else {}
        return str(account_row.get("posMode", "")).strip().lower() == "long_short_mode"

    @staticmethod
    def quantize_size(size: str, step: str) -> str:
        size_dec = Decimal(size)
        step_dec = Decimal(step)
        if step_dec <= 0:
            return str(size_dec)
        quantized = size_dec.quantize(step_dec, rounding=ROUND_DOWN)
        return format(quantized, "f")

    def get_positions(self) -> Dict[str, Any]:
        return self.request("GET", "/api/v5/account/positions", private=True)

    def get_instruments(self, inst_type: str, inst_id: str) -> Dict[str, Any]:
        return self.request(
            "GET",
            "/api/v5/public/instruments",
            params={"instType": inst_type.upper(), "instId": inst_id},
            private=False,
        )

    def place_order(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self.request("POST", "/api/v5/trade/order", payload=payload, private=True)

    def cancel_order(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self.request("POST", "/api/v5/trade/cancel-order", payload=payload, private=True)

    def get_order(self, inst_id: str, ord_id: str) -> Dict[str, Any]:
        return self.request(
            "GET",
            "/api/v5/trade/order",
            params={"instId": inst_id, "ordId": ord_id},
            private=True,
        )

    def set_take_profit_stop_loss(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "ok": False,
            "status_code": 0,
            "message": "TP/SL attachment is not implemented yet.",
            "data": [payload],
            "root_cause": "NOT_IMPLEMENTED",
        }
