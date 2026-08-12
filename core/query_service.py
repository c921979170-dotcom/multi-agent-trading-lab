from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .config_loader import AppConfig
from .session_log_query import SessionLogQuery
from .session_store import SessionStore
from .task_system import canonical_agent_name


class QueryService:
    DEFAULT_CONFIDENCE_THRESHOLD = 0.70
    ACTION_MAP = {"NO_TRADE": "不交易", "OBSERVE_ONLY": "仅观察", "OPEN": "开仓", "CLOSE": "平仓", "REDUCE": "减仓", "TRAIL": "移动止损", "REVERSE": "反手"}
    RUNTIME_MAP = {
        "MODEL_READY": "模型已就绪",
        "MODEL_UNAVAILABLE": "模型不可用",
        "MODEL_NOT_FOUND": "模型未找到",
        "MODEL_ERROR": "模型异常",
        "OKX_READY": "OKX 模拟盘已就绪",
        "OKX_READONLY": "OKX 只读观察",
        "OKX_ERROR": "OKX 异常",
        "OPENCLAW_READY": "OpenClaw 已就绪",
        "OPENCLAW_DISABLED": "OpenClaw 未启用",
        "OPENCLAW_ERROR": "OpenClaw 异常",
    }
    TASK_STATUS_MAP = {"queued": "排队中", "running": "执行中", "completed": "已完成", "failed": "失败", "skipped": "已跳过"}
    DEFAULT_AGENT_ALIASES = {
        "commander": ["司令", "commander", "boss", "大脑", "指挥官", "总控"],
        "market_intelligence": ["市场情报官", "market_intelligence", "market_reader", "看盘官"],
        "trade_thesis": ["交易判断官", "trade_thesis", "thesis_builder", "策略官", "策略层"],
        "execution_risk": ["执行风控官", "execution_risk", "execution_planner", "position_manager", "执行官", "仓位官", "执行层", "仓位层"],
        "review_evolution": ["复盘进化官", "review_evolution", "reviewer", "evolver", "复盘官", "进化官", "复盘层", "进化层"],
    }
    INTENT_KEYWORDS = {
        "status": ["怎么样", "状态", "活着", "ready", "就绪", "运行"],
        "task": ["谁在工作", "谁正在工作", "任务", "最忙", "干了什么", "完成", "跳过", "失败", "这一轮"],
        "skill": ["技能", "装了什么", "绑定", "几个技能", "缺什么", "skill"],
        "trade": ["交易", "开仓", "平仓", "下单", "委托", "最近一笔", "最近一次动作", "没交易", "没下单", "why_no_trade", "为什么开"],
        "review": ["复盘", "建议", "改进", "哪里做得不好", "问题", "总结"],
    }
    TRANSLATION_PHRASES = [
        ("Fallback market reader used because Ollama is unavailable.", "本轮市场情报使用回退逻辑，因为本地模型暂不可用。"),
        ("Fallback review used because model is unavailable.", "本轮复盘使用回退逻辑，因为本地模型暂不可用。"),
        ("Fallback thesis used because model is unavailable.", "本轮交易命题使用回退逻辑，因为本地模型暂不可用。"),
        ("No clear thesis because model is unavailable.", "模型暂不可用，当前没有足够清晰的交易命题。"),
        ("Model did not produce a concrete tradable thesis.", "模型没有给出明确可执行的交易命题。"),
        ("System still persisted session artifacts safely.", "系统仍已安全保存会话、订单与任务记录。"),
        ("Start Ollama and retry reviewer.", "请先恢复本地模型，再重新运行复盘。"),
        ("Model unavailable.", "模型不可用。"),
        ("Demo order submitted.", "模拟盘委托已提交。"),
        ("No execution.", "本轮未实际下单。"),
        ("NO_EXECUTION", "本轮未实际下单"),
        ("trend following", "顺势跟随"),
        ("watch only", "仅观察"),
        ("bullish", "偏多"),
        ("bearish", "偏空"),
        ("sideways", "震荡"),
        ("volatile", "高波动"),
        ("market state", "市场状态"),
        ("watchlist", "关注列表"),
        ("trade review", "交易复盘"),
        ("failure mode", "失败模式"),
        ("success pattern", "有效模式"),
        ("improvement note", "改进建议"),
        ("confidence", "置信度"),
        ("invalidation", "失效条件"),
        ("external context", "外部上下文"),
        ("no trade", "不交易"),
        ("observe only", "仅观察"),
        ("review", "复盘"),
        ("improvement", "改进"),
        ("risk", "风险"),
        ("lower max_new_positions limit", "先检查 max_new_positions 约束触发是否异常，再评估配置是否需要调整"),
        ("optimize crowded risk threshold", "先检查 crowded risk 判定是否过敏，再在风险允许前提下评估阈值"),
        ("降低 max_new_positions 限制", "先检查 max_new_positions 约束触发是否异常，再评估配置是否需要调整"),
        ("放松拥挤风险阈值", "先检查 crowded risk 判定是否过敏，再在风险允许前提下评估阈值"),
    ]

    def __init__(self, project_root: Path, config: AppConfig, store: SessionStore):
        self.project_root = project_root
        self.config = config
        self.store = store
        self.session_logs = SessionLogQuery(project_root)

    @property
    def commander_display_name(self) -> str:
        return self._display_name(self.config.default_agent_id or "commander", "司令")

    def snapshot(self) -> dict[str, Any]:
        path = self.project_root / "memory" / "state" / "telegram_snapshot.json"
        if path.exists():
            payload = json.loads(path.read_text(encoding="utf-8"))
        else:
            payload = {
                "latest_session": self.store.load_latest_session_payload(),
                "latest_tasks": self.store.load_agent_tasks(),
                "latest_skills": self.store.load_skill_inventory(),
                "latest_active_constraints": self.store.load_active_constraints(),
                "last_trade": self.store.load_last_trade_summary(),
            }
        latest_session = dict(payload.get("latest_session", {}) or {})
        payload["latest_session"] = self._normalize_latest_session(latest_session, payload)
        payload["latest_tasks"] = self._normalize_tasks(payload.get("latest_tasks", []))
        payload["latest_skills"] = self._normalize_skills(payload.get("latest_skills", []))
        return payload

    def skill_panorama(self) -> dict[str, Any]:
        for candidate in [
            self.project_root / "memory" / "state" / "latest_skill_inventory_full.json",
            self.project_root / "reports" / "skill_inventory_full.json",
        ]:
            if candidate.exists():
                return json.loads(candidate.read_text(encoding="utf-8"))
        return {}

    def format_status_text(self) -> str:
        s = self.snapshot().get("latest_session", {})
        runtime = s.get("runtime_status", {})
        trade = s.get("trade_intent", {})
        execution = s.get("execution_result", {}) or {}
        return "\n".join(
            [
                f"结论：{self.commander_display_name}正在值守。",
                f"会话：{s.get('session_id', '') or '暂无'}",
                f"模型：{self.RUNTIME_MAP.get(runtime.get('model_status', ''), runtime.get('model_status', '未知'))}",
                f"OKX：{self.RUNTIME_MAP.get(runtime.get('okx_status', ''), runtime.get('okx_status', '未知'))}",
                f"OpenClaw：{self.RUNTIME_MAP.get(runtime.get('openclaw_status', ''), runtime.get('openclaw_status', '未知'))}",
                f"最近动作：{self.ACTION_MAP.get(trade.get('action', ''), trade.get('action', '未知'))} {self._show_symbol(trade.get('symbol', ''))}",
                f"执行结果：{self._zh_execution(execution.get('message', 'NO_EXECUTION'))}",
            ]
        )

    def format_tasks_text(self) -> str:
        snapshot = self.snapshot()
        tasks = snapshot.get("latest_tasks", [])
        if not tasks:
            return "结论：当前还没有任务记录。"
        session_id = snapshot.get("latest_session", {}).get("session_id", "")
        lines = [f"结论：最近一轮共有 {len(tasks)} 个岗位进入任务链。", f"会话：{session_id or '暂无'}"]
        for item in tasks:
            lines.append(f"- {self._display_name(item.get('agent_name'), item.get('display_name'))}：{self.TASK_STATUS_MAP.get(item.get('status', ''), item.get('status', '未知'))}；{self._task_detail(item)}")
        return "\n".join(lines)

    def format_agents_text(self) -> str:
        snapshot = self.snapshot()
        tasks = {item.get("agent_name"): item for item in snapshot.get("latest_tasks", [])}
        skills = {item.get("agent_name"): item for item in snapshot.get("latest_skills", [])}
        lines = [f"结论：当前唯一总控入口是 {self.commander_display_name}。"]
        for item in self.config.agents_config.get("agents", []):
            agent = canonical_agent_name(str(item.get("id", "")))
            lines.append(
                f"- {self._display_name(agent, item.get('display_name'))}：状态={self.TASK_STATUS_MAP.get(tasks.get(agent, {}).get('status', 'queued'), '排队中')}；技能={', '.join(skill.get('name') for skill in skills.get(agent, {}).get('active_bound_skills', [])) or '暂无'}"
            )
        return "\n".join(lines)

    def format_last_session_text(self) -> str:
        snapshot = self.snapshot()
        s = snapshot.get("latest_session", {})
        market = s.get("market_intelligence_output", {}) or {}
        trade = s.get("trade_intent", {}) or {}
        execution = s.get("execution_result", {}) or {}
        review = s.get("review", {}) or {}
        active_constraints = (snapshot.get("latest_active_constraints", {}) or {}).get("constraints", [])
        return "\n".join(
            [
                f"结论：本轮{self.ACTION_MAP.get(trade.get('action', ''), trade.get('action', '未知'))} {self._show_symbol(trade.get('symbol', ''))}。",
                f"会话：{s.get('session_id', '') or '暂无'}",
                f"市场层：{self._market_layer_summary(s)}",
                f"命题层：{self._thesis_layer_summary(s)}",
                f"风控层：{self._risk_layer_summary(s, active_constraints)}",
                self._constraint_block(s, active_constraints),
                f"司令层：{self._commander_layer_summary(s)}",
                f"执行结果：{self._zh_execution(execution.get('message', 'NO_EXECUTION'))}",
                f"复盘：{self._short(review.get('improvement_note', ''), '本轮没有该项内容。')}",
                f"当前约束：{self._show_list(active_constraints)}",
            ]
        )

    def format_last_trade_text(self) -> str:
        payload = self.snapshot().get("last_trade", {}) or {}
        if not payload:
            return "暂时还没有真实交易记录。"
        return "\n".join(
            [
                "结论：最近一笔可见交易已经找到。",
                f"会话：{payload.get('session_id', '') or '暂无'}",
                f"动作：{self.ACTION_MAP.get(payload.get('action', ''), payload.get('action', '未知'))} {self._show_symbol(payload.get('symbol', ''))}",
                f"订单号：{payload.get('order_id', '') or '暂无'}",
                f"理由：{self._short(payload.get('rationale', ''), '本地已记录核心交易理由。')}",
                f"交易所回执：{self._zh_execution(payload.get('execution_result', ''))}",
            ]
        )

    def format_why_no_trade_text(self) -> str:
        snapshot = self.snapshot()
        s = snapshot.get("latest_session", {})
        trade = s.get("trade_intent", {}) or {}
        action = trade.get("action", "UNKNOWN")
        active_constraints = (snapshot.get("latest_active_constraints", {}) or {}).get("constraints", [])
        if action not in {"NO_TRADE", "OBSERVE_ONLY"}:
            return "\n".join([f"结论：{self.ACTION_MAP.get(action, action)}", "原因：这一轮已经形成了可执行动作。", f"补充：{self._short(trade.get('rationale', ''), '系统已给出可执行决策。')}"])
        return "\n".join(
            [
                f"结论：{self.ACTION_MAP.get(action, action)}",
                f"市场层：{self._market_no_trade_reason(s)}",
                f"命题层：{self._thesis_layer_summary(s)}",
                f"风控层：{self._risk_layer_summary(s, active_constraints)}",
                f"司令层：{self._commander_layer_summary(s)}",
            ]
        )

    def format_skills_text(self) -> str:
        panorama = self.skill_panorama()
        snapshot = self.snapshot()
        usage = self._skill_usage(snapshot.get("latest_session", {}), snapshot.get("latest_skills", []))
        lines = [
            f"结论：{self.commander_display_name}已经整理好当前技能全景图。",
            "第一层：全局已安装技能",
            f"- 总数：{len(panorama.get('global_installed_skills', []))}",
            f"- 全局守卫：{', '.join(panorama.get('global_guard_skills', [])) or '无'}",
            "第二层：5 岗已绑定技能",
        ]
        for item in snapshot.get("latest_skills", []):
            lines.append(f"- {self._display_name(item.get('agent_name'), item.get('display_name'))}：已绑定={', '.join(skill.get('name') for skill in item.get('active_bound_skills', [])) or '暂无'}；缺口={', '.join(item.get('missing_capabilities', [])) or '无'}")
        lines.extend(
            [
                "第三层：本轮实际调用",
                f"- 实际调用：{', '.join(usage['used']) or '本轮未调用'}",
                f"- 已绑定但未调用：{', '.join(usage['unused']) or '无'}",
                f"- 调用失败：{', '.join(usage['failed']) or '无'}",
                f"- 能力缺口：{', '.join(usage['missing']) or '无'}",
            ]
        )
        return "\n".join(lines)

    def format_natural_language_reply(self, text: str) -> str:
        normalized = self._normalize(text)
        if not normalized:
            return self.format_status_text()
        intent = self._intent(normalized)
        target_agent = self._detect_agent(normalized)
        if intent == "task":
            return self._answer_task(normalized, target_agent)
        if intent == "skill":
            return self._answer_skill(target_agent)
        if intent == "trade":
            return self._answer_trade(normalized, target_agent)
        if intent == "review":
            return self._answer_review(target_agent)
        return self.format_status_text()

    def _answer_task(self, normalized: str, target_agent: str | None) -> str:
        if "最忙" in normalized:
            busiest = self.session_logs.busiest_agents()
            if not busiest:
                return "结论：当前还没有足够的历史任务数据。"
            return "结论：最近最忙的是 " + "、".join(self._display_name(item.get("agent_name"), item.get("display_name")) for item in busiest) + "。"
        if target_agent:
            task = self.session_logs.latest_task_for_agent(target_agent)
            if not task:
                return f"结论：{self._display_name(target_agent)}本轮没有任务记录。"
            return f"结论：{self._display_name(target_agent, task.get('display_name'))}本轮状态是 {self.TASK_STATUS_MAP.get(task.get('status', ''), task.get('status', '未知'))}。结果：{self._short(task.get('output_summary', ''), '本轮没有该项内容。')}"
        return self.format_tasks_text()

    def _answer_skill(self, target_agent: str | None) -> str:
        if not target_agent:
            return self.format_skills_text()
        match = next((item for item in self.snapshot().get("latest_skills", []) if item.get("agent_name") == target_agent), None)
        if not match:
            return f"结论：{self._display_name(target_agent)}当前没有技能记录。"
        return "\n".join(
            [
                f"结论：{self._display_name(target_agent, match.get('display_name'))}当前已绑定 {len(match.get('active_bound_skills', []))} 个技能。",
                f"已绑定：{', '.join(skill.get('name') for skill in match.get('active_bound_skills', [])) or '暂无'}",
                f"缺口：{', '.join(match.get('missing_capabilities', [])) or '无'}",
            ]
        )

    def _answer_trade(self, normalized: str, target_agent: str | None) -> str:
        if "没交易" in normalized or "why_no_trade" in normalized:
            return self.format_why_no_trade_text()
        if "最近一笔" in normalized or "最近一次动作" in normalized:
            return self.format_last_trade_text()
        if target_agent == "execution_risk":
            s = self.snapshot().get("latest_session", {})
            execution = s.get("execution_result", {}) or {}
            return f"结论：执行风控官本轮执行结果是：{self._zh_execution(execution.get('message', 'NO_EXECUTION'))}。"
        return "\n".join([f"结论：最近动作是 {self.ACTION_MAP.get(self.snapshot().get('latest_session', {}).get('trade_intent', {}).get('action', ''), '未知')}。", f"理由：{self._short(self.snapshot().get('latest_session', {}).get('trade_intent', {}).get('rationale', ''), '当前没有更详细的交易解释。')}"])

    def _answer_review(self, target_agent: str | None) -> str:
        review = self.session_logs.latest_review_note()
        evolution = self.session_logs.latest_evolution_note()
        if target_agent == "review_evolution":
            return "\n".join([f"结论：复盘进化官最近已经给出复盘与改进方向。", f"复盘：{self._first(review.get('improvement_note', '本轮没有该项内容。'))}", f"下一轮重点：{self._first(evolution.get('next_iteration_focus', '本轮没有该项内容。'))}"])
        return "\n".join([f"结论：最近的复盘与改进建议已经整理出来。", f"复盘要点：{self._first(review.get('trade_review', '本轮没有该项内容。'))}", f"进化建议：{self._first(evolution.get('next_iteration_focus', '本轮没有该项内容。'))}"])

    def _normalize_tasks(self, tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        merged = {}
        for item in tasks:
            record = dict(item)
            agent = canonical_agent_name(record.get("agent_name", ""))
            record["agent_name"] = agent
            record["display_name"] = self._display_name(agent, record.get("display_name"))
            current = merged.get(agent)
            if not current:
                merged[agent] = record
                continue
            current["output_summary"] = " | ".join(part for part in [current.get("output_summary", ""), record.get("output_summary", "")] if part)
            current["used_model"] = bool(current.get("used_model")) or bool(record.get("used_model"))
            current["used_skill"] = bool(current.get("used_skill")) or bool(record.get("used_skill"))
        return list(merged.values())

    def _normalize_skills(self, skills: list[dict[str, Any]]) -> list[dict[str, Any]]:
        merged = {}
        for item in skills:
            record = dict(item)
            agent = canonical_agent_name(record.get("agent_name", ""))
            record["agent_name"] = agent
            record["display_name"] = self._display_name(agent, record.get("display_name"))
            current = merged.get(agent)
            if not current:
                merged[agent] = record
                continue
            names = {skill.get("name") for skill in current.get("active_bound_skills", []) if isinstance(skill, dict)}
            for skill in record.get("active_bound_skills", []):
                if isinstance(skill, dict) and skill.get("name") not in names:
                    current.setdefault("active_bound_skills", []).append(skill)
            current["missing_capabilities"] = list(dict.fromkeys([*current.get("missing_capabilities", []), *record.get("missing_capabilities", [])]))
        return list(merged.values())

    def _skill_usage(self, latest_session: dict[str, Any], skills: list[dict[str, Any]]) -> dict[str, list[str]]:
        notes = []
        market_meta = (latest_session.get("market_intelligence_output", {}) or latest_session.get("market_reader_output", {})).get("meta", {})
        trade_meta = latest_session.get("trade_intent", {}).get("meta", {})
        notes.extend([str(item) for item in market_meta.get("notes", []) if item])
        notes.extend([str(item) for item in trade_meta.get("notes", []) if item])
        used, failed, bound, missing = [], [], [], []
        for note in notes:
            if note.startswith("skill_invoked:"):
                used.extend(self._split(note.partition(":")[2]))
            elif note.startswith("skills_failed:"):
                failed.extend(self._split(note.partition(":")[2]))
        for item in skills:
            bound.extend([skill.get("name") for skill in item.get("active_bound_skills", []) if skill.get("name")])
            missing.extend([str(cap) for cap in item.get("missing_capabilities", [])])
        used = self._unique(used)
        bound = self._unique(bound)
        return {"used": used, "failed": self._unique(failed), "unused": [name for name in bound if name not in used], "missing": self._unique(missing)}

    def _detect_agent(self, normalized: str) -> str | None:
        alias_map = {**self.DEFAULT_AGENT_ALIASES}
        for target, aliases in self.config.agent_aliases.items():
            alias_map.setdefault(target, []).extend(aliases)
        for agent, aliases in alias_map.items():
            for alias in aliases:
                if alias.lower() in normalized:
                    return agent
        return None

    def _intent(self, normalized: str) -> str:
        scores = {key: 0 for key in self.INTENT_KEYWORDS}
        for intent, keywords in self.INTENT_KEYWORDS.items():
            for keyword in keywords:
                if keyword in normalized:
                    scores[intent] += 1
        if "为什么没交易" in normalized:
            scores["trade"] += 3
        if "谁在工作" in normalized or "谁正在工作" in normalized:
            scores["task"] += 3
        return max(scores.items(), key=lambda item: item[1])[0]

    def _normalize(self, text: str) -> str:
        value = str(text or "").strip().lower()
        value = re.sub(r"[!?,，。？、\s]+", " ", value)
        return value.strip()

    def _task_detail(self, item: dict[str, Any]) -> str:
        return self._short(item.get("output_summary", ""), "本轮没有该项内容。")

    def _thesis_line(self, item: dict[str, Any]) -> str:
        if item.get("no_trade_reason"):
            return f"{self._show_symbol(item.get('symbol', ''))} 暂不交易，原因：{self._short(item.get('no_trade_reason', ''), '条件不足')}"
        rationale = self._short(item.get("thesis", "") or item.get("rationale", ""), "已形成交易命题。")
        invalidation = self._short(item.get("invalidation", ""), "当前未写明失效条件。")
        return (
            f"{self._show_symbol(item.get('symbol', ''))} 倾向 {self._zh_bias(item.get('bias', 'neutral'))}，"
            f"setup={item.get('setup_type', '交易计划')}，置信度 {int(float(item.get('confidence', 0.0)) * 100)}%，"
            f"理由：{rationale}，失效条件：{invalidation}"
        )

    def _normalize_latest_session(self, latest_session: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        latest = dict(latest_session or {})
        if "market_intelligence_output" not in latest and "market_reader_output" in latest:
            latest["market_intelligence_output"] = latest.get("market_reader_output", {})
        market = dict(latest.get("market_intelligence_output", {}) or {})
        if not str(market.get("market_state", "")).strip():
            market["market_state"] = "unknown"
        latest["market_intelligence_output"] = market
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
            latest["active_constraints"] = payload.get("latest_active_constraints", {})
        return latest

    def _market_layer_summary(self, session: dict[str, Any]) -> str:
        market = session.get("market_intelligence_output", {}) or {}
        return (
            f"市场状态={self._zh_market(market.get('market_state', 'unknown'))}；"
            f"关注={self._show_list(market.get('watchlist', []))}；"
            f"情报={self._short(market.get('briefing', ''), '本轮没有额外市场情报。')}"
        )

    def _thesis_layer_summary(self, session: dict[str, Any]) -> str:
        theses = session.get("theses", []) or []
        thesis_lines = [self._thesis_line(item) for item in theses[:3]]
        return "；".join(thesis_lines) if thesis_lines else "本轮没有形成明确交易命题。"

    def _market_no_trade_reason(self, session: dict[str, Any]) -> str:
        theses = session.get("theses", []) or []
        tradable = [item for item in theses if not str(item.get("no_trade_reason", "")).strip()]
        if tradable:
            return "市场层已经给出可继续跟踪的标的与环境信息，不是不看盘。"
        reasons = [self._short(item.get("no_trade_reason", ""), "") for item in theses if item.get("no_trade_reason")]
        if reasons:
            return f"市场与命题层没有形成足够清晰的交易机会。代表原因：{reasons[0]}"
        return "市场层本轮没有形成足够清晰的交易机会。"

    def _commander_layer_summary(self, session: dict[str, Any]) -> str:
        trade = session.get("trade_intent", {}) or {}
        action = self.ACTION_MAP.get(trade.get("action", ""), trade.get("action", "未知"))
        rationale = self._short(trade.get("rationale", ""), "已给出最终拍板。")
        return f"最终裁决={action}；理由：{rationale}"

    def _risk_layer_summary(self, session: dict[str, Any], active_constraints: list[Any]) -> str:
        trade = session.get("trade_intent", {}) or {}
        theses = session.get("theses", []) or []
        tradable = [item for item in theses if not str(item.get("no_trade_reason", "")).strip()]
        position_assessment = session.get("position_assessment", {}) or {}
        triggered = [item for item in self._constraint_rows(session, active_constraints) if item["status"] in {"已满足", "已违反"}]
        if tradable and triggered and trade.get("action") in {"NO_TRADE", "OBSERVE_ONLY"}:
            reason = "；".join(f"{item['label']}，{item['reason']}" for item in triggered[:2])
            return f"本轮存在可观察标的，但风控未放行。{reason}"
        if tradable and not triggered:
            return f"本轮命题已形成，风控状态={self._zh_risk_state(position_assessment.get('risk_state', ''))}，暂未看到明显否决。"
        return f"本轮没有形成需要风控放行的新仓机会。当前风险状态={self._zh_risk_state(position_assessment.get('risk_state', ''))}。"

    def _constraint_block(self, session: dict[str, Any], active_constraints: list[Any]) -> str:
        rows = self._constraint_rows(session, active_constraints)
        if not rows:
            return "约束明细：本轮没有可展示的约束明细。"
        lines = ["约束明细："]
        for index, item in enumerate(rows, start=1):
            symbol_suffix = f"（{item['symbol']}）" if item.get("symbol") else ""
            lines.append(f"- 约束{index}{symbol_suffix}：{item['label']} —— {item['status']}")
            lines.append(f"  原因：{item['reason']}")
        return "\n".join(lines)

    def _constraint_rows(self, session: dict[str, Any], active_constraints: list[Any]) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        best_thesis = self._best_thesis(session.get("theses", []) or [])
        best_symbol = self._show_symbol((best_thesis or {}).get("symbol", "")) if best_thesis else ""
        best_confidence = float((best_thesis or {}).get("confidence", 0.0) or 0.0)
        action = str((session.get("trade_intent", {}) or {}).get("action", ""))
        position_assessment = session.get("position_assessment", {}) or {}
        max_new_positions = int(position_assessment.get("max_new_positions", 0) or 0)
        risk_state = str(position_assessment.get("risk_state", "")).lower()

        for item in active_constraints or []:
            if isinstance(item, dict):
                name = str(item.get("name", "约束")).strip() or "约束"
                symbol = self._show_symbol(item.get("symbol", "")) if item.get("symbol") else best_symbol
                if "low_confidence" in name or "confidence" in name or "低置信度" in name:
                    threshold = float(item.get("threshold", self.DEFAULT_CONFIDENCE_THRESHOLD))
                    rows.append(self._confidence_constraint_row(name, symbol, best_confidence, threshold, action))
                    continue
                status = str(item.get("status", "未触发")).strip() or "未触发"
                rows.append({"label": name, "symbol": symbol, "status": status, "reason": self._short(item.get("reason", ""), "当前未记录详细原因。")})
                continue
            text = str(item or "").strip()
            if not text:
                continue
            if "低置信度" in text:
                rows.append(self._confidence_constraint_row(text, best_symbol, best_confidence, self.DEFAULT_CONFIDENCE_THRESHOLD, action))
            else:
                rows.append({"label": text, "symbol": best_symbol, "status": "已满足" if action in {"NO_TRADE", "OBSERVE_ONLY"} else "未触发", "reason": "系统已记录该约束，但当前没有更细的结构化说明。"})

        if max_new_positions <= 0:
            status = "已违反" if action == "OPEN" else "已满足"
            reason = "当前意图为新仓，但系统禁止开新仓。" if action == "OPEN" else "当前没有剩余新仓名额，系统因此拒绝开新仓。"
            rows.append({"label": "max_new_positions = 0", "symbol": best_symbol, "status": status, "reason": reason})
        if risk_state == "crowded":
            status = "已违反" if action == "OPEN" else "已满足"
            reason = "当前 crowded risk state 仍被放行开仓。" if action == "OPEN" else "当前处于 crowded risk state，系统保持观望。"
            rows.append({"label": "crowded risk state", "symbol": best_symbol, "status": status, "reason": reason})
        return rows

    def _confidence_constraint_row(self, label: str, symbol: str, confidence: float, threshold: float, action: str) -> dict[str, str]:
        if confidence < threshold:
            status = "已违反" if action == "OPEN" else "已满足"
            reason = f"候选最高置信度 {confidence:.2f} 低于阈值 {threshold:.2f}，系统保持不交易。"
            if action == "OPEN":
                reason = f"候选最高置信度 {confidence:.2f} 低于阈值 {threshold:.2f}，但系统仍尝试开仓。"
        else:
            status = "未触发"
            reason = f"候选最高置信度 {confidence:.2f} 已达到或高于阈值 {threshold:.2f}，该约束本轮未触发。"
        return {"label": label or "低置信度时优先不交易", "symbol": symbol, "status": status, "reason": reason}

    def _best_thesis(self, theses: list[dict[str, Any]]) -> dict[str, Any] | None:
        if not theses:
            return None
        return max(theses, key=lambda item: float(item.get("confidence", 0.0) or 0.0))

    def _zh_bias(self, value: Any) -> str:
        return {"long": "偏多", "short": "偏空", "neutral": "中性", "bullish": "偏多", "bearish": "偏空"}.get(str(value or "").lower(), "中性")

    def _zh_risk_state(self, value: Any) -> str:
        return {"normal": "正常", "crowded": "拥挤", "readonly": "只读保护", "risk_off": "风险收缩"}.get(str(value or "").lower(), "未明确")

    def _display_name(self, agent_name: Any, fallback: Any = "") -> str:
        agent = canonical_agent_name(str(agent_name or ""))
        for item in self.config.agents_config.get("agents", []):
            if str(item.get("id")) == agent:
                return str(item.get("display_name", fallback or agent))
        for item in self.config.legacy_agents:
            if str(item.get("id")) == str(agent_name):
                return str(item.get("display_name", fallback or agent))
        return str(fallback or agent)

    def _zh_execution(self, value: Any) -> str:
        raw = str(value or "")
        if "Demo order submitted" in raw:
            return "模拟盘委托已提交"
        if "NO_EXECUTION" in raw or "No execution" in raw:
            return "本轮未实际下单"
        translated = self._translate_text(raw)
        return translated or "未执行"

    def _zh_market(self, value: Any) -> str:
        return {
            "mixed": "混合市况",
            "bullish": "偏多",
            "bearish": "偏空",
            "sideways": "震荡",
            "volatile": "高波动",
            "unknown": "未知（市场状态未成功生成）",
        }.get(str(value or "").lower(), "未知（市场状态未成功生成）")

    def _show_symbol(self, value: Any) -> str:
        text = str(value or "").strip()
        return text if text and text != "NONE" else "暂无"

    def _show_list(self, values: Any) -> str:
        if not values:
            return "暂无"
        rendered_items = []
        for item in values:
            if isinstance(item, dict):
                label = str(item.get("name") or item.get("label") or "").strip()
                status = str(item.get("status", "")).strip()
                symbol = self._show_symbol(item.get("symbol", "")) if item.get("symbol") else ""
                if label:
                    display = label
                    if symbol and symbol != "暂无":
                        display = f"{display}（{symbol}）"
                    if status:
                        display = f"{display}:{status}"
                    rendered_items.append(display)
                    continue
            raw = str(item).strip()
            if not raw:
                continue
            translated = self._translate_text(raw)
            rendered_items.append(translated or raw)
        rendered = "、".join(rendered_items)
        return rendered or "暂无"

    def _short(self, text: Any, fallback: str) -> str:
        value = self._translate_text(text)
        return value if value else fallback

    def _first(self, text: Any) -> str:
        value = self._translate_text(text)
        if not value:
            return "本轮没有该项内容。"
        return re.split(r"[。！？!?]", value)[0].strip() or value

    def _translate_text(self, text: Any) -> str:
        value = str(text or "").strip()
        if not value:
            return ""
        translated = value
        for source, target in self.TRANSLATION_PHRASES:
            translated = re.sub(re.escape(source), target, translated, flags=re.IGNORECASE)
        translated = re.sub(r"\b24h\b", "24小时", translated, flags=re.IGNORECASE)
        translated = re.sub(r"\b1h\b", "1小时", translated, flags=re.IGNORECASE)
        translated = re.sub(r"\b2h\b", "2小时", translated, flags=re.IGNORECASE)
        translated = re.sub(r"\b4h\b", "4小时", translated, flags=re.IGNORECASE)
        translated = re.sub(r"\bchange\b", "涨跌", translated, flags=re.IGNORECASE)
        translated = re.sub(r"\bvolume\b", "量能", translated, flags=re.IGNORECASE)
        translated = re.sub(r"\slong\b", " 偏多", translated, flags=re.IGNORECASE)
        translated = re.sub(r"\sshort\b", " 偏空", translated, flags=re.IGNORECASE)
        translated = re.sub(r"\s+", " ", translated).strip()
        if self._looks_like_large_english_block(translated):
            return ""
        return translated

    def _looks_like_large_english_block(self, text: str) -> bool:
        english_words = re.findall(r"[A-Za-z]{4,}", text)
        return len(english_words) >= 4

    def _split(self, text: str) -> list[str]:
        return [item.strip() for item in str(text).split(",") if item.strip()]

    def _unique(self, values: list[str]) -> list[str]:
        result = []
        for item in values:
            if item and item not in result:
                result.append(item)
        return result
