from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .task_system import canonical_agent_name


class SessionLogQuery:
    def __init__(self, project_root: Path):
        self.project_root = project_root
        self.journal_dir = project_root / "memory" / "journal"
        self.review_dir = project_root / "memory" / "reviews"
        self.experiment_dir = project_root / "memory" / "experiments"

    def latest_session(self) -> dict[str, Any]:
        sessions = self._read_jsonl(self.journal_dir / "sessions.jsonl")
        latest = sessions[-1] if sessions else {}
        if "market_intelligence_output" not in latest and "market_reader_output" in latest:
            latest["market_intelligence_output"] = latest.get("market_reader_output", {})
        if "position_assessment" not in latest and "position_actions" in latest:
            latest["position_assessment"] = {"actions": latest.get("position_actions", [])}
        return latest

    def latest_session_tasks(self) -> list[dict[str, Any]]:
        latest = self.latest_session()
        session_id = str(latest.get("session_id", "")).strip()
        if not session_id:
            return []
        tasks = [
            item
            for item in self._read_jsonl(self.journal_dir / "agent_tasks.jsonl")
            if str(item.get("session_id", "")) == session_id
        ]
        tasks.sort(key=lambda item: (str(item.get("finished_at", "")), str(item.get("agent_name", ""))))
        return self._merge_tasks(tasks)

    def latest_task_for_agent(self, agent_name: str) -> dict[str, Any]:
        target = canonical_agent_name(agent_name)
        tasks = [item for item in self.latest_session_tasks() if canonical_agent_name(item.get("agent_name", "")) == target]
        return tasks[-1] if tasks else {}

    def latest_task_rollup(self) -> list[dict[str, Any]]:
        return [
            {
                "agent_name": canonical_agent_name(item.get("agent_name", "")),
                "display_name": str(item.get("display_name", "") or item.get("agent_name", "")),
                "status": str(item.get("status", "")),
                "output_summary": str(item.get("output_summary", "")),
                "task_type": str(item.get("task_type", "")),
            }
            for item in self.latest_session_tasks()
        ]

    def busiest_agents(self, limit: int = 2) -> list[dict[str, Any]]:
        scores: dict[str, dict[str, Any]] = {}
        for item in self._merge_tasks(self._read_jsonl(self.journal_dir / "agent_tasks.jsonl")[-80:]):
            agent_name = canonical_agent_name(item.get("agent_name", ""))
            if not agent_name:
                continue
            record = scores.setdefault(
                agent_name,
                {
                    "agent_name": agent_name,
                    "display_name": item.get("display_name") or agent_name,
                    "score": 0,
                    "completed": 0,
                    "used_model": 0,
                    "used_skill": 0,
                },
            )
            status = str(item.get("status", ""))
            if status == "completed":
                record["score"] += 2
                record["completed"] += 1
            elif status == "running":
                record["score"] += 1
            if item.get("used_model"):
                record["score"] += 1
                record["used_model"] += 1
            if item.get("used_skill"):
                record["score"] += 1
                record["used_skill"] += 1
        ranked = sorted(scores.values(), key=lambda item: (-int(item["score"]), str(item["agent_name"])))
        return ranked[:limit]

    def latest_review_note(self) -> dict[str, Any]:
        reviews = self._read_jsonl(self.review_dir / "reviews.jsonl")
        if not reviews:
            return {}
        latest = reviews[-1]
        return {
            "trade_review": str(latest.get("trade_review", "")),
            "failure_mode": str(latest.get("failure_mode", "")),
            "success_pattern": str(latest.get("success_pattern", "")),
            "improvement_note": str(latest.get("improvement_note", "")),
            "behavior_score": latest.get("behavior_score", ""),
            "policy_hint": str(latest.get("policy_hint", "")),
            "prompt_hint": str(latest.get("prompt_hint", "")),
            "constraints": list(latest.get("constraints", []) or []),
        }

    def latest_reviewer_note(self) -> dict[str, Any]:
        return self.latest_review_note()

    def latest_evolution_note(self) -> dict[str, Any]:
        evolutions = self._read_jsonl(self.experiment_dir / "evolution.jsonl")
        if not evolutions:
            return {}
        latest = evolutions[-1]
        return {
            "next_iteration_focus": str(latest.get("next_iteration_focus", "")),
            "experiment_proposals": list(latest.get("experiment_proposals", []) or []),
            "policy_tuning_notes": list(latest.get("policy_tuning_notes", []) or []),
            "policy_hint": str(latest.get("policy_hint", "")),
            "prompt_hint": str(latest.get("prompt_hint", "")),
            "constraints": list(latest.get("constraints", []) or []),
        }

    def latest_evolver_note(self) -> dict[str, Any]:
        return self.latest_evolution_note()

    def latest_market_intelligence_note(self) -> dict[str, Any]:
        latest = self.latest_session()
        market = dict(latest.get("market_intelligence_output", {}) or latest.get("market_reader_output", {}) or {})
        return {
            "market_state": str(market.get("market_state", "")),
            "watchlist": list(market.get("watchlist", []) or []),
            "summary": str(market.get("summary", "")),
            "briefing": str(market.get("briefing", "")),
        }

    def latest_market_reader_note(self) -> dict[str, Any]:
        return self.latest_market_intelligence_note()

    def has_recent_data(self) -> bool:
        return bool(
            self.latest_session()
            or self._read_jsonl(self.journal_dir / "agent_tasks.jsonl")
            or self._read_jsonl(self.review_dir / "reviews.jsonl")
            or self._read_jsonl(self.experiment_dir / "evolution.jsonl")
        )

    def _merge_tasks(self, tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        merged: dict[str, dict[str, Any]] = {}
        status_priority = {"failed": 4, "running": 3, "completed": 2, "skipped": 1, "queued": 0}
        for item in tasks:
            record = dict(item)
            canonical = canonical_agent_name(record.get("agent_name", ""))
            record["agent_name"] = canonical
            current = merged.get(canonical)
            if not current:
                merged[canonical] = record
                continue
            current["output_summary"] = " | ".join(part for part in [current.get("output_summary", ""), record.get("output_summary", "")] if part)
            current["input_summary"] = " | ".join(part for part in [current.get("input_summary", ""), record.get("input_summary", "")] if part)
            current["used_model"] = bool(current.get("used_model")) or bool(record.get("used_model"))
            current["used_skill"] = bool(current.get("used_skill")) or bool(record.get("used_skill"))
            if status_priority.get(str(record.get("status", "")), 0) > status_priority.get(str(current.get("status", "")), 0):
                current["status"] = record.get("status", current.get("status", "queued"))
        return list(merged.values())

    def _read_jsonl(self, path: Path) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        records: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            text = line.strip()
            if not text:
                continue
            try:
                payload = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                records.append(payload)
        return records
