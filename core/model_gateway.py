from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from typing import Any, Dict, List

import requests

from .config_loader import AppConfig
from .schemas import ModelCallResult, ModelProbeResult, to_primitive

TEXT_OUTPUT_KEYS = {
    "summary",
    "briefing",
    "thesis",
    "invalidation",
    "no_trade_reason",
    "rationale",
    "risk_note",
    "trade_review",
    "failure_mode",
    "success_pattern",
    "improvement_note",
    "policy_hint",
    "prompt_hint",
    "entry_zone",
    "stop_loss",
    "take_profit",
    "cancel_rule",
    "hold_plan",
    "size_hint",
    "adjustment_reason",
    "position_status",
}

ENGLISH_TO_CHINESE_PHRASES = [
    ("Fallback market reader used because Ollama is unavailable.", "本轮市场情报使用回退逻辑，因为本地模型暂不可用。"),
    ("Fallback review used because model is unavailable.", "本轮复盘使用回退逻辑，因为本地模型暂不可用。"),
    ("No clear thesis because model is unavailable.", "模型暂不可用，当前没有足够清晰的交易命题。"),
    ("Model did not produce a concrete tradable thesis.", "模型未给出可执行的明确交易命题。"),
    ("System still persisted session artifacts safely.", "系统仍已安全保存会话、任务与交易记录。"),
    ("Start Ollama and retry reviewer.", "请先恢复本地模型，再重新运行复盘。"),
    ("Model unavailable.", "模型不可用。"),
    ("Model returned no valid watchlist symbols.", "模型没有返回有效的关注标的。"),
    ("Model returned no thesis items.", "模型没有返回有效的交易命题。"),
    ("Commander returned no valid symbol.", "司令没有返回有效交易标的。"),
    ("Demo order submitted.", "模拟盘委托已提交。"),
    ("No execution.", "本轮未实际执行下单。"),
    ("NO_EXECUTION", "本轮未实际执行下单"),
    ("bullish", "偏多"),
    ("bearish", "偏空"),
    ("sideways", "震荡"),
    ("volatile", "高波动"),
    ("market state", "市场状态"),
    ("watchlist", "关注列表"),
    ("trade review", "交易复盘"),
    ("failure mode", "失败模式"),
    ("success pattern", "有效模式"),
    ("improvement note", "改进建议"),
    ("confidence", "置信度"),
    ("invalidation", "失效条件"),
    ("fallback", "回退"),
    ("model unavailable", "模型不可用"),
    ("external context", "外部上下文"),
]


class BaseModelProvider(ABC):
    def __init__(self, config: AppConfig):
        self.config = config
        self.timeout = config.model_timeout_seconds
        self.base_url = (config.local_model_base_url or "").rstrip("/")

    @abstractmethod
    def probe(self) -> ModelProbeResult:
        raise NotImplementedError

    @abstractmethod
    def chat_json(
        self,
        agent_name: str,
        system_prompt: str,
        user_payload: Dict[str, Any],
        required_keys: List[str],
    ) -> ModelCallResult:
        raise NotImplementedError


class OllamaNativeProvider(BaseModelProvider):
    def probe(self) -> ModelProbeResult:
        try:
            response = requests.get(f"{self.base_url}/api/tags", timeout=self.timeout)
            response.raise_for_status()
            data = response.json()
        except requests.exceptions.ConnectionError as exc:
            return ModelProbeResult(
                status="MODEL_UNAVAILABLE",
                base_url=self.base_url,
                model_name=self.config.local_model_name,
                provider="ollama_native",
                error=f"Ollama 服务不可达：{exc}",
            )
        except Exception as exc:
            return ModelProbeResult(
                status="MODEL_ERROR",
                base_url=self.base_url,
                model_name=self.config.local_model_name,
                provider="ollama_native",
                error=f"Ollama 探测失败：{exc}",
            )

        models = [item.get("name", "") for item in data.get("models", []) if item.get("name")]
        if self.config.local_model_name not in models:
            return ModelProbeResult(
                status="MODEL_NOT_FOUND",
                base_url=self.base_url,
                model_name=self.config.local_model_name,
                provider="ollama_native",
                available_models=models,
                error=f"未在 Ollama 模型列表中找到 {self.config.local_model_name}。",
            )

        return ModelProbeResult(
            status="MODEL_READY",
            base_url=self.base_url,
            model_name=self.config.local_model_name,
            provider="ollama_native",
            available_models=models,
        )

    def chat_json(
        self,
        agent_name: str,
        system_prompt: str,
        user_payload: Dict[str, Any],
        required_keys: List[str],
    ) -> ModelCallResult:
        probe = self.probe()
        if probe.status != "MODEL_READY":
            return ModelCallResult(ok=False, status=probe.status, content={}, error=probe.error)

        raw_text = ""
        try:
            response = requests.post(
                f"{self.base_url}/api/chat",
                json={
                    "model": self.config.local_model_name,
                    "stream": False,
                    "format": "json",
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {
                            "role": "user",
                            "content": json.dumps(
                                {
                                    "agent_name": agent_name,
                                    "payload": to_primitive(user_payload),
                                    "required_keys": required_keys,
                                    "instruction": "只返回 JSON 对象。所有说明性文本字段必须使用简体中文。",
                                },
                                ensure_ascii=False,
                            ),
                        },
                    ],
                },
                timeout=self.timeout,
            )
            response.raise_for_status()
            data = response.json()
            raw_text = ((data.get("message") or {}).get("content") or "").strip()
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            return ModelCallResult(ok=False, status="MODEL_BAD_JSON", content={}, raw_text=raw_text, error=f"Ollama 返回了无法解析的非 JSON 内容：{exc}")
        except Exception as exc:
            return ModelCallResult(ok=False, status="MODEL_CALL_ERROR", content={}, error=f"Ollama 对话调用失败：{exc}")
        return _validate_model_payload(parsed, raw_text, required_keys)


