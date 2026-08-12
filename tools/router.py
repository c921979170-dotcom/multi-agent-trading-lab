from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Dict

from .openclaw_client import OpenClawCallResult, OpenClawClient


@dataclass
class RoutedToolResult:
    used_skill: bool
    status: str
    content: Dict[str, str]
    error: str = ""
    skill_name: str = ""
    attempted_skills: list[str] | None = None
    failed_skills: list[str] | None = None


class ToolRouter:
    def __init__(self, openclaw_client: OpenClawClient):
        self.openclaw_client = openclaw_client

    def maybe_fetch_external_context(self, query: str) -> RoutedToolResult:
        if not query.strip():
            return RoutedToolResult(False, "SKILL_UNUSED", {}, attempted_skills=[], failed_skills=[])

        candidates = [
            ("summarize", {"query": query, "goal": "Summarize the most relevant external information for trading context."}),
            ("news-summary", {"query": query, "goal": "Return a concise news briefing for trading context."}),
            ("crypto-news", {"query": query, "goal": "Return crypto-specific headline context for trading."}),
        ]
        errors: list[str] = []
        attempted: list[str] = []
        failed: list[str] = []
        for skill_name, payload in candidates:
            attempted.append(skill_name)
            result: OpenClawCallResult = self.openclaw_client.call_skill(skill_name, payload)
            if not result.ok:
                errors.append(f"{skill_name}: {result.error}")
                failed.append(skill_name)
                continue
            content = self._normalize_content(result.content)
            if content.get("error"):
                errors.append(f"{skill_name}: {content['error']}")
                failed.append(skill_name)
                continue
            return RoutedToolResult(
                True,
                result.status,
                content,
                skill_name=skill_name,
                attempted_skills=attempted,
                failed_skills=failed,
            )
        return RoutedToolResult(
            False,
            "OPENCLAW_ERROR",
            {},
            error=" | ".join(errors),
            attempted_skills=attempted,
            failed_skills=failed,
        )

    def _normalize_content(self, content: Dict[str, object]) -> Dict[str, str]:
        if "summary" in content and isinstance(content["summary"], str):
            return {"summary": str(content["summary"])}
        result = content.get("result")
        if isinstance(result, dict):
            payloads = result.get("payloads", [])
            if isinstance(payloads, list) and payloads:
                text = payloads[0].get("text") if isinstance(payloads[0], dict) else ""
                if isinstance(text, str) and text.strip():
                    try:
                        parsed = json.loads(text)
                    except Exception:
                        return {"summary": text.strip()}
                    return {str(k): str(v) for k, v in parsed.items()}
        return {str(k): str(v) for k, v in content.items()}
