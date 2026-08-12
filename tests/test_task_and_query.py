from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from core.query_service import QueryService
from core.schemas import AgentSkillRecord, AgentTaskRecord
from core.session_store import SessionStore
from telegram.command_service import TelegramCommandService


def _tmp_project() -> Path:
    base = Path(__file__).resolve().parents[1] / ".pytest_tmp"
    base.mkdir(parents=True, exist_ok=True)
    project = Path(tempfile.mkdtemp(prefix="query-", dir=base))
    for path in [
        project / "config",
        project / "memory" / "state",
        project / "memory" / "journal",
        project / "memory" / "reviews",
        project / "memory" / "experiments",
        project / "reports",
        project / "db",
    ]:
        path.mkdir(parents=True, exist_ok=True)
    (project / ".env").write_text("PROJECT_NAME=AI交易系统\nDB_PATH=./db/ai_trader.db\n", encoding="utf-8")
    (project / "config" / "tools.yaml").write_text("tool_policy: {}\n", encoding="utf-8")
    (project / "config" / "trading.yaml").write_text("report_policy:\n  evolution_every_n_sessions: 4\n", encoding="utf-8")
    (project / "config" / "model.yaml").write_text("default_model:\n  provider: ollama_native\n  model_name: gpt-oss-20b\n  timeout_seconds: 20\nproviders:\n  ollama_native:\n    default_base_url: http://127.0.0.1:11434\n", encoding="utf-8")
    (project / "config" / "agents.yaml").write_text(
        """
default_agent: commander
agent_aliases:
  commander: [boss]
  market_intelligence: [market_reader]
  trade_thesis: [thesis_builder, 策略层]
  execution_risk: [execution_planner, position_manager]
  review_evolution: [reviewer, evolver]
entrypoints:
  telegram: commander
  openclaw: commander
  ai_trader: commander
agents:
  - id: commander
    display_name: 司令
    responsibility: 最终拍板
    frequency_tier: high
  - id: market_intelligence
    display_name: 市场情报官
    responsibility: 情报整合
    frequency_tier: high
  - id: trade_thesis
    display_name: 交易判断官
    responsibility: 形成命题
    frequency_tier: high
  - id: execution_risk
    display_name: 执行风控官
    responsibility: 执行与风控
    frequency_tier: medium
  - id: review_evolution
    display_name: 复盘进化官
    responsibility: 复盘与进化
    frequency_tier: low
""".strip(),
        encoding="utf-8",
    )
    return project


