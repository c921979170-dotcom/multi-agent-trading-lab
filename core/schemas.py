from __future__ import annotations

from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_primitive(value: Any) -> Any:
    if is_dataclass(value):
        return to_primitive(asdict(value))
    if isinstance(value, dict):
        return {str(key): to_primitive(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [to_primitive(item) for item in value]
    return value


def normalize_symbol(value: Any) -> str:
    if isinstance(value, str):
        return value.strip().upper().split("-")[0]
    if isinstance(value, dict):
        for key in ("symbol", "instId", "asset", "ticker", "id"):
            item = value.get(key)
            if isinstance(item, str) and item.strip():
                return item.strip().upper().split("-")[0]
    return ""


def coerce_confidence(value: Any, default: float = 0.0) -> float:
    if isinstance(value, (int, float)):
        return max(0.0, min(float(value), 1.0))
    if isinstance(value, dict):
        for key in ("confidence", "score", "value"):
            if key in value:
                return coerce_confidence(value[key], default)
        return default
    if isinstance(value, str):
        aliases = {
            "very_low": 0.15,
            "low": 0.30,
            "medium": 0.55,
            "mid": 0.55,
            "neutral": 0.50,
            "medium_high": 0.68,
            "high": 0.78,
            "very_high": 0.90,
        }
        text = value.strip().lower()
        if text in aliases:
            return aliases[text]
        try:
            return max(0.0, min(float(text), 1.0))
        except ValueError:
            return default
    return default


def coerce_int(value: Any, default: int = 0) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value))
    if isinstance(value, str):
        try:
            return int(float(value.strip()))
        except ValueError:
            return default
    if isinstance(value, dict):
        for key in ("score", "value", "behavior_score"):
            if key in value:
                return coerce_int(value[key], default)
    return default


@dataclass
class AgentMeta:
    used_model: bool = False
    model_status: str = "MODEL_UNCHECKED"
    used_skill: bool = False
    skill_status: str = "SKILL_UNUSED"
    notes: List[str] = field(default_factory=list)


@dataclass
class RuntimeStatus:
    model_status: str
    okx_status: str
    openclaw_status: str
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass
class SymbolSnapshot:
    symbol: str
    instrument_id: str
    last_price: float = 0.0
    open_24h: float = 0.0
    change_24h_pct: float = 0.0
    volume_24h: float = 0.0
    timeframe_bias: Dict[str, str] = field(default_factory=dict)
    timeframe_closes: Dict[str, List[float]] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)


@dataclass
class MarketSnapshot:
    session_id: str
    created_at: str
    symbols: List[str]
    timeframes: List[str]
    snapshots: Dict[str, SymbolSnapshot] = field(default_factory=dict)
    source: str = "okx_public"
    warnings: List[str] = field(default_factory=list)


@dataclass
class ExternalContext:
    query: str = ""
    summary: str = ""
    headlines: List[str] = field(default_factory=list)
    source_skill: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass
class MarketIntelligenceOutput:
    market_state: str
    regime_tags: List[str]
    watchlist: List[str]
    opportunity_map: Dict[str, str]
    summary: str
    briefing: str = ""
    external_query: str = ""
    needs_external_context: bool = False
    external_context: ExternalContext = field(default_factory=ExternalContext)
    meta: AgentMeta = field(default_factory=AgentMeta)


MarketReaderOutput = MarketIntelligenceOutput


@dataclass
class TradeThesisOutput:
    symbol: str
    bias: str
    thesis: str
    setup_type: str
    confidence: float
    invalidation: str
    rationale: str = ""
    no_trade_reason: str = ""
    meta: AgentMeta = field(default_factory=AgentMeta)


@dataclass
class ExecutionPlan:
    symbol: str
    side: str
    timeframe: str
    entry_mode: str
    entry_zone: str
    stop_loss: str
    take_profit: str
    cancel_rule: str
    hold_plan: str
    size_hint: str
    rationale: str = ""
    risk_guard: str = ""
    constraints_applied: List[str] = field(default_factory=list)


@dataclass
class PositionStatus:
    symbol: str
    size: float
    side: str
    entry_price: float
    unrealized_pnl: float
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass
class PositionAction:
    symbol: str
    action: str
    adjustment_reason: str
    position_status: str


@dataclass
class PositionAssessment:
    actions: List[PositionAction]
    risk_state: str
    summary: str
    active_symbols: List[str] = field(default_factory=list)
    max_new_positions: int = 0
    trading_enabled: bool = True


