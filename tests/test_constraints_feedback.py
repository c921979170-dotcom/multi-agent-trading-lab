from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from core.schemas import ActiveConstraints
from core.session_store import SessionStore


def _tmp_project() -> Path:
    base = Path(__file__).resolve().parents[1] / ".pytest_tmp"
    base.mkdir(parents=True, exist_ok=True)
    project = Path(tempfile.mkdtemp(prefix="constraints-", dir=base))
    (project / "memory" / "journal").mkdir(parents=True, exist_ok=True)
    (project / "memory" / "reviews").mkdir(parents=True, exist_ok=True)
    (project / "memory" / "experiments").mkdir(parents=True, exist_ok=True)
    (project / "memory" / "state").mkdir(parents=True, exist_ok=True)
    (project / "reports").mkdir(parents=True, exist_ok=True)
    (project / "db").mkdir(parents=True, exist_ok=True)
    return project


def test_active_constraints_can_be_persisted_and_reloaded():
    project = _tmp_project()
    try:
        store = SessionStore(project, project / "db" / "ai_trader.db")
        constraints = ActiveConstraints(
            source_session_id="session-1",
            generated_at="2026-03-19T00:00:00Z",
            constraints=["低置信度 thesis 优先不交易", "外部上下文为空时降低开仓倾向"],
            policy_hint="优先保守",
            prompt_hint="先读 active constraints 再做判断",
            next_iteration_focus="让 veto 理由更明确",
        )
        store.save_active_constraints(constraints)
        loaded = store.load_active_constraints()
        assert loaded.source_session_id == "session-1"
        assert loaded.constraints == constraints.constraints
        assert loaded.policy_hint == "优先保守"
        assert (project / "memory" / "state" / "latest_active_constraints.json").exists()
    finally:
        shutil.rmtree(project, ignore_errors=True)
