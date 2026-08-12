from __future__ import annotations

import argparse
import json
import logging
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable


RETENTION_HOURS = 24


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S,%f", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def _safe_unlink(path: Path) -> int:
    if not path.exists():
        return 0
    size = path.stat().st_size
    path.unlink()
    return size


def _truncate_file(path: Path) -> dict[str, int]:
    before = path.stat().st_size if path.exists() else 0
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return {"before_bytes": before, "after_bytes": 0}


def _measure_path(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def _select_timestamp(payload: dict[str, Any], keys: list[str]) -> datetime | None:
    for key in keys:
        current: Any = payload
        for segment in key.split("."):
            if not isinstance(current, dict):
                current = None
                break
            current = current.get(segment)
        dt = _parse_dt(current)
        if dt:
            return dt
    return None


@dataclass
class CleanupReport:
    reason: str
    retention_hours: int
    cutoff_iso: str
    caches: dict[str, Any]
    logs: dict[str, Any]
    reports: dict[str, Any]
    jsonl: dict[str, Any]
    database: dict[str, Any]
    sizes_before: dict[str, int]
    sizes_after: dict[str, int]


class RetentionJanitor:
    def __init__(
        self,
        project_root: Path,
        db_path: Path,
        *,
        retention_hours: int = RETENTION_HOURS,
        logger: logging.Logger | None = None,
    ) -> None:
        self.project_root = project_root
        self.db_path = db_path
        self.retention_hours = retention_hours
        self.logger = logger

    def run(self, *, reason: str, aggressive_logs: bool = False) -> CleanupReport:
        cutoff = datetime.now(UTC) - timedelta(hours=self.retention_hours)
        sizes_before = self._collect_sizes()
        caches = self._cleanup_caches()
        reports = self._cleanup_reports(cutoff)
        db_report, recent_session_ids = self._cleanup_database(cutoff)
        jsonl = self._cleanup_jsonl(cutoff, recent_session_ids)
        logs = self._cleanup_logs(cutoff, recent_session_ids, aggressive_logs=aggressive_logs)
        sizes_after = self._collect_sizes()
        report = CleanupReport(
            reason=reason,
            retention_hours=self.retention_hours,
            cutoff_iso=cutoff.isoformat(),
            caches=caches,
            logs=logs,
            reports=reports,
            jsonl=jsonl,
            database=db_report,
            sizes_before=sizes_before,
            sizes_after=sizes_after,
        )
        if self.logger:
            self.logger.info(
                "Retention cleanup complete | reason=%s | reports_deleted=%s | db_deleted=%s | bytes_before=%s | bytes_after=%s",
                reason,
                reports.get("deleted_count", 0),
                sum(item.get("deleted", 0) for item in db_report.get("tables", {}).values()),
                sum(sizes_before.values()),
                sum(sizes_after.values()),
            )
        return report

    def _collect_sizes(self) -> dict[str, int]:
        tracked = {
            "logs": self.project_root / "logs",
            "reports": self.project_root / "reports",
            "memory_journal": self.project_root / "memory" / "journal",
            "memory_reviews": self.project_root / "memory" / "reviews",
            "memory_experiments": self.project_root / "memory" / "experiments",
            "memory_state": self.project_root / "memory" / "state",
            "db": self.db_path,
            "pytest_cache": self.project_root / ".pytest_cache",
            "pytest_tmp": self.project_root / ".pytest_tmp",
        }
        return {name: _measure_path(path) for name, path in tracked.items()}

    def _cleanup_caches(self) -> dict[str, Any]:
        removed_dirs: list[str] = []
        reclaimed_bytes = 0
        for name in (".pytest_cache", ".pytest_tmp"):
            path = self.project_root / name
            if path.exists():
                reclaimed_bytes += _measure_path(path)
                shutil.rmtree(path, ignore_errors=True)
                removed_dirs.append(str(path))

        pycache_dirs = [path for path in self.project_root.rglob("__pycache__") if path.is_dir()]
        for path in pycache_dirs:
            reclaimed_bytes += _measure_path(path)
            shutil.rmtree(path, ignore_errors=True)

        return {
            "removed_dirs": removed_dirs,
            "removed_pycache_dirs": len(pycache_dirs),
            "reclaimed_bytes": reclaimed_bytes,
        }

    def _cleanup_reports(self, cutoff: datetime) -> dict[str, Any]:
        reports_dir = self.project_root / "reports"
        deleted_count = 0
        reclaimed_bytes = 0
        deleted_paths: list[str] = []
        for path in reports_dir.glob("session-*.json"):
            modified = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
            if modified < cutoff:
                reclaimed_bytes += _safe_unlink(path)
                deleted_count += 1
                deleted_paths.append(str(path))
        return {
            "deleted_count": deleted_count,
            "reclaimed_bytes": reclaimed_bytes,
            "deleted_paths_sample": deleted_paths[:10],
        }

    def _cleanup_database(self, cutoff: datetime) -> tuple[dict[str, Any], set[str]]:
        db_size_before = self.db_path.stat().st_size if self.db_path.exists() else 0
        tables_report: dict[str, dict[str, int]] = {}
        recent_session_ids: set[str] = set()
        old_session_ids: set[str] = set()

        with sqlite3.connect(self.db_path, timeout=30) as conn:
            conn.row_factory = sqlite3.Row
            sessions = conn.execute("SELECT session_id, created_at FROM sessions").fetchall()
            for row in sessions:
                created_at = _parse_dt(row["created_at"])
                if created_at and created_at >= cutoff:
                    recent_session_ids.add(str(row["session_id"]))
                else:
                    old_session_ids.add(str(row["session_id"]))
            tables_report["sessions"] = {
                "before": len(sessions),
                "deleted": len(old_session_ids),
            }
            if old_session_ids:
                conn.executemany("DELETE FROM sessions WHERE session_id = ?", [(sid,) for sid in old_session_ids])

            review_rows = conn.execute("SELECT id, session_id FROM reviews").fetchall()
            old_review_ids = [int(row["id"]) for row in review_rows if str(row["session_id"]) in old_session_ids]
            tables_report["reviews"] = {"before": len(review_rows), "deleted": len(old_review_ids)}
            if old_review_ids:
                conn.executemany("DELETE FROM reviews WHERE id = ?", [(row_id,) for row_id in old_review_ids])

            evolution_rows = conn.execute("SELECT id, session_id FROM evolutions").fetchall()
            old_evolution_ids = [int(row["id"]) for row in evolution_rows if str(row["session_id"]) in old_session_ids]
            tables_report["evolutions"] = {"before": len(evolution_rows), "deleted": len(old_evolution_ids)}
            if old_evolution_ids:
                conn.executemany("DELETE FROM evolutions WHERE id = ?", [(row_id,) for row_id in old_evolution_ids])

            constraint_rows = conn.execute("SELECT id, session_id, generated_at FROM active_constraints").fetchall()
            old_constraint_ids: list[int] = []
            for row in constraint_rows:
                generated_at = _parse_dt(row["generated_at"])
                if (generated_at and generated_at < cutoff) or str(row["session_id"]) in old_session_ids:
                    old_constraint_ids.append(int(row["id"]))
            tables_report["active_constraints"] = {
                "before": len(constraint_rows),
                "deleted": len(old_constraint_ids),
            }
            if old_constraint_ids:
                conn.executemany("DELETE FROM active_constraints WHERE id = ?", [(row_id,) for row_id in old_constraint_ids])

            task_rows = conn.execute("SELECT task_id, session_id, started_at, finished_at FROM agent_tasks").fetchall()
            old_task_ids: list[str] = []
            for row in task_rows:
                task_dt = _parse_dt(row["finished_at"]) or _parse_dt(row["started_at"])
                if (task_dt and task_dt < cutoff) or str(row["session_id"]) in old_session_ids:
                    old_task_ids.append(str(row["task_id"]))
            tables_report["agent_tasks"] = {"before": len(task_rows), "deleted": len(old_task_ids)}
            if old_task_ids:
                conn.executemany("DELETE FROM agent_tasks WHERE task_id = ?", [(task_id,) for task_id in old_task_ids])

            skill_rows = conn.execute("SELECT agent_name, updated_at FROM agent_skill_inventory").fetchall()
            old_skill_ids = [str(row["agent_name"]) for row in skill_rows if (_parse_dt(row["updated_at"]) or cutoff) < cutoff]
            tables_report["agent_skill_inventory"] = {"before": len(skill_rows), "deleted": len(old_skill_ids)}
            if old_skill_ids:
                conn.executemany(
                    "DELETE FROM agent_skill_inventory WHERE agent_name = ?",
                    [(agent_name,) for agent_name in old_skill_ids],
                )
            conn.commit()
            conn.execute("VACUUM")

        db_size_after = self.db_path.stat().st_size if self.db_path.exists() else 0
        return {
            "tables": tables_report,
            "vacuumed": True,
            "db_size_before_bytes": db_size_before,
            "db_size_after_bytes": db_size_after,
        }, recent_session_ids

    def _cleanup_jsonl(self, cutoff: datetime, recent_session_ids: set[str]) -> dict[str, Any]:
        def trim_jsonl(
            path: Path,
            timestamp_getter: Callable[[dict[str, Any]], datetime | None],
            *,
            session_key: str | None = None,
        ) -> dict[str, int]:
            if not path.exists():
                return {"before": 0, "after": 0, "deleted": 0}
            kept_lines: list[str] = []
            before = 0
            with path.open("r", encoding="utf-8") as handle:
                for raw_line in handle:
                    line = raw_line.rstrip("\n")
                    if not line.strip():
                        continue
                    before += 1
                    try:
                        payload = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    timestamp = timestamp_getter(payload)
                    session_id = str(payload.get(session_key, "")).strip() if session_key else ""
                    if (timestamp and timestamp >= cutoff) or (session_id and session_id in recent_session_ids):
                        kept_lines.append(json.dumps(payload, ensure_ascii=False))
            path.write_text(("\n".join(kept_lines) + ("\n" if kept_lines else "")), encoding="utf-8")
            return {"before": before, "after": len(kept_lines), "deleted": before - len(kept_lines)}

        journal_dir = self.project_root / "memory" / "journal"
        reviews_dir = self.project_root / "memory" / "reviews"
        experiments_dir = self.project_root / "memory" / "experiments"
        return {
            "sessions.jsonl": trim_jsonl(
                journal_dir / "sessions.jsonl",
                lambda payload: _select_timestamp(payload, ["market_snapshot.created_at", "created_at"]),
                session_key="session_id",
            ),
            "agent_tasks.jsonl": trim_jsonl(
                journal_dir / "agent_tasks.jsonl",
                lambda payload: _select_timestamp(payload, ["finished_at", "started_at"]),
                session_key="session_id",
            ),
            "agent_skill_inventory.jsonl": trim_jsonl(
                journal_dir / "agent_skill_inventory.jsonl",
                lambda payload: _select_timestamp(payload, ["updated_at"]),
            ),
            "reviews.jsonl": trim_jsonl(
                reviews_dir / "reviews.jsonl",
                lambda payload: _select_timestamp(payload, ["created_at"]),
                session_key="session_id",
            ),
            "evolution.jsonl": trim_jsonl(
                experiments_dir / "evolution.jsonl",
                lambda payload: _select_timestamp(payload, ["created_at"]),
                session_key="session_id",
            ),
            "active_constraints.jsonl": trim_jsonl(
                experiments_dir / "active_constraints.jsonl",
                lambda payload: _select_timestamp(payload, ["generated_at"]),
                session_key="source_session_id",
            ),
        }

    def _cleanup_logs(
        self,
        cutoff: datetime,
        recent_session_ids: set[str],
        *,
        aggressive_logs: bool,
    ) -> dict[str, Any]:
        logs_dir = self.project_root / "logs"

        def trim_text_log(path: Path) -> dict[str, int]:
            if not path.exists():
                return {"before_bytes": 0, "after_bytes": 0}
            if aggressive_logs:
                return _truncate_file(path)
            kept: list[str] = []
            with path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    timestamp = _parse_dt(line.split(" | ", 1)[0])
                    if timestamp and timestamp >= cutoff:
                        kept.append(line.rstrip("\n"))
            before = path.stat().st_size
            path.write_text(("\n".join(kept) + ("\n" if kept else "")), encoding="utf-8")
            return {"before_bytes": before, "after_bytes": path.stat().st_size}

        def trim_agent_output(path: Path) -> dict[str, int]:
            if not path.exists():
                return {"before_bytes": 0, "after_bytes": 0, "deleted": 0}
            if aggressive_logs:
                truncated = _truncate_file(path)
                return {**truncated, "deleted": 0}
            before_lines = 0
            kept_lines: list[str] = []
            with path.open("r", encoding="utf-8") as handle:
                for raw_line in handle:
                    line = raw_line.rstrip("\n")
                    if not line.strip():
                        continue
                    before_lines += 1
                    try:
                        payload = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    timestamp = _select_timestamp(payload, ["created_at", "generated_at", "finished_at", "started_at"])
                    session_id = str(payload.get("session_id", "")).strip()
                    if (timestamp and timestamp >= cutoff) or (session_id and session_id in recent_session_ids):
                        kept_lines.append(json.dumps(payload, ensure_ascii=False))
            before = path.stat().st_size
            path.write_text(("\n".join(kept_lines) + ("\n" if kept_lines else "")), encoding="utf-8")
            return {
                "before_bytes": before,
                "after_bytes": path.stat().st_size,
                "deleted": before_lines - len(kept_lines),
            }

        return {
            "system.log": trim_text_log(logs_dir / "system.log"),
            "trades.log": trim_text_log(logs_dir / "trades.log"),
            "agent_outputs.jsonl": trim_agent_output(logs_dir / "agent_outputs.jsonl"),
            "mode": "truncate" if aggressive_logs else "trim-24h",
        }


def _format_report(report: CleanupReport) -> str:
    payload = {
        "reason": report.reason,
        "retention_hours": report.retention_hours,
        "cutoff_iso": report.cutoff_iso,
        "caches": report.caches,
        "logs": report.logs,
        "reports": report.reports,
        "jsonl": report.jsonl,
        "database": report.database,
        "sizes_before": report.sizes_before,
        "sizes_after": report.sizes_after,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def main() -> int:
    parser = argparse.ArgumentParser(description="AI Trader retention janitor")
    parser.add_argument("--project-root", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--db-path", default="")
    parser.add_argument("--reason", default="manual")
    parser.add_argument("--aggressive-logs", action="store_true")
    parser.add_argument("--retention-hours", type=int, default=RETENTION_HOURS)
    args = parser.parse_args()

    project_root = Path(args.project_root).resolve()
    db_path = Path(args.db_path).resolve() if args.db_path else project_root / "db" / "ai_trader.db"
    janitor = RetentionJanitor(project_root, db_path, retention_hours=args.retention_hours)
    report = janitor.run(reason=args.reason, aggressive_logs=args.aggressive_logs)
    print(_format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