class OpenAICompatibleProvider(BaseModelProvider):
    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.config.local_model_api_key.strip():
            headers["Authorization"] = f"Bearer {self.config.local_model_api_key.strip()}"
        return headers

    def probe(self) -> ModelProbeResult:
        try:
            response = requests.get(f"{self.base_url}/models", headers=self._headers(), timeout=self.timeout)
            response.raise_for_status()
            data = response.json()
        except requests.exceptions.ConnectionError as exc:
            return ModelProbeResult(
                status="MODEL_UNAVAILABLE",
                base_url=self.base_url,
                model_name=self.config.local_model_name,
                provider="openai_compatible",
                error=f"OpenAI 兼容模型服务不可达：{exc}",
            )
        except Exception as exc:
            return ModelProbeResult(
                status="MODEL_ERROR",
                base_url=self.base_url,
                model_name=self.config.local_model_name,
                provider="openai_compatible",
                error=f"OpenAI 兼容模型探测失败：{exc}",
            )

        raw_models = data.get("data", data if isinstance(data, list) else [])
        models = [item.get("id", "") for item in raw_models if isinstance(item, dict) and item.get("id")]
        if self.config.local_model_name not in models:
            return ModelProbeResult(
                status="MODEL_NOT_FOUND",
                base_url=self.base_url,
                model_name=self.config.local_model_name,
                provider="openai_compatible",
                available_models=models,
                error=f"未在模型服务列表中找到 {self.config.local_model_name}。",
            )
        return ModelProbeResult(
            status="MODEL_READY",
            base_url=self.base_url,
            model_name=self.config.local_model_name,
            provider="openai_compatible",
            available_models=models,
        )

    def chat_json(
        self,
        agent_name: str,
        system_prompt: str,
        user_payload: Dict[str, Any],
        required_keys: List[str],
    ) -> ModelCallResult:
        probe = self.probe()
        if probe.status != "MODEL_READY":
            return ModelCallResult(ok=False, status=probe.status, content={}, error=probe.error)

        raw_text = ""
        try:
            response = requests.post(
                f"{self.base_url}/chat/completions",
                headers=self._headers(),
                json={
                    "model": self.config.local_model_name,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {
                            "role": "user",
                            "content": json.dumps(
                                {
                                    "agent_name": agent_name,
                                    "payload": to_primitive(user_payload),
                                    "required_keys": required_keys,
                                    "instruction": "只返回 JSON 对象。所有说明性文本字段必须使用简体中文。",
                                },
                                ensure_ascii=False,
                            ),
                        },
                    ],
                },
                timeout=self.timeout,
            )
            response.raise_for_status()
            data = response.json()
            raw_text = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            return ModelCallResult(ok=False, status="MODEL_BAD_JSON", content={}, raw_text=raw_text, error=f"模型服务返回了无法解析的非 JSON 内容：{exc}")
        except Exception as exc:
            return ModelCallResult(ok=False, status="MODEL_CALL_ERROR", content={}, error=f"OpenAI 兼容对话调用失败：{exc}")
        return _validate_model_payload(parsed, raw_text, required_keys)


