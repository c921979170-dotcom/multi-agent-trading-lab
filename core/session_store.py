from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .logging_utils import append_jsonl, write_json
from .schemas import ActiveConstraints, AgentSkillRecord, AgentTaskRecord, EvolutionRecord, ReviewRecord, SessionArtifacts, to_primitive
from .task_system import canonical_agent_name


class SessionStore:
    def __init__(self, project_root: Path, db_path: Path):
        self.project_root = project_root
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    action TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    rationale TEXT NOT NULL,
                    execution_result TEXT,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS reviews (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    trade_review TEXT NOT NULL,
                    failure_mode TEXT NOT NULL,
                    success_pattern TEXT NOT NULL,
                    behavior_score INTEGER NOT NULL,
                    improvement_note TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS evolutions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    next_iteration_focus TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS active_constraints (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    generated_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS agent_tasks (
                    task_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    agent_name TEXT NOT NULL,
                    task_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    input_summary TEXT NOT NULL,
                    output_summary TEXT NOT NULL,
                    error_message TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS agent_skill_inventory (
                    agent_name TEXT PRIMARY KEY,
                    updated_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                """
            )
            self._ensure_column(conn, "reviews", "payload_json", "TEXT NOT NULL DEFAULT '{}'")
            self._ensure_column(conn, "evolutions", "payload_json", "TEXT NOT NULL DEFAULT '{}'")

    def save_session(self, artifacts: SessionArtifacts) -> None:
        payload = artifacts.to_dict()
        append_jsonl(self.project_root / "memory" / "journal" / "sessions.jsonl", payload)
        write_json(self.project_root / "memory" / "state" / "latest_session.json", payload)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO sessions
                (session_id, created_at, action, symbol, rationale, execution_result, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    artifacts.session_id,
                    artifacts.market_snapshot.created_at,
                    artifacts.trade_intent.action,
                    artifacts.trade_intent.symbol,
                    artifacts.trade_intent.rationale,
                    artifacts.execution_result.message if artifacts.execution_result else "",
                    json.dumps(payload, ensure_ascii=False),
                ),
            )
        if artifacts.agent_tasks:
            self.save_agent_tasks(artifacts.agent_tasks)
        self.write_query_snapshot()

    def save_review(self, session_id: str, review: ReviewRecord) -> None:
        payload = {"session_id": session_id, **to_primitive(review)}
        append_jsonl(self.project_root / "memory" / "reviews" / "reviews.jsonl", payload)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO reviews
                (session_id, trade_review, failure_mode, success_pattern, behavior_score, improvement_note, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    review.trade_review,
                    review.failure_mode,
                    review.success_pattern,
                    review.behavior_score,
                    review.improvement_note,
                    json.dumps(payload, ensure_ascii=False),
                ),
            )
        self.write_query_snapshot()

    def save_evolution(self, session_id: str, evolution: EvolutionRecord) -> None:
        payload = {"session_id": session_id, **to_primitive(evolution)}
        append_jsonl(self.project_root / "memory" / "experiments" / "evolution.jsonl", payload)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO evolutions (session_id, next_iteration_focus, payload_json)
                VALUES (?, ?, ?)
                """,
                (
                    session_id,
                    evolution.next_iteration_focus,
                    json.dumps(payload, ensure_ascii=False),
                ),
            )
        self.write_query_snapshot()

    def save_active_constraints(self, constraints: ActiveConstraints) -> None:
        payload = to_primitive(constraints)
        append_jsonl(self.project_root / "memory" / "experiments" / "active_constraints.jsonl", payload)
        write_json(self.project_root / "memory" / "state" / "latest_active_constraints.json", payload)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO active_constraints (session_id, generated_at, payload_json)
                VALUES (?, ?, ?)
                """,
                (
                    constraints.source_session_id,
                    constraints.generated_at,
                    json.dumps(payload, ensure_ascii=False),
                ),
            )
        self.write_query_snapshot()

    def save_agent_tasks(self, tasks: list[AgentTaskRecord]) -> None:
        normalized = []
        for task in tasks:
            payload = to_primitive(task)
            payload["agent_name"] = canonical_agent_name(payload.get("agent_name", ""))
            normalized.append(payload)
            append_jsonl(self.project_root / "memory" / "journal" / "agent_tasks.jsonl", payload)
        write_json(self.project_root / "memory" / "state" / "latest_agent_tasks.json", normalized)
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT OR REPLACE INTO agent_tasks
                (task_id, session_id, agent_name, task_type, status, input_summary, output_summary, error_message, started_at, finished_at, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        payload["task_id"],
                        payload["session_id"],
                        payload["agent_name"],
                        payload["task_type"],
                        payload["status"],
                        payload.get("input_summary", ""),
                        payload.get("output_summary", ""),
                        payload.get("error_message", ""),
                        payload.get("started_at", ""),
                        payload.get("finished_at", ""),
                        json.dumps(payload, ensure_ascii=False),
                    )
                    for payload in normalized
                ],
            )

    def save_skill_inventory(self, records: list[AgentSkillRecord]) -> None:
        payloads = [to_primitive(record) for record in records]
        write_json(self.project_root / "reports" / "agent_skill_inventory.json", payloads)
        write_json(self.project_root / "memory" / "state" / "latest_skill_inventory.json", payloads)
        append_jsonl(
            self.project_root / "memory" / "journal" / "agent_skill_inventory.jsonl",
            {"updated_at": self._current_time(), "records": payloads},
        )
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT OR REPLACE INTO agent_skill_inventory (agent_name, updated_at, payload_json)
                VALUES (?, ?, ?)
                """,
                [
                    (
                        canonical_agent_name(record.agent_name),
                        self._current_time(),
                        json.dumps(to_primitive(record), ensure_ascii=False),
                    )
                    for record in records
                ],
            )
        self.write_query_snapshot()

    def load_recent_reviews(self, limit: int = 10) -> Iterable[ReviewRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT payload_json
                FROM reviews
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        reviews = []
        for row in rows:
            payload = json.loads(row["payload_json"])
            reviews.append(
                ReviewRecord(
                    trade_review=str(payload.get("trade_review", "")),
                    failure_mode=str(payload.get("failure_mode", "")),
                    success_pattern=str(payload.get("success_pattern", "")),
                    behavior_score=int(payload.get("behavior_score", 0) or 0),
                    improvement_note=str(payload.get("improvement_note", "")),
                    policy_hint=str(payload.get("policy_hint", "")),
                    prompt_hint=str(payload.get("prompt_hint", "")),
                    constraints=[str(item) for item in payload.get("constraints", []) if str(item).strip()],
                )
            )
        return reviews

    def load_latest_session_payload(self) -> dict[str, Any]:
        latest_path = self.project_root / "memory" / "state" / "latest_session.json"
        if latest_path.exists():
            return self._normalize_session_payload(json.loads(latest_path.read_text(encoding="utf-8")))
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT payload_json
                FROM sessions
                ORDER BY created_at DESC
                LIMIT 1
                """
            ).fetchone()
        return self._normalize_session_payload(json.loads(row["payload_json"])) if row else {}

    def load_agent_tasks(self, session_id: str | None = None) -> list[dict[str, Any]]:
        latest_tasks_path = self.project_root / "memory" / "state" / "latest_agent_tasks.json"
        if session_id is None and latest_tasks_path.exists():
            return self._normalize_task_records(json.loads(latest_tasks_path.read_text(encoding="utf-8")))
        with self._connect() as conn:
            if session_id:
                rows = conn.execute(
                    """
                    SELECT payload_json
                    FROM agent_tasks
                    WHERE session_id = ?
                    ORDER BY agent_name
                    """,
                    (session_id,),
                ).fetchall()
            else:
                latest_session = conn.execute(
                    """
                    SELECT session_id
                    FROM sessions
                    ORDER BY created_at DESC
                    LIMIT 1
                    """
                ).fetchone()
                if not latest_session:
                    return []
                rows = conn.execute(
                    """
                    SELECT payload_json
                    FROM agent_tasks
                    WHERE session_id = ?
                    ORDER BY agent_name
                    """,
                    (latest_session["session_id"],),
                ).fetchall()
        return self._normalize_task_records([json.loads(row["payload_json"]) for row in rows])

    def load_skill_inventory(self) -> list[dict[str, Any]]:
        latest_path = self.project_root / "memory" / "state" / "latest_skill_inventory.json"
        if latest_path.exists():
            return self._normalize_skill_records(json.loads(latest_path.read_text(encoding="utf-8")))
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT payload_json
                FROM agent_skill_inventory
                ORDER BY agent_name
                """
            ).fetchall()
        return self._normalize_skill_records([json.loads(row["payload_json"]) for row in rows])

    def load_last_trade_summary(self) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT session_id, created_at, action, symbol, rationale, execution_result, payload_json
                FROM sessions
                WHERE action NOT IN ('NO_TRADE', 'OBSERVE_ONLY')
                ORDER BY created_at DESC
                LIMIT 1
                """
            ).fetchone()
        if not row:
            return {}
        payload = dict(row)
        session_payload = json.loads(payload.pop("payload_json", "") or "{}")
        execution_payload = session_payload.get("execution_result", {}) or {}
        payload["order_id"] = execution_payload.get("order_id", "")
        payload["side"] = execution_payload.get("side", "")
        payload["execution_payload"] = execution_payload
        return payload

    def load_active_constraints(self) -> ActiveConstraints:
        latest_path = self.project_root / "memory" / "state" / "latest_active_constraints.json"
        payload: dict[str, Any] = {}
        if latest_path.exists():
            payload = json.loads(latest_path.read_text(encoding="utf-8"))
        else:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT payload_json
                    FROM active_constraints
                    ORDER BY id DESC
                    LIMIT 1
                    """
                ).fetchone()
            if row:
                payload = json.loads(row["payload_json"])
        return ActiveConstraints(
            source_session_id=str(payload.get("source_session_id", "")),
            generated_at=str(payload.get("generated_at", "")),
            constraints=[str(item) for item in payload.get("constraints", []) if str(item).strip()],
            policy_hint=str(payload.get("policy_hint", "")),
            prompt_hint=str(payload.get("prompt_hint", "")),
            next_iteration_focus=str(payload.get("next_iteration_focus", "")),
        )

    def write_query_snapshot(self) -> None:
        latest_session = self.load_latest_session_payload()
        latest_tasks = self.load_agent_tasks(latest_session.get("session_id"))
        latest_skills = self.load_skill_inventory()
        latest_skill_inventory_full = {}
        skill_full_path = self.project_root / "memory" / "state" / "latest_skill_inventory_full.json"
        if skill_full_path.exists():
            try:
                latest_skill_inventory_full = json.loads(skill_full_path.read_text(encoding="utf-8"))
            except Exception:
                latest_skill_inventory_full = {}
        snapshot = {
            "latest_session": latest_session,
            "latest_tasks": latest_tasks,
            "latest_skills": latest_skills,
            "latest_skill_inventory_full": latest_skill_inventory_full,
            "latest_active_constraints": to_primitive(self.load_active_constraints()),
            "last_trade": self.load_last_trade_summary(),
        }
        write_json(self.project_root / "memory" / "state" / "telegram_snapshot.json", snapshot)

    def _normalize_session_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        latest = dict(payload or {})
        if "market_intelligence_output" not in latest and "market_reader_output" in latest:
            latest["market_intelligence_output"] = latest.get("market_reader_output", {})
        if "market_reader_output" not in latest and "market_intelligence_output" in latest:
            latest["market_reader_output"] = latest.get("market_intelligence_output", {})
        market_output = dict(latest.get("market_intelligence_output", {}) or {})
        if not str(market_output.get("market_state", "")).strip():
            market_output["market_state"] = "unknown"
        latest["market_intelligence_output"] = market_output
        latest["market_reader_output"] = dict(market_output)
        if "position_assessment" not in latest:
            latest["position_assessment"] = {
                "actions": latest.get("position_actions", []),
                "risk_state": "",
                "summary": "",
                "active_symbols": [],
                "max_new_positions": 0,
                "trading_enabled": True,
            }
        if "active_constraints" not in latest:
            latest["active_constraints"] = to_primitive(self.load_active_constraints())
        return latest

    def _normalize_task_records(self, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        merged: dict[str, dict[str, Any]] = {}
        for item in records:
            record = dict(item)
            canonical = canonical_agent_name(record.get("agent_name", ""))
            record["agent_name"] = canonical
            current = merged.get(canonical)
            if not current:
                merged[canonical] = record
                continue
            current["output_summary"] = " | ".join(
                part for part in [current.get("output_summary", ""), record.get("output_summary", "")] if part
            )
            current["input_summary"] = " | ".join(
                part for part in [current.get("input_summary", ""), record.get("input_summary", "")] if part
            )
            current["used_model"] = bool(current.get("used_model")) or bool(record.get("used_model"))
            current["used_skill"] = bool(current.get("used_skill")) or bool(record.get("used_skill"))
            status_priority = {"failed": 4, "running": 3, "completed": 2, "skipped": 1, "queued": 0}
            if status_priority.get(str(record.get("status", "")), 0) > status_priority.get(str(current.get("status", "")), 0):
                current["status"] = record.get("status", current.get("status", "queued"))
        return list(merged.values())

    def _normalize_skill_records(self, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        merged: dict[str, dict[str, Any]] = {}
        for item in records:
            record = dict(item)
            canonical = canonical_agent_name(record.get("agent_name", ""))
            record["agent_name"] = canonical
            current = merged.get(canonical)
            if not current:
                merged[canonical] = record
                continue
            for key in ("required_skills", "optional_skills", "missing_capabilities", "notes"):
                current[key] = list(dict.fromkeys([*current.get(key, []), *record.get(key, [])]))
            for key in ("active_bound_skills", "installed_skills", "tested_skills", "discovered_skills", "blocked_skills"):
                existing_names = {item.get("name") for item in current.get(key, []) if isinstance(item, dict)}
                for entry in record.get(key, []):
                    if isinstance(entry, dict) and entry.get("name") not in existing_names:
                        current.setdefault(key, []).append(entry)
        return list(merged.values())

    def _current_time(self) -> str:
        import datetime

        return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    def _ensure_column(self, conn: sqlite3.Connection, table_name: str, column_name: str, column_sql: str) -> None:
        rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        existing = {row["name"] for row in rows}
        if column_name not in existing:
            conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_sql}")
