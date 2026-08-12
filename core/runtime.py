from __future__ import annotations

from pathlib import Path
from typing import Optional

from exchange import AccountStateService, MarketDataService, OKXDemoClient, OrderManager
from tools import OpenClawClient, ToolRouter
from telegram import TelegramNotifier

from .commander.agent import CommanderAgent
from .config_loader import AppConfig, load_config
from .execution_risk.agent import ExecutionRiskAgent
from .logging_utils import append_jsonl, configure_logging, write_json
from .market_intelligence.agent import MarketIntelligenceAgent
from .model_gateway import build_model_gateway
from .query_service import QueryService
from .retention_janitor import RetentionJanitor
from .review_evolution.agent import ReviewEvolutionAgent
from .schemas import (
    ActiveConstraints,
    AgentSkillRecord,
    AgentMeta,
    EvolutionRecord,
    ExternalContext,
    ReviewRecord,
    RuntimeStatus,
    SessionArtifacts,
    TradeIntent,
    to_primitive,
)
from .session_store import SessionStore
from .skill_inventory import SkillInventoryService
from .task_system import AGENT_FREQUENCY_TIERS, AgentDefinition, SessionTaskTracker, summarize_text
from .trade_thesis.agent import TradeThesisAgent


class AITraderRuntime:
    def __init__(self, project_root: Path):
        self.project_root = project_root
        self.config: AppConfig = load_config(project_root)
        self.logger = configure_logging(project_root / "logs", self.config.log_level)
        self.store = SessionStore(project_root, self.config.db_path)
        self.janitor = RetentionJanitor(project_root, self.config.db_path, logger=self.logger)

        self.model_gateway = build_model_gateway(self.config)
        self.okx_client = OKXDemoClient(self.config)
        self.market_data = MarketDataService(self.okx_client)
        self.account_state = AccountStateService(self.okx_client, self.config)
        self.order_manager = OrderManager(self.okx_client, self.config)

        self.openclaw_client = OpenClawClient(self.config)
        self.tool_router = ToolRouter(self.openclaw_client)
        self.skill_inventory_service = SkillInventoryService(project_root, self.config, self.openclaw_client)
        self.query_service = QueryService(project_root, self.config, self.store)

        self.market_intelligence = MarketIntelligenceAgent(self.model_gateway)
        self.trade_thesis = TradeThesisAgent(self.model_gateway)
        self.execution_risk = ExecutionRiskAgent()
        self.commander = CommanderAgent(self.model_gateway)
        self.review_evolution = ReviewEvolutionAgent(self.model_gateway)
        self.session_counter = 0
        self.agent_skill_records: list[AgentSkillRecord] = []
        self._refresh_skill_inventory()

    def initialize_runtime_status(self) -> RuntimeStatus:
        model_probe = self.model_gateway.probe()
        okx_probe = self.okx_client.diagnose()
        openclaw_probe = self.openclaw_client.probe()
        status = RuntimeStatus(
            model_status=model_probe.status,
            okx_status=okx_probe.status,
            openclaw_status=openclaw_probe.status,
            details={
                "model": to_primitive(model_probe),
                "okx": to_primitive(okx_probe),
                "openclaw": to_primitive(openclaw_probe),
            },
        )
        write_json(self.project_root / "memory" / "state" / "runtime_status.json", to_primitive(status))
        return status

    def _refresh_skill_inventory(self) -> None:
        try:
            self.agent_skill_records = self.skill_inventory_service.refresh(include_discovery=False)
            self.store.save_skill_inventory(self.agent_skill_records)
            inventory_report = self.skill_inventory_service.build_inventory_report(self.agent_skill_records)
            self.skill_inventory_service.write_inventory_reports(inventory_report)
        except Exception as exc:
            self.logger.warning("Skill inventory refresh failed: %s", exc)
            self.agent_skill_records = []

    def _record_agent_log(self, agent_name: str, payload: dict) -> None:
        append_jsonl(self.project_root / "logs" / "agent_outputs.jsonl", {"agent": agent_name, **to_primitive(payload)})

    def _build_agent_definitions(self) -> list[AgentDefinition]:
        skill_map = {record.agent_name: record for record in self.agent_skill_records}
        task_types = {
            "commander": "final_decision",
            "market_intelligence": "market_intelligence",
            "trade_thesis": "trade_thesis",
            "execution_risk": "execution_risk",
            "review_evolution": "review_evolution",
        }
        definitions: list[AgentDefinition] = []
        for item in self.config.agents_config.get("agents", []):
            agent_name = str(item.get("id"))
            record = skill_map.get(agent_name)
            definitions.append(
                AgentDefinition(
                    agent_name=agent_name,
                    display_name=str(item.get("display_name", agent_name)),
                    responsibility=str(item.get("responsibility", "")),
                    task_type=task_types.get(agent_name, "generic_task"),
                    frequency_tier=AGENT_FREQUENCY_TIERS.get(agent_name, str(item.get("frequency_tier", "medium"))),
                    bound_skills=[skill.get("name", "") for skill in (record.active_bound_skills if record else []) if skill.get("name")],
                )
            )
        return definitions

    def _best_test_candidate(self, theses):
        tradable = [item for item in theses if not item.no_trade_reason and item.thesis.strip()]
        if not tradable:
            return None
        return max(tradable, key=lambda item: item.confidence)

    def _maybe_enable_paper_action_test(self, runtime_status, account_snapshot, theses, execution_plans, trade_intent: TradeIntent) -> TradeIntent:
        if not self.config.enable_paper_action_test:
            return trade_intent
        if runtime_status.model_status != "MODEL_READY" or runtime_status.okx_status != "OKX_READY":
            return trade_intent
        if not account_snapshot.trading_enabled:
            return trade_intent
        if trade_intent.action not in {"NO_TRADE", "OBSERVE_ONLY"}:
            return trade_intent
        candidate = self._best_test_candidate(theses)
        if not candidate:
            return trade_intent
        plan = next((item for item in execution_plans if item.symbol == candidate.symbol), None)
        if not plan:
            return trade_intent
        override_meta = AgentMeta(
            used_model=trade_intent.meta.used_model,
            model_status=trade_intent.meta.model_status,
            used_skill=trade_intent.meta.used_skill,
            skill_status=trade_intent.meta.skill_status,
            notes=[*trade_intent.meta.notes, "PAPER_ACTION_TEST_OVERRIDE", "Using minimum demo order to verify end-to-end execution visibility."],
        )
        return TradeIntent(
            action="OPEN",
            symbol=candidate.symbol,
            rationale=f"{candidate.thesis} | 启用最小动作验证，用于确认 AI -> OKX 模拟盘链路可见。",
            execution_plan=plan,
            position_action=trade_intent.position_action,
            risk_note="这是受控的 demo 验证模式，不代表正式策略放行。",
            confidence=max(candidate.confidence, trade_intent.confidence),
            actor=trade_intent.actor,
            meta=override_meta,
        )

    def _write_reports(self, artifacts: SessionArtifacts) -> None:
        payload = artifacts.to_dict()
        session_id = artifacts.session_id
        write_json(self.project_root / "reports" / f"{session_id}.json", payload)
        task_summary = " | ".join(
            f"{task.display_name or task.agent_name}:{task.status}:{task.output_summary or task.error_message or task.input_summary}"
            for task in artifacts.agent_tasks
        )
        summary_lines = [
            f"session_id={session_id}",
            f"model_status={artifacts.runtime_status.model_status}",
            f"okx_status={artifacts.runtime_status.okx_status}",
            f"openclaw_status={artifacts.runtime_status.openclaw_status}",
            f"market_state={artifacts.market_intelligence_output.market_state}",
            f"watchlist={','.join(artifacts.market_intelligence_output.watchlist)}",
            f"briefing={artifacts.market_intelligence_output.briefing}",
            f"external_context={artifacts.external_context.summary}",
            f"thesis_summary={' | '.join(f'{item.symbol}:{item.thesis or item.no_trade_reason}' for item in artifacts.theses) or 'NONE'}",
            f"trade_action={artifacts.trade_intent.action}",
            f"symbol={artifacts.trade_intent.symbol}",
            f"commander_rationale={artifacts.trade_intent.rationale}",
            f"risk_note={artifacts.trade_intent.risk_note}",
            f"position_assessment={artifacts.position_assessment.summary}",
            f"used_model_market_intelligence={artifacts.market_intelligence_output.meta.used_model}",
            f"used_model_trade_thesis={any(item.meta.used_model for item in artifacts.theses)}",
            f"used_model_commander={artifacts.trade_intent.meta.used_model}",
            f"used_model_review_evolution={artifacts.review.meta.used_model}",
            f"used_skill={artifacts.trade_intent.meta.used_skill or artifacts.market_intelligence_output.meta.used_skill}",
            f"skill_status={artifacts.trade_intent.meta.skill_status}",
            f"execution_result={(artifacts.execution_result.message if artifacts.execution_result else 'NO_EXECUTION')}",
            f"order_id={(artifacts.execution_result.order_id if artifacts.execution_result else '')}",
            f"active_constraints={' | '.join(artifacts.active_constraints.constraints) or 'NONE'}",
            f"review={artifacts.review.trade_review}",
            f"next_iteration_focus={(artifacts.evolution.next_iteration_focus if artifacts.evolution else '')}",
            f"agent_tasks={task_summary}",
        ]
        (self.project_root / "reports" / f"{session_id}.txt").write_text("\n".join(summary_lines), encoding="utf-8")

    def _notify_telegram(self, artifacts: SessionArtifacts) -> None:
        if not self.config.telegram_bot_token.strip() or not self.config.telegram_report_chat_id.strip():
            return
        try:
            notifier = TelegramNotifier(self.config.telegram_bot_token)
            notifier.send_message(self.config.telegram_report_chat_id, self.query_service.format_last_session_text())
        except Exception as exc:
            self.logger.warning("Telegram report delivery failed: %s", exc)

    def run_session(self) -> SessionArtifacts:
        self.session_counter += 1
        self._refresh_skill_inventory()
        runtime_status = self.initialize_runtime_status()
        self.logger.info("Starting AI trader session.")
        self.logger.info("Runtime statuses | model=%s | okx=%s | openclaw=%s", runtime_status.model_status, runtime_status.okx_status, runtime_status.openclaw_status)

        active_constraints = self.store.load_active_constraints()
        market_snapshot = self.market_data.build_snapshot(self.config.default_symbols, self.config.default_timeframes)
        account_snapshot = self.account_state.fetch()
        task_tracker = SessionTaskTracker(market_snapshot.session_id, self._build_agent_definitions())

        task_tracker.start("execution_risk", f"positions={len(account_snapshot.positions)} | trading_enabled={account_snapshot.trading_enabled}")
        position_assessment = self.execution_risk.assess_positions(
            account_snapshot,
            self.config.max_open_positions,
            active_constraints.constraints,
        )

        task_tracker.start("market_intelligence", f"symbols={','.join(self.config.default_symbols)} | timeframes={','.join(self.config.default_timeframes)}")
        intelligence_output = self.market_intelligence.analyze(
            market_snapshot,
            self.config.max_watchlist_size,
            active_constraints.constraints,
        )
        external_context = ExternalContext(query=intelligence_output.external_query)
        if intelligence_output.needs_external_context and intelligence_output.external_query:
            tool_result = self.tool_router.maybe_fetch_external_context(intelligence_output.external_query)
            intelligence_output.meta.used_skill = tool_result.used_skill
            intelligence_output.meta.skill_status = tool_result.status
            if tool_result.error:
                intelligence_output.meta.notes.append(tool_result.error)
            if tool_result.content:
                external_context = ExternalContext(
                    query=intelligence_output.external_query,
                    summary=str(tool_result.content.get("summary", "")),
                    headlines=[str(item) for item in tool_result.content.get("headlines", [])] if isinstance(tool_result.content.get("headlines"), list) else [],
                    source_skill=tool_result.skill_name,
                    raw=dict(tool_result.content),
                )
                intelligence_output = self.market_intelligence.attach_external_context(
                    intelligence_output,
                    tool_result.content,
                    tool_result.skill_name,
                    tool_result.status,
                )
        self._record_agent_log("market_intelligence", {"session_id": market_snapshot.session_id, **intelligence_output.__dict__})
        task_tracker.complete(
            "market_intelligence",
            f"market_state={intelligence_output.market_state} | watchlist={','.join(intelligence_output.watchlist)} | briefing={intelligence_output.briefing}",
            used_model=intelligence_output.meta.used_model,
            used_skill=intelligence_output.meta.used_skill,
        )

        task_tracker.start("trade_thesis", f"watchlist={','.join(intelligence_output.watchlist)} | market_state={intelligence_output.market_state}")
        theses = self.trade_thesis.build(
            market_snapshot,
            intelligence_output,
            external_context.summary,
            active_constraints.constraints,
        )
        for thesis in theses:
            self._record_agent_log("trade_thesis", {"session_id": market_snapshot.session_id, **thesis.__dict__})
        task_tracker.complete(
            "trade_thesis",
            summarize_text([f"{item.symbol}:{item.thesis or item.no_trade_reason}" for item in theses]),
            used_model=any(item.meta.used_model for item in theses),
            used_skill=bool(external_context.summary),
        )

        execution_plans = self.execution_risk.build_execution_plan(
            market_snapshot,
            theses,
            account_snapshot,
            position_assessment,
            active_constraints.constraints,
        )
        for action in position_assessment.actions:
            self._record_agent_log("execution_risk", {"session_id": market_snapshot.session_id, **action.__dict__})
        for plan in execution_plans:
            self._record_agent_log("execution_risk", {"session_id": market_snapshot.session_id, **plan.__dict__})
        task_tracker.complete(
            "execution_risk",
            f"{position_assessment.summary} | execution_plans={len(execution_plans)}",
            used_model=False,
            used_skill=False,
        )

        task_tracker.start("commander", summarize_text([f"{item.symbol}:{item.confidence}" for item in theses]))
        trade_intent = self.commander.decide(
            theses=theses,
            execution_plans=execution_plans,
            position_assessment=position_assessment,
            trading_enabled=account_snapshot.trading_enabled,
            external_context=external_context.summary,
            active_constraints=active_constraints.constraints,
        )
        trade_intent.meta.used_skill = intelligence_output.meta.used_skill
        trade_intent.meta.skill_status = intelligence_output.meta.skill_status
        trade_intent.meta.notes.extend(
            [note for note in intelligence_output.meta.notes if note.startswith("skill_") or note.startswith("skills_")]
        )
        trade_intent = self._maybe_enable_paper_action_test(runtime_status, account_snapshot, theses, execution_plans, trade_intent)
        self._record_agent_log("commander", {"session_id": market_snapshot.session_id, **trade_intent.__dict__})
        task_tracker.complete(
            "commander",
            f"action={trade_intent.action} | symbol={trade_intent.symbol} | rationale={trade_intent.rationale}",
            used_model=trade_intent.meta.used_model,
            used_skill=trade_intent.meta.used_skill,
        )

        execution_result = None
        if trade_intent.action not in {"NO_TRADE", "OBSERVE_ONLY"}:
            execution_result = self.order_manager.execute(trade_intent)
            self.logger.info("Order execution result: %s", execution_result.message)
        else:
            self.logger.info("No execution for action: %s", trade_intent.action)

        temp_artifacts = SessionArtifacts(
            session_id=market_snapshot.session_id,
            runtime_status=runtime_status,
            market_snapshot=market_snapshot,
            market_intelligence_output=intelligence_output,
            theses=theses,
            execution_plans=execution_plans,
            position_assessment=position_assessment,
            trade_intent=trade_intent,
            review=ReviewRecord("", "", "", 0, ""),
            evolution=None,
            active_constraints=active_constraints,
            account_snapshot=account_snapshot,
            execution_result=execution_result,
            external_context=external_context,
            agent_tasks=task_tracker.all_records(),
            warnings=market_snapshot.warnings,
        )
        task_tracker.start("review_evolution", f"action={trade_intent.action} | execution={'yes' if execution_result else 'no'}")
        review = self.review_evolution.review(temp_artifacts)
        evolution: Optional[EvolutionRecord] = None
        if self.session_counter % int(self.config.trading_config.get("report_policy", {}).get("evolution_every_n_sessions", 4)) == 0:
            evolution = self.review_evolution.evolve(self.store.load_recent_reviews())
            output_summary = f"review_score={review.behavior_score} | next_focus={evolution.next_iteration_focus}"
        else:
            output_summary = f"review_score={review.behavior_score} | evolve_deferred=本轮仅复盘，进化留到低频窗口"
        task_tracker.complete(
            "review_evolution",
            output_summary,
            used_model=review.meta.used_model,
            used_skill=False,
        )

        if evolution:
            next_constraints = ActiveConstraints(
                source_session_id=market_snapshot.session_id,
                generated_at=market_snapshot.created_at,
                constraints=list(evolution.constraints),
                policy_hint=evolution.policy_hint,
                prompt_hint=evolution.prompt_hint,
                next_iteration_focus=evolution.next_iteration_focus,
            )
        else:
            next_constraints = active_constraints

        artifacts = SessionArtifacts(
            session_id=market_snapshot.session_id,
            runtime_status=runtime_status,
            market_snapshot=market_snapshot,
            market_intelligence_output=intelligence_output,
            theses=theses,
            execution_plans=execution_plans,
            position_assessment=position_assessment,
            trade_intent=trade_intent,
            review=review,
            evolution=evolution,
            active_constraints=next_constraints,
            account_snapshot=account_snapshot,
            execution_result=execution_result,
            external_context=external_context,
            agent_tasks=task_tracker.all_records(),
            warnings=market_snapshot.warnings,
        )
        self.store.save_session(artifacts)
        self.store.save_review(artifacts.session_id, review)
        if evolution:
            self.store.save_evolution(artifacts.session_id, evolution)
            self.store.save_active_constraints(next_constraints)
        elif not active_constraints.generated_at and review.constraints:
            fallback_constraints = ActiveConstraints(
                source_session_id=market_snapshot.session_id,
                generated_at=market_snapshot.created_at,
                constraints=review.constraints,
                policy_hint=review.policy_hint,
                prompt_hint=review.prompt_hint,
                next_iteration_focus="review_feedback_only",
            )
            artifacts.active_constraints = fallback_constraints
            self.store.save_active_constraints(fallback_constraints)
        self._write_reports(artifacts)
        self._notify_telegram(artifacts)
        self.logger.info(
            "Session complete | session_id=%s | action=%s | used_model_market_intelligence=%s | used_model_trade_thesis=%s | used_model_commander=%s | used_model_review_evolution=%s | used_skill=%s | okx_private_called=%s",
            artifacts.session_id,
            artifacts.trade_intent.action,
            artifacts.market_intelligence_output.meta.used_model,
            any(item.meta.used_model for item in artifacts.theses),
            artifacts.trade_intent.meta.used_model,
            artifacts.review.meta.used_model,
            artifacts.trade_intent.meta.used_skill,
            bool(artifacts.execution_result),
        )
        self.run_retention(reason="post_session")
        return artifacts

    def run_retention(self, *, reason: str, aggressive_logs: bool = False) -> None:
        try:
            self.janitor.run(reason=reason, aggressive_logs=aggressive_logs)
        except Exception as exc:
            self.logger.warning("Retention cleanup failed | reason=%s | error=%s", reason, exc)