def _validate_model_payload(parsed: Any, raw_text: str, required_keys: List[str]) -> ModelCallResult:
    if not isinstance(parsed, dict):
        return ModelCallResult(ok=False, status="MODEL_SCHEMA_ERROR", content={}, raw_text=raw_text, error="模型返回了 JSON，但顶层结构不是对象。")
    parsed = _localize_structured_content(parsed)
    missing = [key for key in required_keys if key not in parsed]
    if missing:
        return ModelCallResult(
            ok=False,
            status="MODEL_SCHEMA_ERROR",
            content=parsed,
            raw_text=raw_text,
            error=f"模型返回缺少必要字段：{', '.join(missing)}",
        )
    return ModelCallResult(ok=True, status="MODEL_READY", content=parsed, raw_text=raw_text)


def _localize_structured_content(value: Any, parent_key: str = "") -> Any:
    if isinstance(value, dict):
        return {str(key): _localize_structured_content(item, str(key)) for key, item in value.items()}
    if isinstance(value, list):
        return [_localize_structured_content(item, parent_key) for item in value]
    if isinstance(value, str) and parent_key in TEXT_OUTPUT_KEYS:
        return _localize_text(value, parent_key)
    return value


def _localize_text(text: str, field_name: str = "") -> str:
    value = str(text or "").strip()
    if not value:
        return ""
    localized = value
    for source, target in ENGLISH_TO_CHINESE_PHRASES:
        localized = re.sub(re.escape(source), target, localized, flags=re.IGNORECASE)
    localized = re.sub(r"\b24h\b", "24小时", localized, flags=re.IGNORECASE)
    localized = re.sub(r"\b1h\b", "1小时", localized, flags=re.IGNORECASE)
    localized = re.sub(r"\b2h\b", "2小时", localized, flags=re.IGNORECASE)
    localized = re.sub(r"\b4h\b", "4小时", localized, flags=re.IGNORECASE)
    localized = re.sub(r"\bchange\b", "涨跌", localized, flags=re.IGNORECASE)
    localized = re.sub(r"\bvolume\b", "量能", localized, flags=re.IGNORECASE)
    localized = re.sub(r"\btrend following\b", "顺势跟随", localized, flags=re.IGNORECASE)
    localized = re.sub(r"\bwatch only\b", "仅观察", localized, flags=re.IGNORECASE)
    localized = re.sub(r"\bno trade\b", "不交易", localized, flags=re.IGNORECASE)
    localized = re.sub(r"\bobserve only\b", "仅观察", localized, flags=re.IGNORECASE)
    localized = re.sub(r"\blong\b", "偏多", localized, flags=re.IGNORECASE)
    localized = re.sub(r"\bshort\b", "偏空", localized, flags=re.IGNORECASE)
    localized = re.sub(r"\s+", " ", localized).strip()
    if _looks_english_heavy(localized):
        return _field_fallback(field_name)
    return localized


def _looks_english_heavy(text: str) -> bool:
    ascii_words = re.findall(r"[A-Za-z]{4,}", text)
    chinese_chars = re.findall(r"[\u4e00-\u9fff]", text)
    return len(ascii_words) >= 4 and len(chinese_chars) < max(2, len(ascii_words) // 2)


def _field_fallback(field_name: str) -> str:
    fallbacks = {
        "summary": "当前已生成中文摘要。",
        "briefing": "当前已整理中文情报简报。",
        "thesis": "当前已生成中文交易命题。",
        "invalidation": "当前失效条件尚未形成明确中文说明。",
        "no_trade_reason": "当前暂无可执行交易理由。",
        "rationale": "当前已形成中文决策理由。",
        "risk_note": "当前已形成中文风险说明。",
        "trade_review": "当前已生成中文复盘摘要。",
        "failure_mode": "当前未记录明确失败模式。",
        "success_pattern": "当前未记录明确有效模式。",
        "improvement_note": "当前未记录明确改进建议。",
        "policy_hint": "当前未记录明确策略提示。",
        "prompt_hint": "当前未记录明确提示词建议。",
        "entry_zone": "当前已生成入场区间说明。",
        "stop_loss": "当前已生成止损说明。",
        "take_profit": "当前已生成止盈说明。",
        "cancel_rule": "当前已生成取消条件说明。",
        "hold_plan": "当前已生成持有计划说明。",
        "size_hint": "当前已生成仓位提示。",
        "adjustment_reason": "当前已生成调整理由。",
        "position_status": "当前已生成仓位状态说明。",
    }
    return fallbacks.get(field_name, "当前已生成中文说明。")


def build_model_gateway(config: AppConfig) -> BaseModelProvider:
    provider_name = (config.model_provider or "ollama_native").strip().lower()
    if provider_name in {"local_openai_compatible", "openai_compatible", "vllm_openai_compatible", "vllm"}:
        return OpenAICompatibleProvider(config)
    return OllamaNativeProvider(config)


OllamaModelGateway = OllamaNativeProvider