def _write_snapshot(project: Path) -> None:
    snapshot = {
        "latest_session": {
            "session_id": "session-xyz",
            "runtime_status": {"model_status": "MODEL_READY", "okx_status": "OKX_READY", "openclaw_status": "OPENCLAW_READY"},
            "market_intelligence_output": {
                "market_state": "mixed",
                "watchlist": ["ETH", "SOL"],
                "briefing": "ETH 外部新闻偏多，SOL 以观察为主。",
            },
            "position_assessment": {
                "actions": [],
                "risk_state": "normal",
                "summary": "当前没有持仓，剩余可开仓位 1 个。",
                "active_symbols": [],
                "max_new_positions": 1,
                "trading_enabled": True,
            },
            "theses": [
                {"symbol": "ETH", "setup_type": "trend_following", "confidence": 0.72, "invalidation": "失守 1h 结构", "thesis": "ETH 偏多"},
                {"symbol": "SOL", "setup_type": "watch_only", "confidence": 0.35, "invalidation": "", "no_trade_reason": "当前延续性不足"},
            ],
            "trade_intent": {"action": "NO_TRADE", "symbol": "ETH", "rationale": "机会在跟踪，但入场质量还不够。", "risk_note": "低置信度 thesis 暂不执行。"},
            "review": {"behavior_score": 90, "improvement_note": "让 veto 理由更明确。"},
            "execution_result": {"message": "NO_EXECUTION"},
        },
        "latest_tasks": [
            {"agent_name": "commander", "display_name": "司令", "status": "completed", "task_type": "final_decision", "output_summary": "决定 NO_TRADE ETH"},
            {"agent_name": "market_intelligence", "display_name": "市场情报官", "status": "completed", "task_type": "market_intelligence", "output_summary": "市场=混合市况，关注=ETH、SOL"},
            {"agent_name": "trade_thesis", "display_name": "交易判断官", "status": "completed", "task_type": "trade_thesis", "output_summary": "生成 2 个交易命题"},
            {"agent_name": "execution_risk", "display_name": "执行风控官", "status": "completed", "task_type": "execution_risk", "output_summary": "持仓动作 1 条，执行计划 1 个"},
            {"agent_name": "review_evolution", "display_name": "复盘进化官", "status": "completed", "task_type": "review_evolution", "output_summary": "review_score=90 | evolve_deferred"},
        ],
        "latest_skills": [
            {"agent_name": "trade_thesis", "display_name": "交易判断官", "active_bound_skills": [{"name": "summarize"}, {"name": "self-reflection"}, {"name": "news-summary"}, {"name": "crypto-news"}], "missing_capabilities": []},
            {"agent_name": "review_evolution", "display_name": "复盘进化官", "active_bound_skills": [{"name": "summarize"}, {"name": "session-logs"}], "missing_capabilities": []},
        ],
        "latest_active_constraints": {"constraints": ["低置信度 thesis 优先不交易"]},
        "last_trade": {"session_id": "session-prev", "action": "OPEN", "symbol": "ETH", "order_id": "12345", "rationale": "上一轮趋势延续。", "execution_result": "Demo order submitted."},
    }
    (project / "memory" / "state" / "telegram_snapshot.json").write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    (project / "memory" / "journal" / "sessions.jsonl").write_text(json.dumps(snapshot["latest_session"], ensure_ascii=False) + "\n", encoding="utf-8")
    (project / "memory" / "journal" / "agent_tasks.jsonl").write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in snapshot["latest_tasks"]) + "\n",
        encoding="utf-8",
    )
    (project / "memory" / "reviews" / "reviews.jsonl").write_text(
        json.dumps({"trade_review": "本轮较克制。", "failure_mode": "无明显执行错误。", "success_pattern": "链路完整。", "behavior_score": 90, "improvement_note": "让 veto 理由更明确。"}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (project / "memory" / "experiments" / "evolution.jsonl").write_text(
        json.dumps({"next_iteration_focus": "提高 briefing 质量。", "experiment_proposals": ["比较 15m 与 1h 入场差异。"]}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (project / "memory" / "state" / "latest_skill_inventory_full.json").write_text(
        json.dumps({"global_installed_skills": [{"name": "summarize"}, {"name": "session-logs"}], "global_guard_skills": ["cost-report"]}, ensure_ascii=False),
        encoding="utf-8",
    )


def test_session_store_persists_five_role_tasks_and_skills():
    project = _tmp_project()
    try:
        store = SessionStore(project, project / "db" / "ai_trader.db")
        tasks = [
            AgentTaskRecord(task_id="task-1", agent_name="commander", task_type="final_decision", session_id="session-1", status="completed", output_summary="NO_TRADE ETH"),
            AgentTaskRecord(task_id="task-2", agent_name="execution_risk", task_type="execution_risk", session_id="session-1", status="completed", output_summary="1 个执行计划"),
        ]
        skills = [
            AgentSkillRecord(agent_name="review_evolution", display_name="复盘进化官", frequency_tier="low", responsibility="复盘与进化", required_capabilities=["review_summary"], active_bound_skills=[{"name": "session-logs"}], missing_capabilities=[]),
        ]
        store.save_agent_tasks(tasks)
        store.save_skill_inventory(skills)
        assert len(store.load_agent_tasks()) == 2
        assert store.load_skill_inventory()[0]["agent_name"] == "review_evolution"
    finally:
        shutil.rmtree(project, ignore_errors=True)


def test_query_service_handles_five_role_natural_language_queries():
    project = _tmp_project()
    try:
        _write_snapshot(project)
        service = TelegramCommandService(project)
        assert "模型已就绪" in service.handle("你好现在怎么样了")
        tasks_text = service.handle("现在有谁正在工作")
        assert "最近一轮共有 5 个岗位进入任务链" in tasks_text
        assert "执行风控官" in tasks_text
        skill_text = service.handle("策略层装了什么技能")
        assert "交易判断官当前已绑定 4 个技能" in skill_text
        trade_text = service.handle("为什么这轮没交易")
        assert "不交易" in trade_text
        review_text = service.handle("进化官最近提了什么建议")
        assert "提高 briefing 质量" in review_text
        query = QueryService(project, service.config, service.store)
        assert "5 岗已绑定技能" in query.format_skills_text()
    finally:
        shutil.rmtree(project, ignore_errors=True)


def test_query_service_hides_large_english_blocks_from_telegram():
    project = _tmp_project()
    try:
        _write_snapshot(project)
        snapshot_path = project / "memory" / "state" / "telegram_snapshot.json"
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
        snapshot["latest_session"]["market_intelligence_output"]["briefing"] = "The market is waiting for breakout and external context is still limited."
        snapshot["latest_session"]["trade_intent"]["rationale"] = "Fallback thesis used because model is unavailable."
        snapshot["latest_session"]["review"]["improvement_note"] = "Improve watchlist quality and explain the no trade reason more clearly."
        snapshot["last_trade"]["rationale"] = "Trend continuation with better momentum and stronger structure."
        snapshot_path.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")

        service = TelegramCommandService(project)
        session_text = service.handle("/last_session")
        trade_text = service.handle("/last_trade")

        assert "The market is waiting for breakout" not in session_text
        assert "Fallback thesis used because model is unavailable." not in session_text
        assert "Improve watchlist quality" not in session_text
        assert "Trend continuation with better momentum" not in trade_text
        assert "市场层：" in session_text
        assert "情报=" in session_text
        assert "司令层：" in session_text
        assert "复盘：" in session_text
    finally:
        shutil.rmtree(project, ignore_errors=True)


def test_constraint_reason_matches_threshold_direction():
    project = _tmp_project()
    try:
        _write_snapshot(project)
        snapshot_path = project / "memory" / "state" / "telegram_snapshot.json"
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
        snapshot["latest_session"]["theses"] = [
            {
                "symbol": "ETH",
                "bias": "long",
                "setup_type": "trend_following",
                "confidence": 0.58,
                "invalidation": "失守 1h 结构",
                "thesis": "ETH 有跟踪价值，但入场确认不足。",
            }
        ]
        snapshot["latest_session"]["trade_intent"] = {
            "action": "NO_TRADE",
            "symbol": "ETH",
            "rationale": "司令认为当前不宜开仓。",
            "risk_note": "低置信度约束优先生效。",
        }
        snapshot["latest_active_constraints"] = {
            "constraints": [
                {"name": "低置信度时优先不交易", "threshold": 0.7, "symbol": "ETH"}
            ]
        }
        snapshot_path.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")

        service = TelegramCommandService(project)
        text = service.handle("/last_session")

        assert "0.58 低于阈值 0.70" in text
        assert "0.58 已达到或高于阈值 0.70" not in text
    finally:
        shutil.rmtree(project, ignore_errors=True)


def test_market_state_missing_uses_unknown_fallback():
    project = _tmp_project()
    try:
        _write_snapshot(project)
        snapshot_path = project / "memory" / "state" / "telegram_snapshot.json"
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
        snapshot["latest_session"]["market_intelligence_output"]["market_state"] = ""
        snapshot_path.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")

        service = TelegramCommandService(project)
        text = service.handle("/last_session")

        assert "未知（市场状态未成功生成）" in text
        assert "未记录" not in text
    finally:
        shutil.rmtree(project, ignore_errors=True)


def test_report_separates_thesis_and_risk_veto_and_formats_constraints_readably():
    project = _tmp_project()
    try:
        _write_snapshot(project)
        snapshot_path = project / "memory" / "state" / "telegram_snapshot.json"
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
        snapshot["latest_session"]["position_assessment"] = {
            "actions": [],
            "risk_state": "crowded",
            "summary": "当前没有持仓，但风控认为环境拥挤。",
            "active_symbols": [],
            "max_new_positions": 0,
            "trading_enabled": True,
        }
        snapshot["latest_session"]["theses"] = [
            {
                "symbol": "ETH",
                "bias": "long",
                "setup_type": "trend_following",
                "confidence": 0.76,
                "invalidation": "失守 1h 结构",
                "thesis": "ETH 趋势延续，但需要风控放行。",
            }
        ]
        snapshot["latest_session"]["trade_intent"] = {
            "action": "NO_TRADE",
            "symbol": "ETH",
            "rationale": "司令接受风控否决，本轮继续观察。",
            "risk_note": "存在命题，但风控未放行。",
        }
        snapshot["latest_active_constraints"] = {
            "constraints": [
                {"name": "低置信度时优先不交易", "threshold": 0.7, "symbol": "ETH"},
                {"name": "max_new_positions = 0", "status": "已满足", "reason": "当前意图为新仓，系统禁止开新仓", "symbol": "ETH"},
            ]
        }
        snapshot_path.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")

        service = TelegramCommandService(project)
        text = service.handle("/last_session")

        assert "市场层：" in text
        assert "命题层：" in text
        assert "风控层：" in text
        assert "司令层：" in text
        assert "本轮存在可观察标的，但风控未放行" in text
        assert "ETH 倾向 偏多" in text
        assert "{'name':" not in text
        assert "约束1（ETH）：" in text
    finally:
        shutil.rmtree(project, ignore_errors=True)
