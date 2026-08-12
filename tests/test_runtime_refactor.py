from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

from core.runtime import AITraderRuntime
from core.schemas import (
    AccountSnapshot,
    AgentMeta,
    EvolutionRecord,
    ExecutionPlan,
    MarketIntelligenceOutput,
    MarketSnapshot,
    OrderExecutionResult,
    PositionAssessment,
    PositionStatus,
    ReviewRecord,
    RuntimeStatus,
    SymbolSnapshot,
    TradeIntent,
    TradeThesisOutput,
)


def _tmp_project() -> Path:
    base = Path(__file__).resolve().parents[1] / ".pytest_tmp"
    base.mkdir(parents=True, exist_ok=True)
    project = Path(tempfile.mkdtemp(prefix="runtime-", dir=base))
    for path in [
        project / "config",
        project / "memory" / "journal",
        project / "memory" / "reviews",
        project / "memory" / "experiments",
        project / "memory" / "state",
        project / "reports",
        project / "logs",
        project / "db",
    ]:
        path.mkdir(parents=True, exist_ok=True)
    (project / ".env").write_text("PROJECT_NAME=AI交易系统\nDB_PATH=./db/ai_trader.db\nLOCAL_MODEL_BASE_URL=http://127.0.0.1:11434\n", encoding="utf-8")
    (project / "config" / "tools.yaml").write_text("tool_policy: {}\n", encoding="utf-8")
    (project / "config" / "trading.yaml").write_text("report_policy:\n  evolution_every_n_sessions: 1\n", encoding="utf-8")
    (project / "config" / "model.yaml").write_text(
        "default_model:\n  provider: ollama_native\n  model_name: gpt-oss-20b\n  timeout_seconds: 20\nproviders:\n  ollama_native:\n    default_base_url: http://127.0.0.1:11434\n",
        encoding="utf-8",
    )
    (project / "config" / "agents.yaml").write_text(
        """
default_agent: commander
agent_aliases:
  commander: [boss]
  market_intelligence: [market_reader]
  trade_thesis: [thesis_builder]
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
    responsibility: 形成 thesis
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
    (project / "config" / "agent_skill_map.yaml").write_text(
        """
skill_policy:
  refresh_hours: 6
  whitelist: [summarize, session-logs]
agents:
  commander:
    required_capabilities: [session_synthesis]
    required_skills: [summarize]
    optional_skills: []
    capability_bindings: {session_synthesis: [summarize]}
  market_intelligence:
    required_capabilities: [external_context_briefing]
    required_skills: [summarize]
    optional_skills: []
    capability_bindings: {external_context_briefing: [summarize]}
  trade_thesis:
    required_capabilities: [thesis_enrichment]
    required_skills: [summarize]
    optional_skills: []
    capability_bindings: {thesis_enrichment: [summarize]}
  execution_risk:
    required_capabilities: [risk_guard]
    required_skills: []
    optional_skills: []
    capability_bindings: {}
  review_evolution:
    required_capabilities: [review_summary]
    required_skills: [session-logs]
    optional_skills: []
    capability_bindings: {review_summary: [session-logs]}
""".strip(),
        encoding="utf-8",
    )
    return project


def test_runtime_passes_external_context_and_constraints(monkeypatch):
    project = _tmp_project()
    try:
        monkeypatch.setattr("core.runtime.build_model_gateway", lambda config: SimpleNamespace(probe=lambda: RuntimeStatus("MODEL_READY", "OKX_READY", "OPENCLAW_READY").details))
    except Exception:
        pass
    try:
        runtime = AITraderRuntime(project)
        runtime.initialize_runtime_status = lambda: RuntimeStatus("MODEL_READY", "OKX_READY", "OPENCLAW_READY", {})
        runtime._refresh_skill_inventory = lambda: None
        runtime.agent_skill_records = []
        runtime.market_data.build_snapshot = lambda symbols, timeframes: MarketSnapshot(
            session_id="session-refactor",
            created_at="2026-03-19T00:00:00Z",
            symbols=symbols,
            timeframes=timeframes,
            snapshots={"ETH": SymbolSnapshot(symbol="ETH", instrument_id="ETH-USDT-SWAP", last_price=2300, change_24h_pct=2.1)},
        )
        runtime.account_state.fetch = lambda: AccountSnapshot(
            mode="demo",
            trading_enabled=True,
            readonly_reason="",
            positions=[PositionStatus(symbol="BTC", size=1.0, side="long", entry_price=100000, unrealized_pnl=5.0)],
        )
        runtime.store.load_active_constraints = lambda: SimpleNamespace(
            source_session_id="old-session",
            generated_at="2026-03-18T00:00:00Z",
            constraints=["低置信度 thesis 优先不交易"],
            policy_hint="先保守",
            prompt_hint="先读约束",
            next_iteration_focus="让 veto 更明确",
        )
        runtime.execution_risk.assess_positions = lambda account_snapshot, max_open_positions, active_constraints: PositionAssessment(
            actions=[],
            risk_state="normal",
            summary=f"constraints={','.join(active_constraints)}",
            active_symbols=["BTC"],
            max_new_positions=1,
            trading_enabled=True,
        )
        runtime.market_intelligence.analyze = lambda market_snapshot, max_watchlist_size, active_constraints: MarketIntelligenceOutput(
            market_state="mixed",
            regime_tags=["range"],
            watchlist=["ETH"],
            opportunity_map={"ETH": "关注突破"},
            summary="ETH 有延续性",
            briefing="需要补一条外部上下文",
            external_query="ETH latest catalyst",
            needs_external_context=True,
            meta=AgentMeta(used_model=True, model_status="MODEL_READY"),
        )
        runtime.tool_router.maybe_fetch_external_context = lambda query: SimpleNamespace(
            used_skill=True,
            status="OPENCLAW_READY",
            content={"summary": "ETH 相关新闻偏多"},
            error="",
            skill_name="news-summary",
        )

        captured = {}

        def fake_build(snapshot, intelligence, external_context, active_constraints):
            captured["external_context"] = external_context
            captured["active_constraints"] = list(active_constraints)
            return [
                TradeThesisOutput(
                    symbol="ETH",
                    bias="long",
                    thesis="ETH 偏多",
                    setup_type="trend_following",
                    confidence=0.72,
                    invalidation="失守 1h 结构",
                )
            ]

        runtime.trade_thesis.build = fake_build
        runtime.execution_risk.build_execution_plan = lambda snapshot, theses, account_snapshot, position_assessment, active_constraints: [
            ExecutionPlan(
                symbol="ETH",
                side="buy",
                timeframe="1h",
                entry_mode="limit_into_zone",
                entry_zone="2290 - 2310",
                stop_loss="2260",
                take_profit="2360",
                cancel_rule="2 根 15m 未成交取消",
                hold_plan="到 1R 上移止损",
                size_hint="小仓位",
                risk_guard="受约束管理",
                constraints_applied=list(active_constraints),
            )
        ]
        runtime.commander.decide = lambda **kwargs: TradeIntent(
            action="OPEN",
            symbol="ETH",
            rationale="允许开仓",
            execution_plan=kwargs["execution_plans"][0],
            position_action=None,
            risk_note="风控放行",
            confidence=0.72,
            meta=AgentMeta(used_model=True, model_status="MODEL_READY"),
        )
        runtime.order_manager.execute = lambda intent: OrderExecutionResult(ok=True, message="Demo order submitted.", order_id="123", symbol="ETH", side="buy")
        runtime.review_evolution.review = lambda artifacts: ReviewRecord(
            trade_review="复盘完成",
            failure_mode="无",
            success_pattern="链路完整",
            behavior_score=88,
            improvement_note="继续提高 briefing 质量",
            policy_hint="先看 briefing",
            prompt_hint="加入 active constraints",
            constraints=["外部 briefing 为空时降低开仓倾向"],
        )
        runtime.review_evolution.evolve = lambda reviews: EvolutionRecord(
            experiment_proposals=["比较 15m 与 1h"],
            prompt_revision_candidates=["加强 veto"],
            policy_tuning_notes=["提高情报质量"],
            next_iteration_focus="提高 briefing 质量",
            policy_hint="先看 briefing",
            prompt_hint="加约束",
            constraints=["外部 briefing 为空时降低开仓倾向"],
        )

        artifacts = runtime.run_session()
        assert artifacts.market_intelligence_output.external_context.summary == "ETH 相关新闻偏多"
        assert captured["external_context"] == "ETH 相关新闻偏多"
        assert captured["active_constraints"] == ["低置信度 thesis 优先不交易"]
        assert artifacts.execution_plans[0].constraints_applied == ["低置信度 thesis 优先不交易"]
        assert artifacts.trade_intent.action == "OPEN"
        assert artifacts.active_constraints.constraints == ["外部 briefing 为空时降低开仓倾向"]
    finally:
        shutil.rmtree(project, ignore_errors=True)
