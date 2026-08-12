from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable
from uuid import uuid4

from .schemas import AgentTaskRecord
from .schemas import utc_now


AGENT_FREQUENCY_TIERS: Dict[str, str] = {
    "commander": "high",
    "market_intelligence": "high",
    "trade_thesis": "high",
    "execution_risk": "medium",
    "review_evolution": "low",
}

LEGACY_AGENT_ALIASES: Dict[str, str] = {
    "market_reader": "market_intelligence",
    "thesis_builder": "trade_thesis",
    "execution_planner": "execution_risk",
    "position_manager": "execution_risk",
    "reviewer": "review_evolution",
    "evolver": "review_evolution",
    "boss": "commander",
}


@dataclass
class AgentDefinition:
    agent_name: str
    display_name: str
    responsibility: str
    task_type: str
    frequency_tier: str
    bound_skills: list[str]


def canonical_agent_name(name: str) -> str:
    raw = str(name or "").strip()
    return LEGACY_AGENT_ALIASES.get(raw, raw)


def _now_iso() -> str:
    return utc_now().isoformat()


def summarize_text(value: Any, max_chars: int = 240) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        text = value.strip()
    elif isinstance(value, dict):
        text = "; ".join(f"{key}={value[key]}" for key in list(value)[:8])
    elif isinstance(value, Iterable) and not isinstance(value, (bytes, bytearray)):
        parts = [summarize_text(item, max_chars=64) for item in list(value)[:6]]
        text = " | ".join(part for part in parts if part)
    else:
        text = str(value)
    return text if len(text) <= max_chars else text[: max_chars - 3] + "..."


class SessionTaskTracker:
    def __init__(self, session_id: str, agent_definitions: list[AgentDefinition]):
        self.session_id = session_id
        self._records: Dict[str, AgentTaskRecord] = {}
        for definition in agent_definitions:
            agent_name = canonical_agent_name(definition.agent_name)
            self._records[agent_name] = AgentTaskRecord(
                task_id=f"{session_id}-{agent_name}-{uuid4().hex[:8]}",
                agent_name=agent_name,
                display_name=definition.display_name,
                responsibility=definition.responsibility,
                task_type=definition.task_type,
                session_id=session_id,
                status="queued",
                frequency_tier=definition.frequency_tier,
                bound_skills=list(definition.bound_skills),
            )

    def start(self, agent_name: str, input_summary: str) -> None:
        record = self._records[canonical_agent_name(agent_name)]
        record.status = "running"
        record.input_summary = summarize_text(input_summary)
        record.started_at = _now_iso()
        record.error_message = ""

    def complete(
        self,
        agent_name: str,
        output_summary: str,
        *,
        used_model: bool = False,
        used_skill: bool = False,
    ) -> None:
        record = self._records[canonical_agent_name(agent_name)]
        if not record.started_at:
            record.started_at = _now_iso()
        record.finished_at = _now_iso()
        record.status = "completed"
        record.output_summary = summarize_text(output_summary)
        record.used_model = used_model
        record.used_skill = used_skill

    def skip(self, agent_name: str, reason: str, *, input_summary: str = "") -> None:
        record = self._records[canonical_agent_name(agent_name)]
        if input_summary:
            record.input_summary = summarize_text(input_summary)
        record.status = "skipped"
        record.finished_at = _now_iso()
        record.output_summary = summarize_text(reason)
        record.error_message = ""

    def fail(self, agent_name: str, error_message: str, *, input_summary: str = "") -> None:
        record = self._records[canonical_agent_name(agent_name)]
        if input_summary and not record.input_summary:
            record.input_summary = summarize_text(input_summary)
        if not record.started_at:
            record.started_at = _now_iso()
        record.finished_at = _now_iso()
        record.status = "failed"
        record.error_message = summarize_text(error_message)

    def all_records(self) -> list[AgentTaskRecord]:
        return list(self._records.values())