@dataclass
class ActiveConstraints:
    source_session_id: str = ""
    generated_at: str = ""
    constraints: List[str] = field(default_factory=list)
    policy_hint: str = ""
    prompt_hint: str = ""
    next_iteration_focus: str = ""


@dataclass
class TradeIntent:
    action: str
    symbol: str
    rationale: str
    execution_plan: Optional[ExecutionPlan]
    position_action: Optional[PositionAction]
    risk_note: str
    confidence: float = 0.0
    actor: str = "commander"
    meta: AgentMeta = field(default_factory=AgentMeta)


@dataclass
class ReviewRecord:
    trade_review: str
    failure_mode: str
    success_pattern: str
    behavior_score: int
    improvement_note: str
    policy_hint: str = ""
    prompt_hint: str = ""
    constraints: List[str] = field(default_factory=list)
    meta: AgentMeta = field(default_factory=AgentMeta)


@dataclass
class EvolutionRecord:
    experiment_proposals: List[str]
    prompt_revision_candidates: List[str]
    policy_tuning_notes: List[str]
    next_iteration_focus: str
    policy_hint: str = ""
    prompt_hint: str = ""
    constraints: List[str] = field(default_factory=list)


@dataclass
class AccountSnapshot:
    mode: str
    trading_enabled: bool
    readonly_reason: str
    equity: float = 0.0
    available_balance: float = 0.0
    positions: List[PositionStatus] = field(default_factory=list)
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass
class OrderExecutionResult:
    ok: bool
    message: str
    order_id: str = ""
    symbol: str = ""
    side: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ModelProbeResult:
    status: str
    base_url: str
    model_name: str
    provider: str = ""
    available_models: List[str] = field(default_factory=list)
    error: str = ""


@dataclass
class ModelCallResult:
    ok: bool
    status: str
    content: Dict[str, Any]
    raw_text: str = ""
    error: str = ""


@dataclass
class OKXDiagnostic:
    status: str
    public_ok: bool
    private_ok: bool
    root_cause: str
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass
class OpenClawDiagnostic:
    status: str
    installed: bool
    message: str
    agents: List[str] = field(default_factory=list)
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentTaskRecord:
    task_id: str
    agent_name: str
    task_type: str
    session_id: str
    status: str
    input_summary: str = ""
    output_summary: str = ""
    error_message: str = ""
    started_at: str = ""
    finished_at: str = ""
    display_name: str = ""
    responsibility: str = ""
    frequency_tier: str = ""
    used_model: bool = False
    used_skill: bool = False
    bound_skills: List[str] = field(default_factory=list)


@dataclass
class AgentSkillRecord:
    agent_name: str
    responsibility: str
    required_capabilities: List[str]
    discovered_skills: List[Dict[str, Any]] = field(default_factory=list)
    installed_skills: List[Dict[str, Any]] = field(default_factory=list)
    tested_skills: List[Dict[str, Any]] = field(default_factory=list)
    active_bound_skills: List[Dict[str, Any]] = field(default_factory=list)
    missing_capabilities: List[str] = field(default_factory=list)
    display_name: str = ""
    frequency_tier: str = ""
    notes: List[str] = field(default_factory=list)
    required_skills: List[str] = field(default_factory=list)
    optional_skills: List[str] = field(default_factory=list)
    blocked_skills: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class SessionArtifacts:
    session_id: str
    runtime_status: RuntimeStatus
    market_snapshot: MarketSnapshot
    market_intelligence_output: MarketIntelligenceOutput
    theses: List[TradeThesisOutput]
    execution_plans: List[ExecutionPlan]
    position_assessment: PositionAssessment
    trade_intent: TradeIntent
    review: ReviewRecord
    evolution: Optional[EvolutionRecord]
    active_constraints: ActiveConstraints
    account_snapshot: AccountSnapshot
    execution_result: Optional[OrderExecutionResult]
    external_context: ExternalContext = field(default_factory=ExternalContext)
    agent_tasks: List[AgentTaskRecord] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def market_reader_output(self) -> MarketIntelligenceOutput:
        return self.market_intelligence_output

    @property
    def position_actions(self) -> List[PositionAction]:
        return list(self.position_assessment.actions)

    def to_dict(self) -> Dict[str, Any]:
        payload = to_primitive(asdict(self))
        payload["market_reader_output"] = payload["market_intelligence_output"]
        payload["position_actions"] = payload["position_assessment"].get("actions", [])
        return payload
